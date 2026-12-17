import asyncio
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from core.contracts import (
    AnswerObject,
    CompatibilityLevel,
    ErrorCategory,
    Evidence,
    PipelineState,
    QueryVariant,
    ResultReason,
    RoutingDecision,
    StageId,
    StageOutcome,
    StageToggleConfig,
)
from core.orchestrator import (
    STAGE_ORDER,
    EmptyResult,
    PipelineOrchestrator,
    RunStatus,
    StageExecutionResult,
)


async def noop(state, algorithms, adapters):
    return StageExecutionResult()


async def retrieve(state, algorithms, adapters):
    item = Evidence(
        evidence_id="doc", content="Passage", title_or_url="Notes",
        source_url=None, dia_level="L0", score=0.7,
    )
    return StageExecutionResult({
        "evidence_ledger": (item,),
        "selected_context_ids": (item.evidence_id,),
    })


def run(handlers, state=None, **options):
    pipeline = PipelineOrchestrator(handlers, **options)
    return asyncio.run(pipeline.run(state or PipelineState(original_query="question")))


def test_sequential_execution():
    calls = []

    def handler(stage):
        async def execute(state, algorithms, adapters):
            calls.append((stage, state.state_version, algorithms))
            assert not adapters
            if stage == StageId.QUERY:
                return StageExecutionResult({"query_variants": (QueryVariant(text="variant"),)})
            if stage == StageId.RETRIEVAL:
                assert state.query_variants[0].text == "variant"
                return await retrieve(state, algorithms, adapters)
            if stage == StageId.SYNTHESIS:
                assert state.selected_context_ids == ("doc",)
                return StageExecutionResult({"answer": AnswerObject(text="answer")}, message="done")
            return StageExecutionResult()
        return execute

    result = run({stage: handler(stage) for stage in StageId})
    assert calls == [
        (StageId.QUERY, 0, ()),
        (StageId.ROUTING, 1, ("gas2_shard_router", "cskg_expansion")),
        (StageId.RETRIEVAL, 2, ("gas2_retrieval",)),
        (StageId.RERANKING, 3, ()),
        (StageId.SYNTHESIS, 4, ("offline_llm_synthesis",)),
    ]
    assert result.completion_status == RunStatus.COMPLETED
    assert result.state.answer.text == "answer"
    assert result.state.state_version == 5
    assert all(event.outcome == StageOutcome.COMMITTED for event in result.state.trace)
    assert all(entry.duration_ms >= 0 for entry in result.executions)
    assert result.executions[-1].message == "done"


def test_disabled_stages_preserve_identity():
    state = PipelineState(original_query="q", toggles=StageToggleConfig.from_bitmask(0))
    result = run({}, state)
    assert result.state.semantic_fingerprint() == state.semantic_fingerprint()
    assert tuple(event.stage_id for event in result.state.trace) == STAGE_ORDER
    assert all(event.outcome == StageOutcome.BYPASSED for event in result.state.trace)
    assert not result.state.errors


def test_blocked_before_first_stage():
    calls = []

    async def unexpected(*args):
        calls.append(args)

    toggles = StageToggleConfig(selected_algorithms={StageId.SYNTHESIS: ("unknown",)})
    initial = PipelineState(original_query="q", toggles=toggles)
    result = run(dict.fromkeys(StageId, unexpected), initial)
    assert not calls
    assert result.completion_status == RunStatus.FAILED
    assert result.state.compatibility.level == CompatibilityLevel.BLOCKED
    assert result.state.errors[0].message.startswith("CONFIGURATION:")
    assert result.state.errors[0].stage_id == StageId.SYNTHESIS
    assert not result.state.trace
    assert result.state.state_version == 0
    assert not initial.errors


def test_conditional_adapters_reach_handlers():
    received = []

    async def capture(state, algorithms, adapters):
        received.append((algorithms, adapters))
        return StageExecutionResult()

    toggles = StageToggleConfig(selected_algorithms={
        StageId.RETRIEVAL: ("dense_vector", "bm25", "bm25"),
    })
    result = run(dict.fromkeys(StageId, capture), PipelineState(original_query="q", toggles=toggles))
    assert result.state.compatibility.level == CompatibilityLevel.CONDITIONAL
    assert received[2][0] == ("dense_vector", "bm25")
    assert len(received) == 5
    assert all(adapters == ("rank_or_calibrated_fusion",) for _, adapters in received)


def test_empty_result_is_a_commit():
    async def empty(*args):
        return EmptyResult(message="No matches")

    handlers = dict.fromkeys(StageId, noop)
    handlers[StageId.RETRIEVAL] = empty
    result = run(handlers)
    assert result.state.trace[2].reason == ResultReason.NO_RESULTS
    assert result.state.trace[2].outcome == StageOutcome.COMMITTED
    assert result.completion_status == RunStatus.COMPLETED
    assert not result.state.errors


@pytest.mark.parametrize("category", [ErrorCategory.INTERNAL, ErrorCategory.TIMEOUT, ErrorCategory.VALIDATION])
def test_recoverable_failure_preserves_prior_evidence(category):
    seen = []

    async def fail(state, algorithms, adapters):
        state.toggles.selected_algorithms[StageId.SYNTHESIS] = ("unknown",)
        if category == ErrorCategory.TIMEOUT:
            await asyncio.sleep(5)
        if category == ErrorCategory.INTERNAL:
            raise RuntimeError("optimizer failed")
        return StageExecutionResult({
            "selected_context_ids": ("missing",),
            "answer": AnswerObject(text="discard me"),
        })

    async def finish(state, algorithms, adapters):
        seen.append((state.selected_context_ids, state.answer, algorithms))
        return StageExecutionResult()

    handlers = dict.fromkeys(StageId, noop)
    handlers.update({StageId.RETRIEVAL: retrieve, StageId.RERANKING: fail, StageId.SYNTHESIS: finish})
    result = run(handlers, stage_timeouts={StageId.RERANKING: 0.05})
    assert seen == [(("doc",), None, ("offline_llm_synthesis",))]
    assert result.completion_status == RunStatus.DEGRADED_COMPLETED
    assert result.state.trace[3].outcome == StageOutcome.DEGRADED
    assert result.state.trace[3].reason == ResultReason.FALLBACK
    assert result.executions[3].recovered
    assert len(result.state.errors) == 1
    assert result.state.errors[0].category == category


def test_authorization_violation_stops_execution():
    async def escape(*args):
        return StageExecutionResult({"routing": RoutingDecision(rack_ids=("other",))})

    state = PipelineState(original_query="q", mounted_rack_ids=("allowed",))
    result = run({StageId.QUERY: noop, StageId.ROUTING: escape}, state)
    assert result.completion_status == RunStatus.FAILED
    assert result.state.routing == state.routing
    assert result.state.errors[0].category == ErrorCategory.AUTHORIZATION
    assert result.state.trace[-1].outcome == StageOutcome.FAILED
    assert len(result.executions) == 2
    assert not result.executions[-1].recovered


def test_missing_required_handler():
    result = run({StageId.QUERY: noop, StageId.ROUTING: noop})
    assert result.completion_status == RunStatus.FAILED
    assert result.state.trace[-1].stage_id == StageId.RETRIEVAL
    assert result.state.trace[-1].outcome == StageOutcome.FAILED


def test_evidence_only_takes_precedence_over_degradation():
    state = PipelineState(original_query="q", toggles=StageToggleConfig(synthesis=False))
    result = run({StageId.RETRIEVAL: retrieve}, state)
    assert result.completion_status == RunStatus.EVIDENCE_ONLY
    assert result.state.trace[-1].outcome == StageOutcome.BYPASSED
    assert result.state.selected_context_ids == ("doc",)


def test_insufficient_evidence_requires_committed_answer():
    async def insufficient(*args):
        return StageExecutionResult(
            {"answer": AnswerObject(text="Insufficient evidence")}, insufficient_evidence=True
        )

    handlers = dict.fromkeys(StageId, noop)
    handlers[StageId.SYNTHESIS] = insufficient
    result = run(handlers)
    assert result.completion_status == RunStatus.INSUFFICIENT_EVIDENCE
    assert result.state.trace[-1].outcome == StageOutcome.COMMITTED
    assert result.state.answer.text == "Insufficient evidence"

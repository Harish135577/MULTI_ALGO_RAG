import asyncio
import sys
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
from unittest.mock import MagicMock, Mock

import pytest

BACKEND = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND))

from core import orchestrator
from core.adapters import build_default_gas2_orchestrator
from core.contracts import (
    AnswerObject,
    ErrorCategory,
    Evidence,
    PipelineState,
    QueryVariant,
    ResultReason,
    RoutingDecision,
    ScoreType,
    StageId,
    StageOutcome,
    StageToggleConfig,
    record_bypass_transition,
)
from core.merge import fuse_evidence_lists, guard_evidence_selection
from core.orchestrator import (
    EmptyResult,
    PipelineOrchestrator,
    PipelineRun,
    RunStatus,
    StageExecutionResult,
)


def passage(key, kind=ScoreType.COSINE_SIMILARITY):
    return Evidence(
        evidence_id=key, content=key, title_or_url="Notes", source_url=None,
        dia_level="L0", score=0.5, score_type=kind,
    )


async def query(state, algorithms, adapters):
    return StageExecutionResult({"query_variants": (QueryVariant(text="variant"),)})


async def route(state, algorithms, adapters):
    return StageExecutionResult({"routing": RoutingDecision(shard_ids=("s",))})


async def retrieve(state, algorithms, adapters):
    items = (passage("a"), passage("b"))
    return StageExecutionResult({"evidence_ledger": items, "selected_context_ids": ("a", "b")})


async def optimize(state, algorithms, adapters):
    return StageExecutionResult({"selected_context_ids": state.selected_context_ids[:1]})


async def synthesize(state, algorithms, adapters):
    return StageExecutionResult(
        {"answer": AnswerObject(text="answer")},
        insufficient_evidence=not state.selected_context_ids,
    )


HANDLERS = dict(zip(StageId, (query, route, retrieve, optimize, synthesize), strict=True))


def test_all_toggle_paths(monkeypatch):
    bypassed = []

    def check_identity(state, stage_id, *, expected_version):
        before = state.semantic_fingerprint()
        after = record_bypass_transition(state, stage_id, expected_version=expected_version)
        assert before == after.semantic_fingerprint()
        bypassed.append(stage_id)
        return after

    monkeypatch.setattr(orchestrator, "record_bypass_transition", check_identity)
    pipeline = PipelineOrchestrator(HANDLERS)
    for mask in range(32):
        bypassed.clear()
        flags = StageToggleConfig.from_bitmask(mask)
        state = PipelineState(original_query="question", toggles=flags)
        run = asyncio.run(pipeline.run(state))
        assert isinstance(run, PipelineRun)
        assert not run.state.errors, f"{mask:05b}"
        assert run.state.state_version == len(run.state.trace) == 5
        disabled = []
        for version, stage in enumerate(StageId, start=1):
            event = run.state.trace[version - 1]
            assert event.stage_id == stage
            assert event.state_version == version
            if getattr(flags, stage.value):
                assert event.outcome == StageOutcome.COMMITTED
            else:
                disabled.append(stage)
                assert event.outcome == StageOutcome.BYPASSED
        assert disabled == bypassed
        expected = RunStatus.COMPLETED
        if flags.retrieval and not flags.synthesis:
            expected = RunStatus.EVIDENCE_ONLY
        if flags.synthesis and not flags.retrieval:
            expected = RunStatus.INSUFFICIENT_EVIDENCE
        assert run.completion_status == expected, f"{mask:05b}"


@pytest.mark.parametrize("mask,category", [
    (31, ErrorCategory.TIMEOUT),
    (30, ErrorCategory.INTERNAL),
    (28, ErrorCategory.VALIDATION),
])
def test_optimizer_failure_retains_context(mask, category):
    async def faulty(state, algorithms, adapters):
        if category == ErrorCategory.TIMEOUT:
            await asyncio.sleep(1)
        if category == ErrorCategory.INTERNAL:
            raise RuntimeError("optimizer failed")
        return StageExecutionResult({"selected_context_ids": ("unknown",), "evidence_ledger": ()})

    handlers = {**HANDLERS, StageId.RERANKING: faulty}
    pipeline = PipelineOrchestrator(handlers, stage_timeouts={StageId.RERANKING: 0.02})
    state = PipelineState(original_query="q", toggles=StageToggleConfig.from_bitmask(mask))
    run = asyncio.run(pipeline.run(state))
    assert run.completion_status == RunStatus.DEGRADED_COMPLETED
    assert run.state.errors[0].category == category
    assert run.state.trace[3].outcome == StageOutcome.DEGRADED
    assert run.state.selected_context_ids == ("a", "b")
    assert run.state.answer.text == "answer"


def test_no_results_is_not_a_fault():
    async def empty(*args):
        return EmptyResult()

    pipeline = PipelineOrchestrator({**HANDLERS, StageId.RETRIEVAL: empty})
    run = asyncio.run(pipeline.run(PipelineState(original_query="q")))
    assert run.state.trace[2].reason == ResultReason.NO_RESULTS
    assert run.state.trace[2].outcome == StageOutcome.COMMITTED
    assert not run.state.errors
    assert run.completion_status == RunStatus.INSUFFICIENT_EVIDENCE


def test_fusion_and_coverage_guards():
    async def mixed(state, algorithms, adapters):
        assert "rank_or_calibrated_fusion" in adapters
        items = fuse_evidence_lists([
            (passage("a"), passage("b")), (passage("b", ScoreType.BM25),)
        ])
        return StageExecutionResult({
            "evidence_ledger": items,
            "selected_context_ids": tuple(item.evidence_id for item in items),
        })

    async def aggressive(state, algorithms, adapters):
        assert "coverage_preserving_evidence_guard" in adapters
        ids = guard_evidence_selection(state.evidence_ledger, ["missing"])
        return StageExecutionResult({"selected_context_ids": ids})

    flags = StageToggleConfig(selected_algorithms={
        StageId.RETRIEVAL: ("dense_vector", "bm25"),
        StageId.RERANKING: ("mmr", "deduplication"),
    })
    handlers = {**HANDLERS, StageId.RETRIEVAL: mixed, StageId.RERANKING: aggressive}
    pipeline = PipelineOrchestrator(handlers)
    run = asyncio.run(pipeline.run(PipelineState(original_query="q", toggles=flags)))
    assert run.completion_status == RunStatus.COMPLETED
    assert run.state.selected_context_ids == ("b",)
    assert len(run.state.evidence_ledger) == 2
    restored = PipelineState.model_validate_json(run.state.model_dump_json())
    best = restored.evidence_ledger[0]
    assert type(best) is Evidence
    assert best.calibrated_score == pytest.approx(1 / 62 + 1 / 61)
    assert best.transformation_history == ("rrf",)
    assert best.original_score == 0.5
    assert restored.to_api_response()["sources"][0]["score"] == best.calibrated_score


@pytest.fixture
def legacy(monkeypatch):
    # Exercise the actual retrieval and chunk projection without loading the embedding model.
    for name in ("cskg", "sfe", "llm_engine"):
        monkeypatch.setitem(sys.modules, name, Mock())
    spec = spec_from_file_location("retrieval", BACKEND / "retrieval.py")
    module = module_from_spec(spec)
    monkeypatch.setitem(sys.modules, "retrieval", module)
    spec.loader.exec_module(module)
    module.compute_query_fingerprint.return_value = [0.5]
    module.generate_offline_answer.return_value = "Grounded answer"
    module.get_one_hop_neighbors.return_value = []
    return module


def test_default_adapter_chat_response(legacy):
    conn = MagicMock()
    cursor = conn.cursor.return_value.__enter__.return_value
    cursor.fetchall.return_value = [
        {"content": "First", "rackId": "r2", "shardId": None, "dense_score": 0.81234,
         "metadata": {"source_url": "https://example.org"}},
        {"content": "Second", "rackId": None, "shardId": "s", "dense_score": 0.6,
         "shard_title": "Notes", "metadata": {}},
    ]
    state = PipelineState.from_chat_request({
        "query": " question ", "rack_ids": ["r1", "r2"], "shard_ids": ["s"], "model": "mistral",
    })
    pipeline = build_default_gas2_orchestrator(lambda: conn)
    run = asyncio.run(pipeline.run(state))
    assert run.completion_status == RunStatus.COMPLETED
    assert run.state.evidence_ledger[0].rack_id == "r2"
    assert run.state.evidence_ledger[1].shard_id == "s"
    assert run.state.to_api_response() == {
        "answer": "Grounded answer",
        "chunks_used": 2,
        "gas2_trace": {
            "mode": "MOUNTED_SHARDS_AND_RACKS",
            "mounted_shard_ids": ["s"], "mounted_rack_ids": ["r1", "r2"],
            "stage1_routed_shards": [], "stage2_graph_neighbors": [],
            "total_shards": 0, "shards_searched": 0, "search_space_reduction_pct": 0.0,
        },
        "sources": [
            {"title_or_url": "https://example.org", "source_type": "rack", "score": 0.8123},
            {"title_or_url": "Shard: Notes", "source_type": "shard", "score": 0.6},
        ],
    }
    legacy.generate_offline_answer.assert_called_once_with(
        query="question",
        chunks=[
            {"content": "First", "source_url": "https://example.org",
             "title_or_url": "https://example.org", "dia_level": "L0", "score": 0.8123},
            {"content": "Second", "source_url": None,
             "title_or_url": "Shard: Notes", "dia_level": "L0", "score": 0.6},
        ],
        selected_model="mistral",
    )
    conn.close.assert_called_once()


def test_global_routing_reuses_planned_shards(legacy):
    routing = MagicMock()
    cursor = routing.cursor.return_value.__enter__.return_value
    cursor.fetchone.return_value = {"total": 4}
    cursor.fetchall.return_value = [
        {"id": "s", "title": "Notes", "category": "General", "similarity": 0.8},
    ]
    search = MagicMock()
    chunks = search.cursor.return_value.__enter__.return_value
    chunks.fetchall.return_value = []
    pipeline = build_default_gas2_orchestrator(Mock(side_effect=[routing, search]))
    run = asyncio.run(pipeline.run(PipelineState(original_query="question")))
    assert run.completion_status == RunStatus.INSUFFICIENT_EVIDENCE
    assert not run.state.errors
    assert run.state.gas2_trace.mode == "GAS2_THREE_STAGE"
    assert run.state.gas2_trace.search_space_reduction_pct == 75.0
    assert chunks.execute.call_args.args[1][2] == ["s"]
    assert run.state.trace[2].reason == ResultReason.NO_RESULTS
    routing.close.assert_called_once()
    search.close.assert_called_once()


def test_unmounted_row_cannot_reach_synthesis(legacy):
    conn = MagicMock()
    cursor = conn.cursor.return_value.__enter__.return_value
    cursor.fetchall.return_value = [
        {"content": "Restricted", "rackId": "other", "shardId": None, "metadata": {}},
    ]
    state = PipelineState(original_query="question", mounted_rack_ids=("allowed",))
    pipeline = build_default_gas2_orchestrator(lambda: conn)
    run = asyncio.run(pipeline.run(state))
    assert run.completion_status == RunStatus.FAILED
    assert run.state.errors[-1].category == ErrorCategory.AUTHORIZATION
    assert not run.state.evidence_ledger
    legacy.generate_offline_answer.assert_not_called()
    conn.close.assert_called_once()

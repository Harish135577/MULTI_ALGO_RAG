import asyncio
import sys
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, Mock

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import retrieval
from core import adapters
from core.compatibility import DEFAULT_ALGORITHM_REGISTRY
from core.contracts import Evidence, PipelineConfig, PipelineState, StageId
from core.orchestrator import PipelineOrchestrator, RunStatus


def execute(factory, mask: int, mounts: tuple[str, ...] = (), **selections: list[str]) -> PipelineState:
    pipeline = adapters.build_default_gas2_orchestrator(factory)
    run = asyncio.run(pipeline.run(PipelineState(
        original_query="release", mounted_shard_ids=mounts,
        pipeline_config=PipelineConfig(stage_mask=mask, selected_algorithms=selections),
    )))
    assert not run.state.errors
    return run.state


@pytest.fixture
def search(monkeypatch):
    conn = MagicMock()
    cursor = conn.cursor.return_value.__enter__.return_value
    cursor.fetchall.return_value = [{
        "id": "c1", "documentId": "doc", "shardId": "s", "content": "release",
        "dense_score": 0.9, "lexical_score": 0.2,
    }]
    monkeypatch.setattr(retrieval, "compute_query_fingerprint", Mock(return_value=[1.0]))
    monkeypatch.setattr(retrieval, "stage1_route_shards", Mock(return_value=([
        {"shard_id": "s", "title": "Notes", "category": None, "similarity": 0.9},
    ], 5)))
    monkeypatch.setattr(retrieval, "get_one_hop_neighbors", Mock(return_value=[{
        "shard_id": "n", "via_shard_id": "s", "title": "Related", "relation_type": "shared",
        "weight": 0.8, "shared_entities": "release",
    }]))
    return Mock(return_value=conn), cursor


def test_graph_is_optional(search):
    factory, cursor = search
    base = execute(factory, 6, routing=["gas2_shard_router"])
    retrieval.get_one_hop_neighbors.assert_not_called()
    assert base.routing.shard_ids == ("s",)
    expanded = execute(factory, 6, routing=["gas2_shard_router", "cskg_expansion"])
    retrieval.get_one_hop_neighbors.assert_called_once_with(cursor, ["s"], max_neighbors=2)
    assert expanded.routing.shard_ids == ("s", "n")
    assert cursor.execute.call_args.args[1][2] == ["s", "n"]


def test_metadata_gate_is_closed_without_mounts(search):
    factory, _ = search
    result = execute(factory, 6, routing=["metadata_router"])
    assert result.routing.shard_ids == result.evidence_ledger == ()
    factory.assert_not_called()
    scoped = execute(factory, 6, ("s",), routing=["metadata_router"])
    assert scoped.evidence_ledger[0].shard_id == "s"
    retrieval.stage1_route_shards.assert_not_called()


@pytest.mark.parametrize("mounts", [(), ("s",)])
@pytest.mark.parametrize("algorithms,dense,lexical", [
    (["dense_vector"], 1, 0),
    (["lexical_fts"], 0, 1),
    (["gas2_retrieval"], 1, 1),
    (["dense_vector", "lexical_fts"], 1, 1),
])
def test_bypass_and_branch_dispatch(search, monkeypatch, mounts, algorithms, dense, lexical):
    factory, cursor = search
    fuse = Mock(wraps=retrieval.fuse_evidence_lists)
    monkeypatch.setattr(retrieval, "fuse_evidence_lists", fuse)
    state = execute(factory, 4, mounts, retrieval=algorithms)
    retrieval.stage1_route_shards.assert_not_called()
    retrieval.get_one_hop_neighbors.assert_not_called()
    if not dense:
        retrieval.compute_query_fingerprint.assert_not_called()
    trace = state.gas2_trace
    assert trace.routing_bypassed
    assert state.to_api_response(True)["pase_meta"]["routing_bypassed"]
    assert trace.retrieval_mode == ("gas2_retrieval" if dense and lexical else algorithms[0])
    assert (trace.dense_candidates, trace.lexical_candidates) == (dense, lexical)
    calls = cursor.execute.call_args_list
    assert len(calls) == dense + lexical
    for call in calls:
        sql, params = call.args
        assert "LIMIT %s" in sql and params[-1] == 20
        assert ('c."shardId" = ANY' in sql) == bool(mounts)
        if not mounts:
            assert 's."isEncrypted" = false' in sql
    if dense:
        assert "<=>" in calls[0].args[0] and "@@" not in calls[0].args[0]
    if lexical:
        assert "@@" in calls[-1].args[0] and "ts_rank" in calls[-1].args[0]
        if not dense:
            assert "<=>" not in calls[-1].args[0]
    assert fuse.call_count == dense * lexical
    if dense and lexical:
        assert fuse.call_args.kwargs["rrf_k"] == 60
        assert state.evidence_ledger[0].calibrated_score == pytest.approx(1.35 / 61)


def test_optimizer_order_and_floor(monkeypatch):
    items = tuple(Evidence(
        evidence_id=key, content=text, score=score, title_or_url="Notes",
        source_url=None, dia_level="L0",
    ) for key, text, score in [
        ("a", "Release date", 0.95), ("b", " RELEASE   date!", 0.94), ("c", "Price", 0.9),
    ])

    def optimize(algorithm: str) -> tuple[str, ...]:
        state = PipelineState(
            original_query="q", evidence_ledger=items, selected_context_ids=("a", "b", "c"),
            pipeline_config=PipelineConfig(stage_mask=8, selected_algorithms={"reranking": [algorithm]}),
        )
        run = asyncio.run(adapters.build_default_gas2_orchestrator(Mock()).run(state))
        assert not run.state.errors and run.state.evidence_ledger == items
        return run.state.selected_context_ids

    assert optimize("deduplication") == ("a", "c")
    assert optimize("mmr") == ("a", "c", "b")
    monkeypatch.setattr(adapters, "deduplicate", Mock(return_value=[]))
    assert optimize("deduplication") == ("a",)


def test_grounding_and_fallback(search, monkeypatch):
    factory, _ = search
    generate = Mock(return_value={
        "answer": "[1] [2] [chunk:c1] [chunk:fake] [source:doc]",
        "used_fallback": True, "fallback_reason": "ollama_unavailable", "model_used": None,
    })
    monkeypatch.setattr(retrieval, "synthesize_grounded_answer_detailed", generate)
    result = execute(factory, 20, synthesis=["offline_llm_synthesis", "citation_grounding"])
    generate.assert_called_once()
    meta = result.to_api_response(True)["pase_meta"]
    assert meta["trace"][-1]["fallback_reason"] == "ollama_unavailable"
    assert meta["citation_grounding"] == {
        "citations_found": 5, "citations_verified": 3,
        "unverified_citations": ["[2]", "[chunk:fake]"],
    }


@pytest.mark.parametrize("bridges", [{}, {"rank_or_calibrated_fusion": StageId.ROUTING}])
def test_bridge_must_be_active_before_query(bridges):
    handler = AsyncMock()
    pipeline = PipelineOrchestrator(dict.fromkeys(StageId, handler), active_adapters=bridges)
    config = PipelineConfig(stage_mask=5, selected_algorithms={"retrieval": ["dense_vector", "lexical_fts"]})
    run = asyncio.run(pipeline.run(PipelineState(original_query="q", pipeline_config=config)))
    assert run.completion_status == RunStatus.FAILED
    assert "rank_or_calibrated_fusion" in run.state.errors[0].message
    handler.assert_not_called()


def test_descriptor_requirement_and_router_conflict():
    handler = AsyncMock()
    registry = dict(DEFAULT_ALGORITHM_REGISTRY)
    registry["dense_vector"] = registry["dense_vector"].model_copy(update={"required_adapters": ("unknown",)})
    pipeline = PipelineOrchestrator(dict.fromkeys(StageId, handler), registry=registry)
    for selections in ({"retrieval": ["dense_vector"]}, {"routing": ["metadata_router", "gas2_shard_router"]}):
        config = PipelineConfig(stage_mask=7, selected_algorithms=selections)
        run = asyncio.run(pipeline.run(PipelineState(original_query="q", pipeline_config=config)))
        assert run.completion_status == RunStatus.FAILED
        assert not run.executions
    handler.assert_not_called()

import ast
import hashlib
import sys
from pathlib import Path
from typing import List
from unittest.mock import Mock

import pytest
from pydantic import BaseModel, ValidationError

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from core.contracts import (
    AnswerObject,
    AuthorizationBoundaryError,
    ContractViolationError,
    Evidence,
    ImmutableFieldViolationError,
    PipelineState,
    RoutingDecision,
    StageId,
    StageOutcome,
    StageToggleConfig,
    VersionConflictError,
    commit_transition,
    record_bypass_transition,
)


def chunk(title, url=None):
    return {
        "content": "Example text",
        "source_url": url,
        "title_or_url": title,
        "dia_level": "L0",
        "score": 0.8123,
    }


@pytest.fixture
def state():
    return PipelineState.from_chat_request({"query": "  What changed?  "})


def commit(state, **updates):
    return commit_transition(
        state, StageId.RETRIEVAL, expected_version=state.state_version, updates=updates
    )


def test_chat_round_trip():
    chunks = [chunk("Shard: Notes"), chunk("https://example.org", "https://example.org")]
    trace = {
        "mode": "MOUNTED_SHARDS_AND_RACKS",
        "mounted_shard_ids": ["s"],
        "mounted_rack_ids": ["r"],
        "stage1_routed_shards": [],
        "stage2_graph_neighbors": [],
        "total_shards": 0,
        "shards_searched": 0,
        "search_space_reduction_pct": 0.0,
    }
    # Isolate the endpoint from application startup and model loading.
    path = Path(__file__).parents[1] / "main.py"
    module = ast.parse(path.read_text())
    names = {"ChatQueryRequest", "query_workspace_chat"}
    module.body = [node for node in module.body if getattr(node, "name", None) in names]
    for node in module.body:
        node.decorator_list = []
    scope = {
        "BaseModel": BaseModel,
        "List": List,
        "get_db_connection": Mock(),
        "run_gas2_retrieval": Mock(return_value=(chunks, trace)),
        "synthesize_grounded_answer": Mock(return_value="Answer"),
    }
    exec(compile(module, str(path), "exec"), scope)
    request = scope["ChatQueryRequest"](query="  question ", shard_ids=["s"], rack_ids=["r"])
    expected = scope["query_workspace_chat"](request)
    initial = PipelineState.from_chat_request(request)
    assert initial.original_query == "question"
    assert (initial.model, initial.online, initial.top_k) == ("llama3-8b", False, 5)
    shard = Evidence.from_legacy_chunk(chunks[0], shard_id="s")
    rack = Evidence.from_legacy_chunk(chunks[1], rack_id="r")
    result = commit(
        initial,
        evidence_ledger=(rack, shard),
        selected_context_ids=(shard.evidence_id, rack.evidence_id),
        answer=AnswerObject(text="Answer"),
        gas2_trace=trace,
    )
    assert result.to_api_response() == expected
    assert result.to_api_response(include_pase_meta=True)["pase_meta"]["state_version"] == 1
    request.shard_ids.clear()
    trace["mounted_rack_ids"].clear()
    assert result.mounted_shard_ids == ("s",)
    assert result.gas2_trace.mounted_rack_ids == ("r",)
    assert PipelineState.model_validate_json(result.model_dump_json()) == result


def test_boundary_fields_are_locked(state):
    changes = {
        "request_id": "other", "schema_version": "2", "original_query": "other",
        "mounted_rack_ids": ("r",), "mounted_shard_ids": ("s",),
        "model": "other", "online": True, "top_k": 10,
    }
    for field, value in changes.items():
        with pytest.raises(ImmutableFieldViolationError):
            commit(state, **{field: value})
    with pytest.raises(ValidationError):
        state.top_k = 10
    with pytest.raises(ValidationError):
        state.routing.shard_ids = ("s",)


def test_bypass_identity(state):
    state = commit(state, answer=AnswerObject(text="unchanged"))
    for stage in StageId:
        result = record_bypass_transition(state, stage, expected_version=1)
        assert result.semantic_fingerprint() == state.semantic_fingerprint()
        assert result.trace[:-1] == state.trace
        assert result.trace[-1].outcome == StageOutcome.BYPASSED
        assert result.trace[-1].stage_id == stage
        assert result.trace[-1].state_version == result.state_version == 2
    with pytest.raises(ContractViolationError):
        commit_transition(
            state, StageId.QUERY, expected_version=1,
            outcome=StageOutcome.BYPASSED, updates={"answer": None},
        )


def test_mounted_authorization():
    state = PipelineState(original_query="q", mounted_rack_ids=("r",), mounted_shard_ids=("s",))
    for source in ({}, {"rack_id": "x"}, {"shard_id": "x"}, {"rack_id": "r", "shard_id": "x"}):
        item = Evidence.from_legacy_chunk(chunk("Notes"), **source)
        with pytest.raises(AuthorizationBoundaryError):
            commit(state, evidence_ledger=(item,))
    for routing in (RoutingDecision(rack_ids=("x",)), RoutingDecision(shard_ids=("x",))):
        with pytest.raises(AuthorizationBoundaryError):
            commit(state, routing=routing)


def test_single_mount_cannot_expand_to_other_source():
    rack = PipelineState(original_query="q", mounted_rack_ids=("r",))
    shard = PipelineState(original_query="q", mounted_shard_ids=("s",))
    with pytest.raises(AuthorizationBoundaryError):
        commit(rack, routing=RoutingDecision(shard_ids=("s",)))
    with pytest.raises(AuthorizationBoundaryError):
        commit(shard, routing=RoutingDecision(rack_ids=("r",)))


def test_provenance_is_stable_and_checked():
    item = Evidence.from_legacy_chunk(chunk("Notes"))
    other = Evidence.from_legacy_chunk(chunk("Notes"))
    assert item.provenance_hash == other.provenance_hash
    assert len(bytes.fromhex(item.provenance_hash)) == hashlib.sha256().digest_size
    with pytest.raises(ValidationError):
        Evidence.model_validate({**item.model_dump(), "content": "tampered"})


def test_ledger_and_context_integrity(state):
    first = Evidence.from_legacy_chunk(chunk("First"), evidence_id="a")
    second = Evidence.from_legacy_chunk(chunk("Second"), evidence_id="b")
    state = commit(state, evidence_ledger=(first,))
    for ledger in ((), (second,), (second, first), (first, first)):
        with pytest.raises(ContractViolationError):
            commit(state, evidence_ledger=ledger)
    for ids in (("missing",), ("a", "a")):
        with pytest.raises(ContractViolationError):
            commit(state, selected_context_ids=ids)
    result = commit(state, evidence_ledger=(first, second), selected_context_ids=("b",))
    assert result.to_api_response()["chunks_used"] == 1
    assert result.to_api_response()["sources"][0]["title_or_url"] == "Second"


def test_failed_transition_leaves_snapshot_intact(state):
    before = state.model_dump_json()
    with pytest.raises(VersionConflictError):
        commit_transition(state, StageId.QUERY, expected_version=1)
    with pytest.raises(VersionConflictError):
        record_bypass_transition(state, StageId.QUERY, expected_version=1)
    for changes in ({"answer": {"text": 42}}, {"unknown": True}, {"trace": ()}, {"state_version": 9}):
        with pytest.raises(ContractViolationError):
            commit(state, **changes)
    assert state.model_dump_json() == before
    assert commit(state).state_version == 1


def test_all_toggle_bitmasks():
    for mask in range(32):
        flags = StageToggleConfig.from_bitmask(mask)
        assert flags.bitmask == mask
        assert flags.selected_algorithms == {}
        for bit, stage in enumerate(StageId):
            assert getattr(flags, stage.value) == bool(mask & (1 << bit))
    for invalid in (-1, 32, True, 2.0, "1"):
        with pytest.raises(ContractViolationError):
            StageToggleConfig.from_bitmask(invalid)


def test_algorithm_selection_round_trip():
    config = StageToggleConfig(selected_algorithms={StageId.RETRIEVAL: ("bm25",)})
    assert config.bitmask == 31
    assert StageToggleConfig.model_validate_json(config.model_dump_json()) == config
    assert StageToggleConfig().selected_algorithms == {}

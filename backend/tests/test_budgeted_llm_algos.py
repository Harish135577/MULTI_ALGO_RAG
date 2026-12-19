import asyncio
import json
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import BoundedSemaphore, Event
from unittest.mock import MagicMock, Mock

import httpx
import pytest
from fastapi.testclient import TestClient

BACKEND = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND))

import llm_engine
import retrieval
from core.adapters import build_default_gas2_orchestrator
from core.contracts import PipelineConfig, PipelineState, StageOutcome
from core.inference import current_budget
from core.orchestrator import RunStatus

KEY = "pc3-session-credential"
QUESTION = "What changed?"
SYNTHESIS = ["offline_llm_synthesis", "self_critique"]


def response(text: str, *, online: bool = False) -> httpx.Response:
    message = {"content": text}
    body = {"choices": [{"message": message}]} if online else {"message": message}
    return httpx.Response(200, json=body)


@pytest.fixture(autouse=True)
def isolated(monkeypatch):
    for name in ("OLLAMA_BASE_URL", "LLM_MAX_CALLS", "LLM_LOCAL_BUDGET_SEC", "LLM_LOCAL_RESERVE_SEC",
                 "LLM_ONLINE_BUDGET_SEC", "LLM_ONLINE_RESERVE_SEC"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(llm_engine, "_OLLAMA_SLOTS", BoundedSemaphore(1))
    send = Mock(side_effect=AssertionError("Unexpected provider request"))
    monkeypatch.setattr(llm_engine._ProviderTransport, "handle_request", send)
    return send


@pytest.fixture
def search(monkeypatch):
    connection = MagicMock()
    cursor = connection.cursor.return_value.__enter__.return_value
    cursor.fetchall.return_value = [{
        "id": "chunk", "shardId": "notes", "content": "A change was announced.", "dense_score": 0.8,
    }]
    embed = Mock(side_effect=lambda text: [1.0] if text == QUESTION else [0.5])
    route = Mock(return_value=([
        {"shard_id": "notes", "title": "Notes", "category": None, "similarity": 0.9},
    ], 4))
    monkeypatch.setattr(retrieval, "compute_query_fingerprint", embed)
    monkeypatch.setattr(retrieval, "stage1_route_shards", route)
    monkeypatch.setattr(retrieval, "get_one_hop_neighbors", Mock(return_value=[]))
    monkeypatch.setattr(retrieval, "fuse_evidence_lists", Mock(wraps=retrieval.fuse_evidence_lists))
    return connection, cursor


def run(search, mask: int, **selections: list[str]) -> PipelineState:
    pipeline = build_default_gas2_orchestrator(lambda: search[0])
    config = PipelineConfig(stage_mask=mask, selected_algorithms=selections)
    result = asyncio.run(pipeline.run(PipelineState(original_query=QUESTION, pipeline_config=config)))
    assert not result.state.errors
    assert result.completion_status != RunStatus.FAILED
    return result.state


def test_hyde_dense_route_and_fusion(search, isolated):
    isolated.side_effect = [response("Hypothetical change")]
    state = run(search, 7, query=["hyde"], retrieval=["dense_vector"])
    assert [call.args[0] for call in retrieval.compute_query_fingerprint.call_args_list] == [
        QUESTION, "Hypothetical change",
    ]
    assert retrieval.stage1_route_shards.call_args.args[1] == "[1.000000]"
    assert "original_query_routing_guard" in state.compatibility.required_adapters
    assert state.routing.query_vec == (1.0,)
    assert state.evidence_ledger[0].calibrated_score == pytest.approx(2 / 61)
    retrieval.fuse_evidence_lists.assert_called_once()
    meta = state.to_api_response(True)["pase_meta"]
    assert meta["hyde_generated"] and meta["llm_calls_used"] == 1
    request = isolated.call_args.args[0]
    assert request.url.path == "/api/chat"
    assert json.loads(request.content)["options"]["num_predict"] == 140


def test_combined_transforms_single_pass_and_call_limit(search, isolated):
    isolated.side_effect = [
        response("Possible answer"),
        response("1. WHAT changed?\n2. Release notes\n- release notes\nLatest changes\nIgnored"),
        response("Draft [1]"),
    ]
    state = run(search, 23, query=["multi_query", "hyde"], synthesis=SYNTHESIS)
    assert [variant.text for variant in state.query_variants] == ["Release notes", "Latest changes"]
    assert state.answer.text == "Draft [1]"
    assert isolated.call_count == 3
    assert retrieval.stage1_route_shards.call_count == 1
    assert retrieval.fuse_evidence_lists.call_count == 1
    assert retrieval.fuse_evidence_lists.call_args.kwargs["rrf_k"] == 60
    assert len(retrieval.fuse_evidence_lists.call_args.args[0]) == 7
    assert state.evidence_ledger[0].calibrated_score == pytest.approx((4 + 3 * 0.35) / 61)
    assert state.evidence_ledger[0].transformation_history == ("rrf",)
    for call in search[1].execute.call_args_list:
        assert ["notes"] in call.args[1]
    meta = state.to_api_response(True)["pase_meta"]
    assert meta["query_variants_count"] == 2 and meta["hyde_generated"]
    assert meta["llm_calls_used"] == 3 and meta["llm_budget_exhausted"]
    assert meta["self_critique_skipped_reason"] == "budget_exhausted"


def test_lexical_variants_preserve_mode(search, isolated):
    isolated.side_effect = [response("New release\nUpdate")]
    state = run(search, 5, query=["hyde", "multi_query"], retrieval=["lexical_fts"])
    retrieval.compute_query_fingerprint.assert_not_called()
    assert state.gas2_trace.lexical_candidates == 3
    assert state.inference.hyde_skipped_reason == "dense_disabled"
    assert state.inference.llm_calls_used == 1
    retrieval.fuse_evidence_lists.assert_called_once()


@pytest.mark.parametrize("setting,value", [
    ("LLM_MAX_CALLS", "1"), ("LLM_LOCAL_BUDGET_SEC", "30"),
])
def test_synthesis_reserve(search, isolated, monkeypatch, setting, value):
    monkeypatch.setenv(setting, value)
    isolated.side_effect = [response("Grounded [1]")]
    state = run(search, 21, query=["hyde", "multi_query"])
    assert state.answer.text == "Grounded [1]"
    assert state.inference.llm_calls_used == 1
    assert state.inference.hyde_skipped_reason == state.inference.multi_query_skipped_reason == "budget_exhausted"
    assert state.trace[0].outcome == StageOutcome.DEGRADED
    assert state.trace[-1].outcome == StageOutcome.COMMITTED
    assert "CONTEXT PASSAGES" in json.loads(isolated.call_args.args[0].content)["messages"][1]["content"]


def test_transform_timeout_keeps_original(search, isolated):
    isolated.side_effect = [httpx.ReadTimeout(KEY), response("Answer [1]")]
    state = run(search, 23, query=["hyde"])
    assert not state.hyde_passage and not state.query_variants
    assert state.trace[0].outcome == StageOutcome.DEGRADED
    retrieval.compute_query_fingerprint.assert_called_once_with(QUESTION)
    assert state.answer.text == "Answer [1]"
    assert KEY not in state.model_dump_json()


@pytest.mark.parametrize("refinement,reason", [
    (httpx.ReadTimeout(KEY), "timeout"), (httpx.ConnectError(KEY), "generation_failed"),
    (response("Revised [99]"), "unverified_citations"), (response("Uncited"), "unverified_citations"),
    (response("Revised [1]"), None),
])
def test_critique_checks_ledger_and_preserves_draft(search, isolated, refinement, reason):
    isolated.side_effect = [response("Draft [1]"), refinement]
    state = run(search, 20, synthesis=SYNTHESIS)
    assert "evidence_ledger_claim_verifier" in state.compatibility.required_adapters
    assert state.answer.text == ("Draft [1]" if reason else "Revised [1]")
    meta = state.to_api_response(True)["pase_meta"]
    assert meta["self_critique_skipped_reason"] == reason
    assert meta["self_critique_applied"] is (reason is None)
    assert meta["self_critique_revised"] is (reason is None)
    assert meta["citation_grounding"]["citations_verified"] == 1
    assert meta["llm_calls_used"] == 2
    prompt = json.loads(isolated.call_args.args[0].content)["messages"][1]["content"]
    assert "Draft [1]" in prompt and "A change was announced." in prompt
    assert KEY not in state.model_dump_json()


def test_snippets_skip_critique(search, isolated):
    isolated.side_effect = [httpx.ConnectError(KEY)]
    state = run(search, 20, synthesis=SYNTHESIS)
    assert state.answer.fallback_used and "A change was announced." in state.answer.text
    assert state.inference.self_critique_skipped_reason == "draft_fallback"
    isolated.assert_called_once()


def test_missing_bridges_stop_before_generation(search, isolated):
    pipeline = build_default_gas2_orchestrator(lambda: search[0])
    pipeline.active_adapters.clear()
    config = PipelineConfig(stage_mask=23, selected_algorithms={"query": ["hyde"], "synthesis": SYNTHESIS})
    result = asyncio.run(pipeline.run(PipelineState(original_query=QUESTION, pipeline_config=config)))
    assert result.completion_status == RunStatus.FAILED and not result.executions
    assert {issue.required_adapter for issue in result.state.compatibility.issues} >= {
        "original_query_routing_guard", "evidence_ledger_claim_verifier",
    }
    isolated.assert_not_called()


def test_local_slot_does_not_block_online(isolated):
    entered, release = Event(), Event()

    def respond(request: httpx.Request) -> httpx.Response:
        if request.url.host == "api.groq.com":
            return response("Online", online=True)
        entered.set()
        assert release.wait(3)
        return response("Local")

    isolated.side_effect = respond
    with ThreadPoolExecutor(max_workers=1) as pool:
        first = pool.submit(llm_engine.generate_auxiliary_text, "q", "system", "model")
        try:
            assert entered.wait(2)
            with pytest.raises(llm_engine.ProviderError, match="ollama_timeout"):
                llm_engine.generate_auxiliary_text("q", "system", "model", timeout_sec=0.01)
            assert llm_engine.generate_auxiliary_text("q", "system", "model", True, "groq", api_key=KEY) == "Online"
        finally:
            release.set()
        assert first.result() == "Local"
    assert isolated.call_count == 2


def test_online_chat_shares_credentials_and_isolates_budget(search, isolated, monkeypatch, caplog):
    from importlib.util import module_from_spec, spec_from_file_location

    monkeypatch.setattr("dotenv.load_dotenv", Mock())
    for name in ("analyzer", "crawler", "cskg", "evolution", "ingestion", "router", "sfe"):
        monkeypatch.setitem(sys.modules, name, Mock())
    spec = spec_from_file_location("pc3_app", BACKEND / "main.py")
    app = module_from_spec(spec)
    spec.loader.exec_module(app)
    app.get_db_connection = Mock(return_value=search[0])
    snapshots = []
    original = PipelineState.to_api_response

    def capture(self, include_pase_meta=False):
        snapshots.append(self.model_dump_json())
        return original(self, include_pase_meta)

    monkeypatch.setattr(PipelineState, "to_api_response", capture)
    isolated.side_effect = [
        response(text, online=True)
        for text in ("Possible", "Draft [1]", "Refined [1]", "Possible", "Draft [1]", "Refined [1]")
    ]
    payload = {
        "query": QUESTION, "shard_ids": ["notes"], "online": True, "llm_provider": "groq",
        "model": "requested", "include_pase_meta": True,
        "pipeline_config": {"stage_mask": 21, "selected_algorithms": {"query": ["hyde"], "synthesis": SYNTHESIS}},
    }
    with TestClient(app.app) as client:
        for index in range(2):
            result = client.post("/api/chat/query", json=payload, headers={"X-LLM-API-Key": f"{KEY}-{index}"})
            assert result.status_code == 200
            assert result.json()["answer"] == "Refined [1]"
            meta = result.json()["pase_meta"]
            assert meta["provider"] == "groq" and meta["llm_calls_used"] == 3
            assert KEY not in result.text
    assert len(snapshots) == 2 and KEY not in str(snapshots) + caplog.text
    assert current_budget.get() is None
    assert isolated.call_count == 6
    for index, call in enumerate(isolated.call_args_list):
        request = call.args[0]
        assert request.url.host == "api.groq.com"
        assert request.headers["authorization"] == f"Bearer {KEY}-{index // 3}"
        assert KEY not in request.content.decode()
        assert json.loads(request.content)["model"] == "requested"
        assert request.extensions["timeout"]["read"] <= 45


def test_ollama_retry_respects_remaining_calls(search, isolated, monkeypatch):
    monkeypatch.setenv("LLM_MAX_CALLS", "1")
    isolated.side_effect = [httpx.Response(404)]
    config = PipelineConfig(stage_mask=20, selected_algorithms={"synthesis": SYNTHESIS})
    pipeline = build_default_gas2_orchestrator(lambda: search[0])
    result = asyncio.run(pipeline.run(PipelineState(
        original_query=QUESTION, model="mistral-7b", pipeline_config=config,
    )))
    isolated.assert_called_once()
    assert result.state.answer.fallback_reason == "budget_exhausted"
    assert result.state.inference.llm_budget_exhausted
    assert result.state.inference.llm_calls_used == 1

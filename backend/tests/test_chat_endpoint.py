import sys
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
from unittest.mock import AsyncMock, Mock

import pytest
from fastapi.testclient import TestClient

BACKEND = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND))

from core.contracts import (
    CompatibilityLevel,
    CompatibilityReport,
    ErrorCategory,
    ErrorRecord,
    PipelineState,
    StageId,
)
from core.orchestrator import PipelineRun, RunStatus


URL = "/api/chat/query"
REQUEST = {"query": "  question  ", "shard_ids": ["s"], "model": "mistral", "top_k": 2}
TRACE = {
    "mode": "MOUNTED_SHARDS",
    "mounted_rack_ids": [],
    "mounted_shard_ids": ["s"],
    "stage1_routed_shards": [],
    "stage2_graph_neighbors": [],
    "total_shards": 0,
    "shards_searched": 1,
    "search_space_reduction_pct": 0.0,
}
CHUNKS = [{
    "content": "Passage", "source_url": None, "title_or_url": "Notes",
    "score": 0.75, "dia_level": "L0",
}]
EXPECTED = {
    "answer": "Grounded answer",
    "chunks_used": 1,
    "gas2_trace": TRACE,
    "sources": [{"title_or_url": "Notes", "source_type": "shard", "score": 0.75}],
}


@pytest.fixture
def endpoint(monkeypatch):
    # Avoid loading local models or reading a developer's .env during application import.
    monkeypatch.setattr("dotenv.load_dotenv", Mock())
    monkeypatch.delenv("USE_PASE_ORCHESTRATOR", raising=False)
    for name in ("analyzer", "crawler", "cskg", "evolution", "ingestion", "router", "sfe"):
        monkeypatch.setitem(sys.modules, name, Mock())
    retrieval = Mock()
    retrieval.run_gas2_retrieval.return_value = CHUNKS, TRACE
    retrieval.synthesize_grounded_answer.return_value = "Grounded answer"
    monkeypatch.setitem(sys.modules, "retrieval", retrieval)
    spec = spec_from_file_location("chat_app", BACKEND / "main.py")
    main = module_from_spec(spec)
    spec.loader.exec_module(main)
    main.get_db_connection = Mock()
    main.build_default_gas2_orchestrator = Mock(wraps=main.build_default_gas2_orchestrator)
    with TestClient(main.app) as client:
        yield main, client


@pytest.mark.parametrize("flag", ["false", "true"])
def test_blank_query(endpoint, monkeypatch, flag):
    main, client = endpoint
    monkeypatch.setenv("USE_PASE_ORCHESTRATOR", flag)
    for query in ("", "  \t\n"):
        response = client.post(URL, json={"query": query})
        assert response.status_code == 400
        assert response.json() == {"detail": "Query cannot be empty."}
    main.get_db_connection.assert_not_called()
    main.build_default_gas2_orchestrator.assert_not_called()


def test_default_legacy_path(endpoint):
    main, client = endpoint
    response = client.post(URL, json=REQUEST)
    assert response.status_code == 200
    assert response.json() == EXPECTED
    main.build_default_gas2_orchestrator.assert_not_called()
    conn = main.get_db_connection.return_value
    main.run_gas2_retrieval.assert_called_once_with(
        conn=conn, query="question", rack_ids=None, shard_ids=["s"], top_k=2,
    )
    main.synthesize_grounded_answer.assert_called_once_with(
        "question", CHUNKS, model="mistral", online=False,
    )
    conn.close.assert_called_once()


def test_legacy_connection_closes_on_error(endpoint, monkeypatch):
    main, client = endpoint
    monkeypatch.setenv("USE_PASE_ORCHESTRATOR", "off")
    main.synthesize_grounded_answer.side_effect = RuntimeError("offline")
    with pytest.raises(RuntimeError, match="offline"):
        client.post(URL, json=REQUEST)
    main.get_db_connection.return_value.close.assert_called_once()


def test_opt_in_response_and_metadata(endpoint, monkeypatch):
    main, client = endpoint
    for value in ("1", "True", "YES", "oN"):
        monkeypatch.setenv("USE_PASE_ORCHESTRATOR", value)
        response = client.post(URL, json=REQUEST)
        assert response.status_code == 200
        assert response.json() == EXPECTED
    assert main.build_default_gas2_orchestrator.call_count == 4
    main.build_default_gas2_orchestrator.assert_called_with(main.get_db_connection)

    response = client.post(URL, json={**REQUEST, "include_pase_meta": True})
    assert response.status_code == 200
    body = response.json()
    meta = body.pop("pase_meta")
    assert body == EXPECTED
    assert meta["state_version"] == len(meta["trace"]) == 5
    assert meta["request_id"]

    monkeypatch.setenv("USE_PASE_ORCHESTRATOR", "false")
    assert client.post(URL, json={**REQUEST, "include_pase_meta": True}).json() == EXPECTED


@pytest.mark.parametrize("category,status", [
    (ErrorCategory.AUTHORIZATION, 400),
    (ErrorCategory.VALIDATION, 400),
    (ErrorCategory.INTERNAL, 500),
    (ErrorCategory.TIMEOUT, 500),
])
def test_failed_run_is_sanitized(endpoint, monkeypatch, category, status):
    main, client = endpoint
    monkeypatch.setenv("USE_PASE_ORCHESTRATOR", "true")
    level = CompatibilityLevel.COMPATIBLE
    if category == ErrorCategory.VALIDATION:
        level = CompatibilityLevel.BLOCKED
    error = ErrorRecord(stage_id=StageId.RETRIEVAL, category=category, message="private details")
    state = PipelineState(
        original_query="question", errors=(error,), compatibility=CompatibilityReport(level=level)
    )
    pipeline = Mock()
    pipeline.run = AsyncMock(return_value=PipelineRun(state, RunStatus.FAILED))
    main.build_default_gas2_orchestrator.return_value = pipeline
    response = client.post(URL, json={**REQUEST, "include_pase_meta": True})
    assert response.status_code == status
    assert set(response.json()) == {"detail"}
    assert "private details" not in response.text
    pipeline.run.assert_awaited_once()
    main.run_gas2_retrieval.assert_not_called()
    main.synthesize_grounded_answer.assert_not_called()

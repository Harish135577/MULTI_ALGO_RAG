import hashlib
import json
import sys
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
from unittest.mock import Mock

import pytest
from fastapi.testclient import TestClient

BACKEND = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND))

from core.compatibility import DEFAULT_ALGORITHM_REGISTRY


URL = "/api/chat/query"
QUESTION = {"query": "What changed?", "shard_ids": ["notes"]}
TRACE = {
    "mode": "MOUNTED_SHARDS",
    "mounted_shard_ids": ["notes"],
    "mounted_rack_ids": [],
    "stage1_routed_shards": [],
    "stage2_graph_neighbors": [],
    "total_shards": 0,
    "shards_searched": 1,
    "search_space_reduction_pct": 0.0,
    "fusion_method": "rrf",
    "dense_candidates": 1,
    "lexical_candidates": 0,
}
CHUNK = {
    "content": "Release notes", "title_or_url": "Notes", "source_url": None,
    "shard_id": "notes", "dia_level": "L0", "score": 0.9,
}


@pytest.fixture
def endpoint(monkeypatch):
    monkeypatch.delenv("USE_PASE_ORCHESTRATOR", raising=False)
    monkeypatch.setattr("dotenv.load_dotenv", Mock())
    for name in ("analyzer", "crawler", "cskg", "evolution", "ingestion", "router", "sfe"):
        monkeypatch.setitem(sys.modules, name, Mock())
    retrieval = Mock()
    retrieval.run_gas2_retrieval.return_value = [CHUNK], TRACE
    retrieval.synthesize_grounded_answer.return_value = "Answer"
    monkeypatch.setitem(sys.modules, "retrieval", retrieval)
    spec = spec_from_file_location("pipeline_app", BACKEND / "main.py")
    app = module_from_spec(spec)
    spec.loader.exec_module(app)
    app.get_db_connection = Mock()
    with TestClient(app.app) as client:
        yield client, retrieval, app.get_db_connection


def test_omitted_configuration_keeps_legacy_response(endpoint):
    client, retrieval, _ = endpoint
    result = client.post(URL, json={**QUESTION, "include_pase_meta": True})
    assert result.status_code == 200
    assert result.json() == {
        "answer": "Answer", "chunks_used": 1, "gas2_trace": TRACE,
        "sources": [{"title_or_url": "Notes", "source_type": "shard", "score": 0.9}],
    }
    retrieval.synthesize_grounded_answer.assert_called_once()


def test_evidence_only_configuration_and_hash(endpoint):
    client, retrieval, _ = endpoint
    config = {
        "version": 1, "preset": "modular", "stage_mask": 6,
        "selected_algorithms": {
            "routing": ["cskg_expansion", "gas2_shard_router"],
            "retrieval": ["gas2_retrieval"],
        },
    }
    canonical = json.dumps(config, sort_keys=True, separators=(",", ":"))
    expected = hashlib.sha256(canonical.encode()).hexdigest()
    for query in ("First question", "Second question"):
        result = client.post(URL, json={
            **QUESTION, "query": query, "pipeline_config": config, "include_pase_meta": True,
        })
        assert result.status_code == 200
        body = result.json()
        assert body["answer"] == ""
        assert body["sources"][0]["title_or_url"] == "Notes"
        meta = body["pase_meta"]
        assert meta["config_hash"] == expected
        assert meta["preset"] == "modular"
        assert meta["stage_mask"] == 6
        assert meta["selected_algorithms"]["routing"] == ["cskg_expansion", "gas2_shard_router"]
        assert [event["outcome"] for event in meta["trace"]] == [
            "bypassed", "committed", "committed", "bypassed", "bypassed",
        ]
        config["selected_algorithms"]["routing"].reverse()
    retrieval.synthesize_grounded_answer.assert_not_called()


def test_all_masks_control_execution(endpoint):
    client, retrieval, _ = endpoint
    hashes = set()
    for mask in range(32):
        retrieval.reset_mock()
        result = client.post(URL, json={
            **QUESTION, "pipeline_config": {"stage_mask": mask}, "include_pase_meta": True,
        })
        assert result.status_code == 200
        meta = result.json()["pase_meta"]
        hashes.add(meta["config_hash"])
        for index, event in enumerate(meta["trace"]):
            assert (event["outcome"] == "bypassed") == (not bool(mask & (1 << index)))
        assert retrieval.run_gas2_retrieval.called == bool(mask & 4)
        assert retrieval.synthesize_grounded_answer.called == bool(mask & 16)
    assert len(hashes) == 32


@pytest.mark.parametrize("config, detail", [
    ({"stage_mask": -1}, "stage_mask"),
    ({"stage_mask": 32}, "stage_mask"),
    ({"stage_mask": True}, "stage_mask"),
    ({"stage_mask": "31"}, "stage_mask"),
    ({"version": 2}, "version"),
    ({"preset": "missing"}, "preset"),
    ({"selected_algorithms": {"unknown": []}}, "Unknown pipeline stage"),
    ({"selected_algorithms": {"query": ["unknown"]}}, "Unknown algorithm"),
    ({"selected_algorithms": {"query": ["gas2_retrieval"]}}, "belongs to retrieval"),
    ({"stage_mask": 0, "selected_algorithms": {"query": ["step_back"]}}, "planned"),
    ({"selected_algorithms": {"query": ["step_back"]}}, "planned"),
    ({"selected_algorithms": {"synthesis": ["crag"]}}, "planned"),
    ({"selected_algorithms": {"synthesis": ["self_rag"]}}, "planned"),
    ({"selected_algorithms": {"reranking": ["cohere_rerank"]}}, "planned"),
    ({"selected_algorithms": {"retrieval": ["bm25"]}}, "planned"),
    ({"selected_algorithms": {"retrieval": "gas2_retrieval"}}, "selected_algorithms"),
])
def test_invalid_config_rejected_before_execution(endpoint, config, detail):
    client, retrieval, connect = endpoint
    result = client.post(URL, json={**QUESTION, "pipeline_config": {"stage_mask": 31, **config}})
    assert result.status_code == 400
    assert detail in result.json()["detail"]
    connect.assert_not_called()
    retrieval.run_gas2_retrieval.assert_not_called()


def test_registry_only_advertises_executing_algorithms():
    live = {key for key, item in DEFAULT_ALGORITHM_REGISTRY.items() if item.status == "live"}
    assert live == {"gas2_shard_router", "cskg_expansion", "gas2_retrieval", "offline_llm_synthesis"}

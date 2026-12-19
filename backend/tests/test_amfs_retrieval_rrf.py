import asyncio
import re
import sys
from contextlib import closing
from pathlib import Path
from unittest.mock import MagicMock, Mock

import httpx
import pytest

BACKEND = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND))

import llm_engine
import retrieval
from core.adapters import SearchSession, build_default_gas2_orchestrator
from core.contracts import AuthorizationBoundaryError, PipelineState, ResultReason, StageOutcome
from core.orchestrator import RunStatus


def chunk(key, score, shard="s", rack=None):
    return {
        "id": key, "content": f"Text {key}", "dense_score": score,
        "metadata": {}, "documentId": "doc" if shard else None,
        "shardId": shard, "rackId": rack, "shard_title": "Notes" if shard else None,
    }


def connection(*batches):
    conn = MagicMock()
    cursor = conn.cursor.return_value.__enter__.return_value
    cursor.fetchall.side_effect = batches
    return conn, cursor


def test_mixed_mount_queries_and_rrf():
    outlier = chunk("dense", 0.99)
    shared = chunk("both", 0.65)
    lexical = chunk("lexical", 0.1, None, "r")
    conn, cursor = connection([outlier, shared], [shared, lexical])
    results, trace = retrieval.run_gas2_retrieval(
        conn, "policy", ["r"], ["s"], 2, query_vec=[0.5]
    )
    dense_call, lexical_call = cursor.execute.call_args_list
    dense_sql, dense_params = dense_call.args
    lex_sql, lex_params = lexical_call.args
    assert "ORDER BY c.embedding <=> %s::vector ASC" in dense_sql
    assert "@@" not in dense_sql
    assert "to_tsvector('english', c.content) @@ plainto_tsquery('english', %s)" in lex_sql
    assert "ORDER BY ts_rank(" in lex_sql
    for sql in (dense_sql, lex_sql):
        assert '(c."shardId" = ANY(%s) OR c."rackId" = ANY(%s))' in sql
    assert dense_params[1:3] == lex_params[2:4] == (["s"], ["r"])
    assert dense_params[-1] == lex_params[-1] == 20
    assert [row["chunk_id"] for row in results] == ["both", "dense"]
    assert results[0]["score"] == 0.65
    assert results[0]["calibrated_score"] == pytest.approx(1 / 62 + 0.35 / 61)
    assert results[1]["calibrated_score"] == pytest.approx(1 / 61)
    assert trace["fusion_method"] == "rrf"
    assert trace["dense_candidates"] == trace["lexical_candidates"] == 2


@pytest.mark.parametrize("lexical_only", [False, True])
def test_single_branch_and_distinct_rack_chunks(lexical_only):
    rows = [chunk("a", 0.7, None, "r"), chunk("b", 0.5, None, "r")]
    rows[1]["content"] = rows[0]["content"]
    conn, cursor = connection([], rows) if lexical_only else connection(rows, [])
    items, trace = retrieval.run_gas2_retrieval(conn, "a", ["r"], top_k=8, query_vec=[0.5])
    assert [item["chunk_id"] for item in items] == ["a", "b"]
    assert items[1]["calibrated_score"] == pytest.approx((0.35 if lexical_only else 1.0) / 62)
    assert trace["lexical_candidates"] == (2 if lexical_only else 0)
    for call in cursor.execute.call_args_list:
        assert call.args[1][-1] == 32


def test_lexical_branch_cannot_escape_route():
    conn, _ = connection([chunk("ok", 0.8)], [chunk("foreign", 0.9, "other")])
    with pytest.raises(AuthorizationBoundaryError):
        retrieval.run_gas2_retrieval(conn, "test", query_vec=[0.5], planned_shard_ids=["s"])


def test_empty_plan_is_not_global_search(monkeypatch):
    conn, cursor = connection()
    embed = Mock(side_effect=AssertionError("Unexpected embedding"))
    monkeypatch.setattr(retrieval, "compute_query_fingerprint", embed)
    items, trace = retrieval.run_gas2_retrieval(conn, "q", query_vec=[1.0], planned_shard_ids=[])
    assert items == []
    assert trace["lexical_candidates"] == trace["dense_candidates"] == 0
    cursor.execute.assert_not_called()


def test_global_session_reuses_embedding_and_reports_snippet_fallback(monkeypatch):
    route = [{"id": "s", "title": "Notes", "category": "General", "similarity": 0.9}]
    row = chunk("shared", 0.8)
    conn, cursor = connection(route, [row], [row])
    cursor.fetchone.return_value = {"total": 5}
    factory = Mock(return_value=conn)
    embed = Mock(return_value=[0.5])
    monkeypatch.setattr(retrieval, "compute_query_fingerprint", embed)
    monkeypatch.setattr(retrieval, "get_one_hop_neighbors", Mock(return_value=[]))
    monkeypatch.setattr(llm_engine.httpx, "Client", Mock(side_effect=httpx.ConnectError("private URL")))

    with closing(SearchSession(factory)) as session:
        pipeline = build_default_gas2_orchestrator(session)
        run = asyncio.run(pipeline.run(PipelineState(original_query="question")))
    factory.assert_called_once()
    conn.close.assert_called_once()
    embed.assert_called_once_with("question")
    assert cursor.execute.call_count == 4
    assert run.completion_status == RunStatus.DEGRADED_COMPLETED
    event = run.state.trace[-1]
    assert event.reason == ResultReason.FALLBACK
    assert event.outcome == StageOutcome.DEGRADED
    response = run.state.to_api_response(include_pase_meta=True)
    synthesis = response["pase_meta"]["trace"][-1]
    assert synthesis["fallback_used"] is True
    assert synthesis["fallback_reason"] == "ollama_unavailable"
    assert "Text shared" in response["answer"]
    assert "private URL" not in str(response)
    assert response["gas2_trace"]["search_space_reduction_pct"] == 80
    assert response["gas2_trace"]["fusion_method"] == "rrf"
    assert response["gas2_trace"]["dense_candidates"] == 1
    assert response["sources"][0]["score"] == pytest.approx(1.35 / 61)
    assert run.state.evidence_ledger[0].original_score == 0.8
    assert run.state.evidence_ledger[0].chunk_id == "shared"


def test_ollama_timeout_and_string_wrapper(monkeypatch):
    monkeypatch.setattr(llm_engine.httpx, "Client", Mock(side_effect=httpx.ReadTimeout("private")))
    chunks = [chunk("x", 0.5)]
    detail = llm_engine.synthesize_grounded_answer_detailed("test", chunks)
    assert detail["used_fallback"] is True
    assert detail["fallback_reason"] == "ollama_timeout"
    assert detail["model_used"] is None
    assert "Text x" in detail["answer"]
    assert retrieval.synthesize_grounded_answer("test", chunks) == detail["answer"]


@pytest.mark.parametrize("switch", [False, True])
def test_successful_model_selection(monkeypatch, switch):
    client = MagicMock()
    result = Mock(status_code=200)
    result.json.return_value = {"message": {"content": "answer"}}
    client.__enter__.return_value.post.side_effect = [Mock(status_code=404), result] if switch else [result]
    monkeypatch.setattr(llm_engine.httpx, "Client", Mock(return_value=client))
    detail = llm_engine.synthesize_grounded_answer_detailed("test", [chunk("x", 0.5)], "mistral-7b")
    assert detail["answer"] == "answer"
    assert detail["model_used"] == ("llama3.1" if switch else "mistral")
    assert detail["used_fallback"] is switch


@pytest.mark.parametrize("path", ["init_local_db.sql", "migrations/002_amfs_hnsw_indexes.sql"])
def test_hnsw_cosine_indexes(path):
    sql = " ".join((BACKEND / path).read_text().split())
    for table, column in (("knowledge_shards", "centroid"), ("document_chunks", "embedding")):
        assert re.search(
            rf"CREATE INDEX IF NOT EXISTS \w+ ON {table} USING hnsw \({column} vector_cosine_ops\);",
            sql,
        )


def test_lexical_candidate_with_undefined_cosine():
    conn, _ = connection([], [chunk("zero", float("nan"))])
    items, _ = retrieval.run_gas2_retrieval(conn, "test", shard_ids=["s"], query_vec=[0.5])
    assert items[0]["score"] == 0.0
    assert items[0]["calibrated_score"] == pytest.approx(0.35 / 61)


def test_retrieval_failure_closes_retained_connection(monkeypatch):
    conn, cursor = connection([{"id": "s", "title": "Notes", "category": "General", "similarity": 0.9}])
    cursor.fetchone.return_value = {"total": 1}
    cursor.execute.side_effect = [None, None, RuntimeError("query failed")]
    monkeypatch.setattr(retrieval, "compute_query_fingerprint", Mock(return_value=[0.5]))
    monkeypatch.setattr(retrieval, "get_one_hop_neighbors", Mock(return_value=[]))
    with closing(SearchSession(lambda: conn)) as session:
        pipeline = build_default_gas2_orchestrator(session)
        run = asyncio.run(pipeline.run(PipelineState(original_query="question")))
    assert run.completion_status == RunStatus.FAILED
    conn.close.assert_called_once()

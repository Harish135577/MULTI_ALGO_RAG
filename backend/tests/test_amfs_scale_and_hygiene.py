import asyncio
import sys
import threading
import time
import tracemalloc
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, Mock

import numpy as np
import pytest
from fastapi import HTTPException

BACKEND = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND))

from cskg import rebuild_shard_entities, update_cskg_edges_for_shard
from evolution import run_spherical_two_means
from ingestion import chunk_text


def test_sentence_snap_preserves_overlap_and_coverage():
    words = [f"w{i}" for i in range(710)]
    words[166] += '."'
    words[308] += "?"
    chunks = [chunk.split() for chunk in chunk_text(" ".join(words))]
    assert chunks[0] == words[:167]
    assert chunks[1][-1] == words[308]
    assert max(map(len, chunks)) == 180
    reconstructed = chunks[0].copy()
    for previous, current in zip(chunks, chunks[1:]):
        assert previous[-32:] == current[:32]
        reconstructed.extend(current[32:])
    assert reconstructed == words


def test_chunk_fallback_and_progress():
    token = "x" * 100_000
    assert chunk_text(token) == [token]
    assert chunk_text(" \x00 ") == []
    assert chunk_text("a\x00 b") == ["a b"]
    assert chunk_text("a. b. c. d.", 3, 2) == ["a. b. c.", "b. c. d."]
    with pytest.raises(ValueError):
        chunk_text("text", 32, 32)


def test_large_two_means_has_linear_workspace():
    vectors = np.random.default_rng(39).standard_normal((10_000, 384), dtype=np.float32)
    vectors[:5000, 0] += 30
    vectors[5000:, 1] += 30
    started = time.perf_counter()
    labels, _, _ = run_spherical_two_means(vectors)
    elapsed = time.perf_counter() - started
    assert elapsed < 1.0
    assert labels[:5000] == [labels[0]] * 5000
    assert labels[5000:] == [1 - labels[0]] * 5000

    # Isolate seed allocations from the Python refinement loop and timer.
    tracemalloc.start()
    try:
        run_spherical_two_means(vectors, max_iters=0)
        _, peak = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()
    assert peak < 4 * vectors.nbytes


class GraphCursor:
    def __init__(self):
        self.edges = {("x", "y")}
        self.shared = True
        self.centroid = "[1,0]"

    def execute(self, sql, params=None):
        if "FROM knowledge_shards" in sql:
            self.rows = [
                dict(id="a", title="A", centroid_text="[1,0]"),
                dict(id="b", title="B", centroid_text=self.centroid),
            ]
        elif "FROM shard_entities" in sql:
            self.rows = [dict(shard_id=i, entity="SQL") for i in ("a", "b")] if self.shared else []
        elif "INSERT INTO shard_edges" in sql:
            self.edges.add(params[:2])
        elif "DELETE FROM shard_edges" in sql:
            assert '"sourceShardId"' in sql and '"targetShardId"' in sql
            source, targets, target, sources = params
            for a, b in self.edges.copy():
                if (a == source and b not in targets) or (b == target and a not in sources):
                    self.edges.remove((a, b))

    def fetchall(self):
        return self.rows


def test_prune_both_directions_only_when_both_signals_drop():
    cur = GraphCursor()
    update_cskg_edges_for_shard(cur, "a")
    assert cur.edges == {("a", "b"), ("b", "a"), ("x", "y")}
    cur.centroid = "[0,1]"
    assert len(update_cskg_edges_for_shard(cur, "a")) == 1
    cur.shared = False
    assert update_cskg_edges_for_shard(cur, "a") == []
    assert cur.edges == {("x", "y")}


def test_entities_rebuilt_from_current_documents():
    cur = Mock()
    cur.fetchall.return_value = [
        dict(entities=["SQL", "RAG"], legacy_text=None),
        dict(entities=None, legacy_text="SQL and SQL"),
    ]
    rebuild_shard_entities(cur, "a")
    assert "DELETE FROM shard_entities" in cur.execute.call_args.args[0]
    assert set(cur.executemany.call_args.args[1]) == {("a", "SQL", 2), ("a", "RAG", 1)}


@pytest.fixture
def api(monkeypatch):
    monkeypatch.setattr("dotenv.load_dotenv", Mock())
    for module in ("analyzer", "crawler", "retrieval"):
        monkeypatch.setitem(sys.modules, module, Mock())
    spec = spec_from_file_location("ingest_app", BACKEND / "main.py")
    app = module_from_spec(spec)
    spec.loader.exec_module(app)
    conn = MagicMock()
    app.get_db_connection = Mock(return_value=conn)
    app.analyze_and_extract = Mock(return_value=(
        "example", SimpleNamespace(level="L0", page_strategies=[], recommended_path="TEXT")
    ))
    app.compute_semantic_fingerprint = Mock(return_value={"vector": np.ones(384), "entities": []})
    app.generate_embeddings = Mock(return_value=[np.ones(384)])
    return app, conn.cursor.return_value.__enter__.return_value


@pytest.mark.parametrize("locked_at_preflight", [True, False])
def test_manual_locked_before_or_during_analysis(api, locked_at_preflight):
    app, cur = api
    cur.fetchone.side_effect = [dict(id="s", isEncrypted=locked_at_preflight), None]
    cur.fetchall.return_value = [dict(id="s", isEncrypted=True)]
    file = SimpleNamespace(filename="example.txt", read=AsyncMock(return_value=b"example"))
    with pytest.raises(HTTPException) as error:
        asyncio.run(app.upload_document("s", file))
    assert error.value.status_code == 403
    assert app.analyze_and_extract.called == (not locked_at_preflight)
    queries = [call.args[0] for call in cur.execute.call_args_list]
    assert not any("INSERT" in sql for sql in queries)
    assert any("FOR UPDATE" in sql for sql in queries) == (not locked_at_preflight)


def test_two_shard_locks_have_stable_order(api):
    app, cur = api
    app.lock_shards(cur, ["z", "a", "a"])
    sql, params = cur.execute.call_args.args
    assert "ORDER BY id FOR UPDATE" in sql
    assert params == (["a", "z"],)


@pytest.mark.parametrize("automatic", [True, False])
def test_ingestion_runs_off_thread_and_locks_before_insert(api, automatic):
    app, cur = api
    events = []
    caller = threading.get_ident()

    def embed(chunks):
        assert threading.get_ident() != caller
        events.append("embed")
        return [np.ones(384)]

    def execute(sql, params=None):
        if "WHERE id = ANY" in sql and "FOR UPDATE" in sql:
            events.append("lock")
        if "INSERT INTO documents" in sql:
            events.append("insert")

    cur.execute.side_effect = execute
    shard = dict(id="s", title="S", version=1, isEncrypted=False, similarity=0.7, simCount=0, simMean=0, simM2=0)
    cur.fetchone.side_effect = [None, None, None] if automatic else [shard, None, None]
    if automatic:
        stale = dict(shard, version=0, similarity=0.9)
        cur.fetchall.side_effect = [[], [stale], [shard], [shard], [shard]]
    else:
        cur.fetchall.side_effect = [[shard]]
    app.generate_embeddings = embed
    app.execute_values = Mock()
    app.record_addition = Mock()
    app.maybe_split_shard = Mock(return_value=None)
    app.update_cskg_edges_for_shard = Mock(return_value=[])
    file = SimpleNamespace(filename="test.txt", read=AsyncMock(return_value=b"text"))
    if automatic:
        result = asyncio.run(app.auto_upload_documents([file], False))
        assert result["results"][0]["action"] == "NEEDS_REVIEW"
    else:
        assert asyncio.run(app.upload_document("s", file))["status"] == "success"
    locks = ["lock", "lock"] if automatic else ["lock"]
    assert events == ["embed", *locks, "insert"]
    app.record_addition.assert_called_once()
    if automatic:
        assert app.record_addition.call_args.kwargs["review"] is True


@pytest.mark.parametrize("operation", ["copy", "delete", "merge"])
def test_membership_changes_lock_then_refresh_graph(api, operation):
    app, cur = api
    app.record_addition = Mock()
    app.reconcile_shard = Mock()
    app.rebuild_shard_entities = Mock()
    app.update_cskg_edges_for_shard = Mock()
    source = dict(id="z", title="Source", isEncrypted=False, c_text="[1,0]")
    target = dict(id="a", title="Target", isEncrypted=False, c_text="[1,0]")
    doc = dict(id="doc", shardId="z", filename="note", fileType="txt", fileSize=2, docVector="[1,0]")
    cur.fetchone.return_value = doc

    if operation == "copy":
        cur.fetchall.side_effect = [[target, source], []]
        app.copy_document("doc", app.DocumentCopyRequest(target_shard_id="a"))
        mutation = "INSERT INTO documents"
        refreshed = "a"
    elif operation == "delete":
        cur.fetchall.return_value = [source]
        cur.rowcount = 1
        app.delete_document("doc")
        mutation = "DELETE FROM documents"
        refreshed = "z"
    else:
        cur.fetchall.side_effect = [[], [source, target], [target, source]]
        assert app.rebalance_shards()["merged_count"] == 1
        mutation = "UPDATE documents"
        refreshed = "z"

    queries = [call.args[0] for call in cur.execute.call_args_list]
    lock = next(i for i, sql in enumerate(queries) if "WHERE id = ANY" in sql)
    write = next(i for i, sql in enumerate(queries) if mutation in sql)
    assert "ORDER BY id FOR UPDATE" in queries[lock]
    assert lock < write
    ids = ["z"] if operation == "delete" else ["a", "z"]
    assert cur.execute.call_args_list[lock].args[1] == (ids,)
    app.rebuild_shard_entities.assert_called_once_with(cur, refreshed)
    app.update_cskg_edges_for_shard.assert_called_once_with(cur, refreshed)

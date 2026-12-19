from unittest.mock import MagicMock

import numpy as np
import pytest

from backend.eval.harness import BM25, route
import retrieval
from core.adapters import _route
from core.contracts import Evidence
from core.merge import fuse_evidence_lists
from router import compute_adaptive_shard_k


def test_adaptive_shard_limits() -> None:
    assert compute_adaptive_shard_k(-1) == 0
    assert [compute_adaptive_shard_k(m) for m in range(9)] == [0, 1] + [2] * 7
    assert [compute_adaptive_shard_k(m) for m in (12, 33, 44, 70, 76, 4096)] == [3, 5, 5, 6, 6, 8]
    assert all(compute_adaptive_shard_k(m, max_k=4) <= min(m, 4) for m in range(1025))
    assert compute_adaptive_shard_k(70, max_k=4) == 4


def test_weighted_rrf() -> None:
    dense, noise = [
        Evidence(evidence_id=key, content=key, title_or_url=key, source_url=None, dia_level="L0", score=0.5)
        for key in ("dense", "noise")
    ]
    groups = [[dense, noise], [noise, dense]]
    default = fuse_evidence_lists(groups)
    assert default == fuse_evidence_lists(groups, weights=None)
    assert default == fuse_evidence_lists(groups, weights=(1.0, 1.0))
    fused = fuse_evidence_lists(groups, weights=(1.0, 0.35))
    assert fused[0].evidence_id == "dense"
    assert fused[0].calibrated_score == pytest.approx(1 / 61 + 0.35 / 62)
    assert fused[1].calibrated_score == pytest.approx(1 / 62 + 0.35 / 61)
    for weights in ((1.0,), (1.0, -0.1)):
        with pytest.raises(ValueError):
            fuse_evidence_lists(groups, weights=weights)


def test_bm25_uses_indexed_chunk_frequencies() -> None:
    texts = ["the the and and", "quasar"] + ["the and"] * 7
    index = BM25(texts, [range(len(texts))])
    terms = ("the", "and", "quasar")
    assert index.score(1, terms) > index.score(0, terms) > 0
    assert index.score(1, ("missing",)) == 0
    subset = BM25(texts, [range(1, 3)])
    assert subset.score(1, terms) < index.score(1, terms)


@pytest.mark.parametrize(("limit", "expected"), [(None, 6), (2, 2), (9, 9)])
def test_adapter_and_eval_routing(monkeypatch: pytest.MonkeyPatch, limit: int | None, expected: int) -> None:
    conn = MagicMock()
    cursor = conn.cursor.return_value.__enter__.return_value
    cursor.fetchone.return_value = {"total": 70}
    scores = [0.8] * 6 + [0.1] * 64
    cursor.fetchall.return_value = [
        {"id": str(i), "title": "Notes", "category": None, "similarity": scores[i]}
        for i in range(expected)
    ]
    monkeypatch.setattr(retrieval, "compute_query_fingerprint", lambda query: [1.0])
    options = {} if limit is None else {"top_k": limit}
    trace, vector = _route(lambda: conn, "query", False, **options)
    assert cursor.execute.call_args.args[1][-1] == expected
    selected = route(np.asarray(vector), np.asarray(scores)[:, None], None, **options)
    assert selected == list(range(expected))
    assert [item.shard_id for item in trace.stage1_routed_shards] == list(map(str, selected))

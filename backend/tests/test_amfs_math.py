import sys
from pathlib import Path
from unittest.mock import Mock

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from evolution import maybe_split_shard, member_state, reconcile_shard, record_addition, vec_to_pg
from router import (
    add_to_resultant,
    canonical_document_vector,
    compute_adaptive_threshold,
    compute_resultant_cohesion,
    compute_welford_from_similarities,
    normalize_resultant,
    parse_pg_vector,
    remove_from_resultant,
    select_best_candidate_shard,
    update_welford,
)


def unit_vectors(seed, count):
    samples = np.random.default_rng(seed).normal(size=(count, 384))
    return samples / np.linalg.norm(samples, axis=1, keepdims=True)


def assert_state(total, members):
    expected = np.sum(members, axis=0)
    centroid = expected / np.linalg.norm(expected)
    assert np.linalg.norm(total - expected) < 1e-5
    assert np.linalg.norm(normalize_resultant(total) - centroid) < 1e-5
    cohesion = compute_resultant_cohesion(total, len(members))
    assert abs(cohesion - np.mean(members @ centroid)) < 1e-6


@pytest.mark.parametrize("seed", [7, 42, 197])
def test_incremental_membership(seed):
    vectors = unit_vectors(seed, 40)
    total = np.zeros(384)
    for i, vector in enumerate(vectors[:20]):
        total = add_to_resultant(total, vector)
        assert_state(total, vectors[:i + 1])

    total = remove_from_resultant(total, vectors[0])
    assert_state(total, vectors[1:20])
    total = add_to_resultant(total, vectors[1])
    copied = np.vstack((vectors[1:20], vectors[1]))
    assert_state(total, copied)
    merged = add_to_resultant(total, vectors[20:].sum(axis=0))
    members = np.vstack((copied, vectors[20:]))
    assert_state(merged, members)
    rebuilt, centroid, stats = member_state(members)
    assert_state(rebuilt, members)
    assert_stats(stats, members @ centroid)


def assert_stats(stats, scores):
    count, mean, m2 = stats
    assert count == len(scores)
    assert abs(mean - np.mean(scores)) < 1e-6
    assert abs(m2 / (count - 1) - np.var(scores, ddof=1)) < 1e-6


def test_online_and_reconciled_welford():
    scores = np.random.default_rng(21).uniform(-1, 1, 200)
    stats = (0, 0.0, 0.0)
    for score in scores:
        stats = update_welford(*stats, score)
    assert_stats(stats, scores)
    assert_stats(compute_welford_from_similarities(scores), scores)
    assert compute_welford_from_similarities([]) == (0, 0.0, 0.0)


def test_canonical_vector_and_cancellation():
    vector = canonical_document_vector(np.ones(384))
    assert np.linalg.norm(vector) == pytest.approx(1)
    assert not normalize_resultant(vector - vector).any()
    assert compute_resultant_cohesion(np.zeros(384), 0) == 0
    for invalid in (np.ones(383), np.zeros(384), np.full(384, np.nan)):
        with pytest.raises(ValueError):
            canonical_document_vector(invalid)


def test_warmup_excludes_initial_self_match():
    cur = Mock()
    vector = unit_vectors(27, 1)[0]
    cur.fetchone.return_value = {
        "total": vec_to_pg(np.zeros(384)), "docCount": 0, "bytes": 10,
        "simCount": 0, "simMean": 0.0, "simM2": 0.0,
    }
    record_addition(cur, "new", vector, None)
    params = cur.execute.call_args.args[1]
    assert params[4:7] == (0, 0.0, 0.0)
    assert_state(parse_pg_vector(params[2]), vector[None, :])
    for count in range(5):
        assert compute_adaptive_threshold(count, 0.99, 0.0) == 0.42


def test_each_candidate_has_its_own_threshold():
    a = dict(id="A", similarity=0.69, simCount=5, simMean=0.75, simM2=0.0)
    b = dict(id="B", similarity=0.67, simCount=5, simMean=0.55, simM2=0.0)
    c = dict(id="C", similarity=0.56, simCount=2, simMean=0.99, simM2=0.0)
    assert select_best_candidate_shard([a, b, c]) == b
    assert select_best_candidate_shard([c, a, b]) == b
    assert select_best_candidate_shard([a]) is None
    assert select_best_candidate_shard([]) is None
    assert select_best_candidate_shard([dict(a, similarity=0.75)]) is not None


def test_cohesive_shard_does_not_load_members():
    cur = Mock()
    cur.fetchone.return_value = {
        "docCount": 100, "isEncrypted": False, "total": vec_to_pg(np.eye(384)[0] * 90),
    }
    assert maybe_split_shard(cur, "stable", None) is None
    cur.execute.assert_called_once()
    cur.fetchall.assert_not_called()


def test_split_reconciles_both_groups_without_threshold_saturation():
    vectors = unit_vectors(113, 14)
    vectors[:7, 0] += np.linspace(0.6, 1.4, 7)
    vectors[7:, 0] -= np.linspace(0.6, 1.4, 7)
    vectors /= np.linalg.norm(vectors, axis=1, keepdims=True)
    docs = []
    for i, vector in enumerate(vectors):
        docs.append(dict(id=i, filename=f"topic{i}", fileSize=10, vector_text=vec_to_pg(vector)))
    cur = Mock()
    cur.fetchone.return_value = {
        "title": "parent", "docCount": 14, "isEncrypted": False,
        "total": vec_to_pg(vectors.sum(axis=0)),
    }
    cur.fetchall.side_effect = [docs, [], [], []]
    split = maybe_split_shard(cur, "parent", None)
    assert split["moved_docs"] == 7
    writes = {}
    for call in cur.execute.call_args_list:
        query, params = call.args
        if query.startswith("UPDATE documents"):
            moved = params[1]
        if query.startswith("UPDATE knowledge_shards"):
            writes[params[-1]] = params
    assert set(writes) == {"parent", split["new_shard_id"]}
    for shard_id, params in writes.items():
        indices = moved if shard_id != "parent" else sorted(set(range(14)) - set(moved))
        members = vectors[indices]
        assert_state(parse_pg_vector(params[2]), members)
        centroid = parse_pg_vector(params[3])
        assert np.linalg.norm(centroid - normalize_resultant(members.sum(axis=0))) < 1e-5
        stats = params[4:7]
        assert_stats(stats, members @ centroid)
        assert compute_adaptive_threshold(*stats) < 0.78


def test_legacy_rebuild_only_averages_missing_vectors():
    first, second = unit_vectors(18, 2)
    cur = Mock()
    cur.fetchall.return_value = [
        dict(id=1, vector_text=vec_to_pg(first), fileSize=4),
        dict(id=2, vector_text=None, fileSize=7),
    ]
    cur.fetchone.return_value = {"average": vec_to_pg(second * 0.3)}
    reconcile_shard(cur, "legacy", None)
    cur.fetchone.assert_called_once()
    params = cur.execute.call_args.args[1]
    assert params[0] == 2
    assert_state(parse_pg_vector(params[2]), np.vstack((first, second)))
    assert cur.execute.call_args_list[1].args[1] == (2,)


def test_partial_legacy_sum_is_never_marked_exact():
    first = unit_vectors(19, 1)[0]
    cur = Mock()
    cur.fetchall.return_value = [
        dict(id=1, vector_text=vec_to_pg(first), fileSize=4),
        dict(id=2, vector_text=None, fileSize=7),
    ]
    cur.fetchone.return_value = {"average": None}
    reconcile_shard(cur, "legacy", None)
    params = cur.execute.call_args.args[1]
    assert params[0] == 2
    assert params[2] is None
    assert np.linalg.norm(parse_pg_vector(params[3]) - first) < 1e-5

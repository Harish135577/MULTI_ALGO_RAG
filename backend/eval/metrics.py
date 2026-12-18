"""Binary relevance metrics on ranked documents, not individual passages."""

from collections import Counter
from math import comb, log2

import numpy as np


def recall_at_k(retrieved_doc_ids, relevant_doc_ids, k):
    relevant = set(relevant_doc_ids)
    if not relevant or k <= 0:
        return 0.0
    return len(relevant.intersection(retrieved_doc_ids[:k])) / len(relevant)


def mrr(retrieved_doc_ids, relevant_doc_ids):
    relevant = set(relevant_doc_ids)
    for rank, doc_id in enumerate(retrieved_doc_ids, 1):
        if doc_id in relevant:
            return 1 / rank
    return 0.0


def ndcg_at_k(retrieved_doc_ids, relevant_doc_ids, k):
    remaining = set(relevant_doc_ids)
    ideal = sum(1 / log2(i + 2) for i in range(min(k, len(remaining))))
    if not ideal:
        return 0.0
    gain = 0.0
    for rank, doc_id in enumerate(retrieved_doc_ids[:k], 1):
        if doc_id in remaining:
            gain += 1 / log2(rank + 1)
            remaining.remove(doc_id)
    return gain / ideal


def adjusted_rand_index(true_labels, predicted_labels):
    if len(true_labels) != len(predicted_labels):
        raise ValueError("Label lengths differ")

    def pairs(labels):
        return sum(comb(count, 2) for count in Counter(labels).values())

    total = comb(len(true_labels), 2)
    actual = pairs(zip(true_labels, predicted_labels))
    left = pairs(true_labels)
    right = pairs(predicted_labels)
    denominator = (left + right) * total - 2 * left * right
    if not denominator:
        return 1.0
    return 2 * (actual * total - left * right) / denominator


def latency_percentiles(samples_ms):
    if not len(samples_ms):
        return dict(mean=0.0, p50=0.0, p95=0.0)
    p50, p95 = np.percentile(samples_ms, [50, 95])
    return dict(mean=float(np.mean(samples_ms)), p50=float(p50), p95=float(p95))


def reduction_percentages(chunk_counts, routed_shards):
    routed = set(routed_shards)
    skipped = set(chunk_counts) - routed
    total = sum(chunk_counts.values())
    return {
        "shard_reduction_pct": 100 * len(skipped) / len(chunk_counts) if chunk_counts else 0.0,
        "chunk_reduction_pct": 100 * sum(chunk_counts[s] for s in skipped) / total if total else 0.0,
    }

"""Binary relevance metrics on ranked documents, not individual passages."""

from collections import Counter
from collections.abc import Sequence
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


def precision_at_k(retrieved_doc_ids, relevant_doc_ids, k):
    if k <= 0:
        return 0.0
    return len(set(relevant_doc_ids).intersection(retrieved_doc_ids[:k])) / k


def top_k_metrics(rankings, cutoffs):
    """Macro averages over answerable queries, with reciprocal rank truncated at K."""
    sweep = {}
    for k in cutoffs:
        if type(k) is not int or k <= 0:
            raise ValueError("K must be a positive integer")
        totals = dict(recall=0.0, precision=0.0, mrr=0.0, ndcg=0.0)
        for ranked, relevant in rankings:
            totals["recall"] += recall_at_k(ranked, relevant, k)
            totals["precision"] += precision_at_k(ranked, relevant, k)
            totals["mrr"] += mrr(ranked[:k], relevant)
            totals["ndcg"] += ndcg_at_k(ranked, relevant, k)
        sweep[str(k)] = {
            key: value / len(rankings) if rankings else None for key, value in totals.items()
        }
    return sweep


def abstention_metrics(
    answerable_scores: Sequence[float], unanswerable_scores: Sequence[float], threshold: float,
) -> dict[str, float | None]:
    """Treat a low score as a positive prediction of unanswerability."""
    tp = sum(score < threshold for score in unanswerable_scores)
    fp = sum(score < threshold for score in answerable_scores)
    return {
        "true_abstentions": tp,
        "false_abstentions": fp,
        "abstention_precision": tp / (tp + fp) if tp + fp else None,
        "abstention_recall": tp / len(unanswerable_scores) if unanswerable_scores else None,
        "abstention_f1": 2 * tp / (len(unanswerable_scores) + tp + fp) if unanswerable_scores else None,
        "false_abstention_rate": fp / len(answerable_scores) if answerable_scores else None,
    }


def abstention_sweep(
    answerable_scores: Sequence[float], unanswerable_scores: Sequence[float],
    thresholds: Sequence[float] = (0.15, 0.20, 0.25, 0.30, 0.35, 0.40, 0.45, 0.50),
) -> list[dict[str, float | None]]:
    """Report operating points without selecting a threshold on evaluation data."""
    rows = []
    for threshold in thresholds:
        rates = abstention_metrics(answerable_scores, unanswerable_scores, threshold)
        rows.append(dict(rates, threshold=threshold, answerable_fpr=rates["false_abstention_rate"]))
    return rows

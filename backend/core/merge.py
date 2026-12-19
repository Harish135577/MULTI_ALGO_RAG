"""Rank fusion and evidence selection for the retrieval pipeline."""

import math
import re
from collections.abc import Sequence

import numpy as np

from core.contracts import Evidence


RRF_DENSE_WEIGHT = 1.0
RRF_LEXICAL_WEIGHT = 0.35


def _identity(item: Evidence) -> tuple[str, str] | str:
    if item.document_id is not None and item.chunk_id is not None:
        return item.document_id, item.chunk_id
    if item.chunk_id is not None:
        # Rack chunks have no parent document but share the global chunk primary key.
        return ("", item.chunk_id)
    # Legacy evidence IDs are request-local UUIDs, even for identical passages.
    return item.provenance_hash


def fuse_evidence_lists(
    evidence_groups: Sequence[Sequence[Evidence]],
    *,
    rrf_k: int = 60,
    top_k: int | None = None,
    weights: Sequence[float] | None = None,
) -> tuple[Evidence, ...]:
    """Fuse ranked lists with one vote per source list and first-seen tie breaking."""
    if rrf_k < 0:
        raise ValueError("rrf_k must be nonnegative")
    if top_k is not None and top_k < 0:
        raise ValueError("top_k must be nonnegative")

    if weights is None:
        weights = (1.0,) * len(evidence_groups)
    if len(weights) != len(evidence_groups):
        raise ValueError("Expected one weight per evidence group")
    if any(not math.isfinite(w) or w < 0 for w in weights):
        raise ValueError("Weights must be finite and nonnegative")

    representatives = {}
    scores = {}
    for group, weight in zip(evidence_groups, weights, strict=True):
        seen = set()
        for rank, item in enumerate(group, start=1):
            key = _identity(item)
            if key in seen:
                continue
            seen.add(key)
            representatives.setdefault(key, item)
            scores[key] = scores.get(key, 0.0) + weight / (rrf_k + rank)

    ranked = sorted(scores, key=scores.__getitem__, reverse=True)
    results = []
    for key in ranked[:top_k]:
        item = representatives[key]
        fields = item.model_dump()
        fields["calibrated_score"] = scores[key]
        fields["transformation_history"] = (*item.transformation_history, "rrf")
        results.append(Evidence.model_validate(fields))
    return tuple(results)


def guard_evidence_selection(
    candidates: Sequence[Evidence], proposed_ids: Sequence[str], *, min_keep: int = 1
) -> tuple[str, ...]:
    """Preserve optimizer order and fall back to retrieval order on total loss."""
    if min_keep < 1:
        raise ValueError("min_keep must be positive")
    available = dict.fromkeys(item.evidence_id for item in candidates)
    selected = []
    for key in dict.fromkeys(proposed_ids):
        if key in available:
            selected.append(key)
    if selected:
        return tuple(selected)
    return tuple(available)[:min_keep]


def deduplicate(items: Sequence[Evidence]) -> list[Evidence]:
    seen: set[str] = set()
    kept = []
    for item in items:
        key = " ".join(re.findall(r"\w+", item.content.casefold()))
        if key not in seen:
            seen.add(key)
            kept.append(item)
    return kept


def mmr(items: Sequence[Evidence], *, weight: float = 0.7) -> list[Evidence]:
    """Greedy MMR with Jaccard redundancy and stable retrieval-order ties."""
    if len(items) < 2:
        return list(items)
    tokens = [set(re.findall(r"\w+", item.content.casefold())) for item in items]
    scores = np.array([
        item.calibrated_score if item.calibrated_score is not None else item.score
        for item in items
    ], dtype=float)
    scores /= max(float(np.max(np.abs(scores))), 1e-12)
    redundancy = np.zeros(len(items))
    remaining = np.ones(len(items), dtype=bool)
    ordered = []
    for _ in items:
        utility = weight * scores - (1 - weight) * redundancy
        index = int(np.argmax(np.where(remaining, utility, -np.inf)))
        remaining[index] = False
        ordered.append(items[index])
        for other in np.flatnonzero(remaining):
            common = len(tokens[index] & tokens[other])
            union = len(tokens[index]) + len(tokens[other]) - common
            redundancy[other] = max(redundancy[other], common / union if union else 1.0)
    return ordered

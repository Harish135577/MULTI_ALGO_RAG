import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from core.contracts import Evidence, PipelineState, ScoreType, StageId, commit_transition
from core.merge import fuse_evidence_lists, guard_evidence_selection


def passage(key, score=0.5, kind=ScoreType.COSINE_SIMILARITY):
    return Evidence(
        evidence_id=key, content=key, title_or_url="Notes", source_url=None,
        dia_level="L0", score=score, score_type=kind,
    )


def test_rrf_preserves_first_source_and_counts_each_list_once():
    a = passage("a", 0.9)
    b = passage("b", 0.2)
    other = passage("b", 82.0, ScoreType.BM25)
    c = passage("c", 70.0, ScoreType.BM25)
    fused = fuse_evidence_lists([[a, b, a], [other, c]])
    assert all(type(item) is Evidence for item in fused)
    assert b.calibrated_score is None
    assert b.transformation_history == ()
    assert [item.evidence_id for item in fused] == ["b", "a", "c"]
    assert fused[0].calibrated_score == pytest.approx(1 / 62 + 1 / 61)
    assert fused[1].calibrated_score == pytest.approx(1 / 61)
    assert fused[0].score == fused[0].original_score == b.score
    assert fused[0].score_type == ScoreType.COSINE_SIMILARITY
    assert fused[0].provenance_hash == b.provenance_hash
    assert fused[2].score_type == ScoreType.BM25
    assert fused[2].original_score == 70.0
    assert fused[0].transformation_history == ("rrf",)
    assert fuse_evidence_lists([fused])[0].transformation_history == ("rrf", "rrf")


def test_document_and_chunk_identity():
    fields = passage("a").model_dump(exclude={"document_id", "chunk_id"})
    first = Evidence(**fields, document_id="one", chunk_id="1")
    fields["evidence_id"] = "b"
    second = Evidence(**fields, document_id="two", chunk_id="1")
    fields["evidence_id"] = "c"
    duplicate = Evidence(**fields, document_id="one", chunk_id="1")
    fused = fuse_evidence_lists([[first, second], [duplicate]], rrf_k=0)
    assert [item.evidence_id for item in fused] == ["a", "b"]
    assert fused[0].calibrated_score == 2.0
    assert len(fuse_evidence_lists([fused])) == 2


def test_empty_groups_ties_and_limits():
    assert fuse_evidence_lists([]) == fuse_evidence_lists([[], []]) == ()
    groups = [[passage("z")], [], [passage("a")]]
    assert fuse_evidence_lists(groups, top_k=1)[0].evidence_id == "z"
    assert fuse_evidence_lists(groups, top_k=0) == ()
    with pytest.raises(ValueError):
        fuse_evidence_lists(groups, rrf_k=-1)
    with pytest.raises(ValueError):
        fuse_evidence_lists(groups, top_k=-1)


def test_guard_filters_and_recovers_in_rank_order():
    items = [passage("a"), passage("b"), passage("c")]
    assert guard_evidence_selection(items, ["c", "unknown", "c", "b"]) == ("c", "b")
    assert guard_evidence_selection(items, []) == ("a",)
    assert guard_evidence_selection(items, ["unknown"], min_keep=2) == ("a", "b")
    assert guard_evidence_selection([], ["unknown"]) == ()


def test_fusion_metadata_survives_commit_and_revalidation():
    fused = fuse_evidence_lists([[passage("a")], [passage("a", 12.0, ScoreType.BM25)]])
    state = commit_transition(
        PipelineState(original_query="question"),
        StageId.RETRIEVAL,
        expected_version=0,
        updates={"evidence_ledger": fused, "selected_context_ids": ("a",)},
    )
    restored = PipelineState.model_validate(state.model_dump())
    assert restored.evidence_ledger == state.evidence_ledger == fused
    item = restored.evidence_ledger[0]
    assert item.calibrated_score == pytest.approx(2 / 61)
    assert item.transformation_history == ("rrf",)
    assert restored.to_api_response()["sources"][0]["score"] == item.calibrated_score


def test_zero_calibration_and_legacy_fallback():
    legacy = passage("raw", 0.8)
    zero = Evidence.model_validate({**passage("zero").model_dump(), "calibrated_score": 0.0})
    state = PipelineState(
        original_query="question",
        evidence_ledger=(legacy, zero),
        selected_context_ids=("raw", "zero"),
    )
    assert [source["score"] for source in state.to_api_response()["sources"]] == [0.8, 0.0]

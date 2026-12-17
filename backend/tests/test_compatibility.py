import sys
from pathlib import Path

import pytest
from pydantic import ValidationError

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from core.compatibility import (
    DEFAULT_ALGORITHM_REGISTRY,
    AlgorithmDescriptor,
    evaluate_compatibility,
)
from core.contracts import (
    CompatibilityLevel,
    CompatibilityReport,
    PipelineState,
    ScoreType,
    StageId,
    StageToggleConfig,
    commit_transition,
)


def test_default_gas2():
    report = evaluate_compatibility(StageToggleConfig())
    assert isinstance(report, CompatibilityReport)
    assert report.status == "COMPATIBLE"
    assert report.level == CompatibilityLevel.COMPATIBLE
    assert report.issues == report.required_adapters == ()
    assert DEFAULT_ALGORITHM_REGISTRY["bm25"].produced_score_type is ScoreType.BM25


def test_disabled_stages_ignore_invalid_selections():
    config = StageToggleConfig(
        query=False,
        routing=False,
        retrieval=False,
        reranking=False,
        synthesis=False,
        selected_algorithms={
            StageId.QUERY: ("unknown",),
            StageId.ROUTING: ("bm25",),
            StageId.RETRIEVAL: ("dense_vector", "bm25"),
            StageId.RERANKING: ("mmr", "deduplication"),
            StageId.SYNTHESIS: ("self_critique",),
        },
    )
    assert evaluate_compatibility(config, {}) == evaluate_compatibility(StageToggleConfig())


def test_all_adapters_in_stage_order():
    config = StageToggleConfig(
        selected_algorithms={
            StageId.QUERY: ("hyde", "multi_query"),
            StageId.ROUTING: ("intent_classifier", "gas2_shard_router"),
            StageId.RETRIEVAL: ("dense_vector", "bm25", "gas2_retrieval"),
            StageId.RERANKING: ("mmr", "deduplication", "cross_encoder"),
            StageId.SYNTHESIS: ("self_critique", "citation_grounding"),
        },
    )
    report = evaluate_compatibility(config)
    assert report.status == "CONDITIONAL"
    assert report.level == CompatibilityLevel.CONDITIONAL
    assert report.required_adapters == (
        "original_query_routing_guard",
        "rank_or_calibrated_fusion",
        "coverage_preserving_evidence_guard",
        "evidence_ledger_claim_verifier",
    )
    assert tuple(issue.required_adapter for issue in report.issues) == report.required_adapters
    state = PipelineState(original_query="example", compatibility=report)
    assert state.compatibility.level == CompatibilityLevel.CONDITIONAL


def test_no_guard_for_compatible_selections():
    config = StageToggleConfig(
        selected_algorithms={
            StageId.QUERY: ("hyde",),
            StageId.ROUTING: ("metadata_router",),
            StageId.RETRIEVAL: ("gas2_retrieval", "dense_vector"),
            StageId.RERANKING: ("mmr", "mmr"),
            StageId.SYNTHESIS: ("citation_grounding",),
        },
    )
    assert evaluate_compatibility(config).status == "COMPATIBLE"


def test_unregistered_id():
    config = StageToggleConfig(selected_algorithms={StageId.QUERY: ("missing",)})
    report = evaluate_compatibility(config)
    assert report.status == "BLOCKED"
    assert report.level == CompatibilityLevel.BLOCKED
    assert "missing" in report.issues[0].message
    assert evaluate_compatibility(StageToggleConfig(), {}).status == "BLOCKED"


def test_wrong_stage():
    config = StageToggleConfig(selected_algorithms={StageId.QUERY: ("bm25",)})
    report = evaluate_compatibility(config)
    assert report.status == "BLOCKED"
    assert report.issues[0].stage_id == StageId.QUERY
    assert "retrieval" in report.issues[0].message


def test_explicit_conflict_overrides_conditional():
    registry = dict(DEFAULT_ALGORITHM_REGISTRY)
    registry["custom"] = AlgorithmDescriptor(
        algorithm_id="custom", stage=StageId.QUERY, display_name="Custom",
        blocked_with=("self_critique",),
    )
    config = StageToggleConfig(selected_algorithms={
        StageId.QUERY: ("custom",),
        StageId.SYNTHESIS: ("self_critique",),
    })
    report = evaluate_compatibility(config, registry)
    assert report.status == "BLOCKED"
    assert "self_critique" in report.issues[0].message
    assert report.required_adapters == ("evidence_ledger_claim_verifier",)
    disabled = StageToggleConfig(synthesis=False, selected_algorithms=config.selected_algorithms)
    assert evaluate_compatibility(disabled, registry).status == "COMPATIBLE"


def test_custom_descriptors_trigger_guard():
    registry = {
        "rewrite": AlgorithmDescriptor(
            algorithm_id="rewrite", stage=StageId.QUERY, display_name="Rewrite",
            mutates_working_query=True,
        ),
        "route": AlgorithmDescriptor(
            algorithm_id="route", stage=StageId.ROUTING, display_name="Route",
            requires_original_query_intent=True,
        ),
    }
    config = StageToggleConfig(
        retrieval=False,
        synthesis=False,
        selected_algorithms={
            StageId.QUERY: ("rewrite",),
            StageId.ROUTING: ("route",),
        },
    )
    report = evaluate_compatibility(config, registry)
    assert report.status == "CONDITIONAL"
    assert report.required_adapters == ("original_query_routing_guard",)
    assert "rewrite" not in DEFAULT_ALGORITHM_REGISTRY


def test_descriptor_is_frozen_and_forbids_extras():
    descriptor = DEFAULT_ALGORITHM_REGISTRY["hyde"]
    with pytest.raises(ValidationError):
        descriptor.blocked_with = ("bm25",)
    with pytest.raises(ValidationError):
        AlgorithmDescriptor(**descriptor.model_dump(), unknown=True)


def test_commit_compatibility_report():
    config = StageToggleConfig(
        selected_algorithms={StageId.RETRIEVAL: ("dense_vector", "bm25")}
    )
    state = PipelineState(original_query="example", toggles=config)
    report = evaluate_compatibility(state.toggles)
    assert type(report) is CompatibilityReport
    result = commit_transition(
        state,
        StageId.RETRIEVAL,
        expected_version=0,
        updates={"compatibility": report},
    )
    assert result.state_version == 1
    assert result.compatibility == report
    assert result.compatibility.required_adapters == ("rank_or_calibrated_fusion",)
    assert result.toggles == config
    assert PipelineState.model_validate_json(result.model_dump_json()) == result
    assert state.compatibility == CompatibilityReport()

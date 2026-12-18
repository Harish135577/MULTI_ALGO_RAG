"""Evaluate stage selections without loading the retrieval or inference engines."""

from collections.abc import Mapping
from types import MappingProxyType
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from core.contracts import (
    CompatibilityIssue,
    CompatibilityLevel,
    CompatibilityReport,
    PipelineConfig,
    ScoreType,
    StageId,
    StageToggleConfig,
)


class AlgorithmDescriptor(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid", strict=True)

    algorithm_id: str = Field(min_length=1)
    stage: StageId
    display_name: str = Field(min_length=1)
    executable: bool = False
    required_adapters: tuple[str, ...] = ()
    status: Literal["live", "planned"] = "planned"
    mutates_working_query: bool = False
    requires_original_query_intent: bool = False
    produced_score_type: ScoreType | None = None
    can_drop_evidence: bool = False
    rewrites_grounded_claims: bool = False
    blocked_with: tuple[str, ...] = ()


_DEFAULT_SELECTIONS = {
    StageId.ROUTING: ("gas2_shard_router", "cskg_expansion"),
    StageId.RETRIEVAL: ("gas2_retrieval",),
    StageId.SYNTHESIS: ("offline_llm_synthesis",),
}


def _descriptor(
    algorithm_id: str, stage: StageId, name: str, *, executable: bool = False, **flags
) -> AlgorithmDescriptor:
    default = algorithm_id in _DEFAULT_SELECTIONS.get(stage, ())
    return AlgorithmDescriptor(
        algorithm_id=algorithm_id, stage=stage, display_name=name,
        # Preserve the original registry status for clients identifying GAS² defaults.
        status="live" if default else "planned",
        executable=default or executable,
        **flags,
    )


_ALGORITHMS = (
    _descriptor("gas2_shard_router", StageId.ROUTING, "GAS² shard router",
                requires_original_query_intent=True),
    _descriptor("cskg_expansion", StageId.ROUTING, "CSKG one-hop expansion"),
    # GAS² sorts by hybrid rank but exposes the dense cosine score in each chunk.
    _descriptor("gas2_retrieval", StageId.RETRIEVAL, "GAS² retrieval",
                produced_score_type=ScoreType.COSINE_SIMILARITY),
    _descriptor("offline_llm_synthesis", StageId.SYNTHESIS, "Offline LLM synthesis"),
    _descriptor("hyde", StageId.QUERY, "HyDE", executable=True, mutates_working_query=True),
    _descriptor("multi_query", StageId.QUERY, "Multi-query", executable=True, mutates_working_query=True),
    _descriptor("step_back", StageId.QUERY, "Step-back prompting", mutates_working_query=True),
    _descriptor("intent_classifier", StageId.ROUTING, "Intent classifier",
                requires_original_query_intent=True),
    _descriptor("metadata_router", StageId.ROUTING, "Metadata router", executable=True,
                blocked_with=("gas2_shard_router", "cskg_expansion")),
    _descriptor("dense_vector", StageId.RETRIEVAL, "Dense vector", executable=True,
                produced_score_type=ScoreType.COSINE_SIMILARITY),
    _descriptor("lexical_fts", StageId.RETRIEVAL, "Lexical full-text search", executable=True,
                produced_score_type=ScoreType.LEXICAL_FTS),
    _descriptor("bm25", StageId.RETRIEVAL, "BM25", produced_score_type=ScoreType.BM25),
    _descriptor("cohere_rerank", StageId.RERANKING, "Cohere rerank", produced_score_type=ScoreType.RERANK),
    _descriptor("cross_encoder", StageId.RERANKING, "Cross-encoder",
                produced_score_type=ScoreType.RERANK),
    _descriptor("mmr", StageId.RERANKING, "Maximal marginal relevance", executable=True, can_drop_evidence=True),
    _descriptor("deduplication", StageId.RERANKING, "Deduplication", executable=True,
                can_drop_evidence=True, required_adapters=("coverage_preserving_evidence_guard",)),
    _descriptor("crag", StageId.SYNTHESIS, "Corrective RAG"),
    _descriptor("self_rag", StageId.SYNTHESIS, "Self-RAG"),
    _descriptor("self_critique", StageId.SYNTHESIS, "Self-critique", executable=True, rewrites_grounded_claims=True),
    _descriptor("citation_grounding", StageId.SYNTHESIS, "Citation grounding", executable=True),
)

DEFAULT_ALGORITHM_REGISTRY = MappingProxyType({item.algorithm_id: item for item in _ALGORITHMS})


class PipelineSelectionError(ValueError):
    """A submitted algorithm selection cannot run on the current backend."""


def configured_toggles(config: PipelineConfig) -> StageToggleConfig:
    """Validate every submitted selection, including those on bypassed stages."""
    flags = StageToggleConfig.from_bitmask(config.stage_mask)
    selections = {}
    for name, ids in config.selected_algorithms.items():
        try:
            stage = StageId(name)
        except ValueError:
            raise PipelineSelectionError(f"Unknown pipeline stage: {name}") from None
        for key in ids:
            descriptor = DEFAULT_ALGORITHM_REGISTRY.get(key)
            if descriptor is None:
                raise PipelineSelectionError(f"Unknown algorithm: {key}")
            if descriptor.stage != stage:
                raise PipelineSelectionError(f"{key} belongs to {descriptor.stage.value}, not {name}")
            if not descriptor.executable:
                raise PipelineSelectionError(f"{key} is planned and cannot run yet")
        selections[stage] = tuple(sorted(set(ids)))
    if flags.routing and StageId.ROUTING in selections:
        routing = selections[StageId.ROUTING]
        if not routing:
            raise PipelineSelectionError("Select a router or disable routing")
        if "cskg_expansion" in routing and "gas2_shard_router" not in routing:
            raise PipelineSelectionError("cskg_expansion requires gas2_shard_router")
    if flags.retrieval and selections.get(StageId.RETRIEVAL) == ():
        raise PipelineSelectionError("Select a retrieval algorithm or disable retrieval")
    if flags.synthesis and "offline_llm_synthesis" not in selections.get(
        StageId.SYNTHESIS, _DEFAULT_SELECTIONS[StageId.SYNTHESIS]
    ):
        raise PipelineSelectionError("Enabled synthesis requires offline_llm_synthesis")
    return flags.model_copy(update={"selected_algorithms": selections})


def _adapter_issues(active: Mapping[StageId, list[AlgorithmDescriptor]]) -> list[CompatibilityIssue]:
    issues = []

    def require(stage: StageId, adapter: str, message: str) -> None:
        issues.append(CompatibilityIssue(
            stage_id=stage,
            level=CompatibilityLevel.CONDITIONAL,
            message=message,
            required_adapter=adapter,
        ))

    rewrites = any(item.mutates_working_query for item in active[StageId.QUERY])
    needs_intent = any(item.requires_original_query_intent for item in active[StageId.ROUTING])
    if rewrites and needs_intent:
        require(
            StageId.ROUTING,
            "original_query_routing_guard",
            "Route using the original query before applying query rewrites.",
        )

    score_types = {item.produced_score_type for item in active[StageId.RETRIEVAL]}
    if len(score_types) > 1:
        require(
            StageId.RETRIEVAL,
            "rank_or_calibrated_fusion",
            "Fuse ranks or calibrate scores before combining retrieval results.",
        )

    optimizers = active[StageId.RERANKING]
    if len(optimizers) > 1 and any(item.can_drop_evidence for item in optimizers):
        require(
            StageId.RERANKING,
            "coverage_preserving_evidence_guard",
            "Check evidence coverage after applying multiple optimizers.",
        )

    if any(item.rewrites_grounded_claims for item in active[StageId.SYNTHESIS]):
        require(
            StageId.SYNTHESIS,
            "evidence_ledger_claim_verifier",
            "Verify rewritten claims against the evidence ledger.",
        )
    declared = {issue.required_adapter for issue in issues}
    for stage, descriptors in active.items():
        for descriptor in descriptors:
            for adapter in descriptor.required_adapters:
                if adapter not in declared:
                    require(stage, adapter, f"{descriptor.algorithm_id} requires {adapter}")
                    declared.add(adapter)
    return issues


def evaluate_compatibility(
    toggle_config: StageToggleConfig,
    registry: Mapping[str, AlgorithmDescriptor] | None = None,
) -> CompatibilityReport:
    """Check enabled selections against the supplied registry or the built-in registry."""
    if registry is None:
        registry = DEFAULT_ALGORITHM_REGISTRY
    active = {stage: [] for stage in StageId}
    selected = set()
    issues = []

    def block(stage: StageId, message: str) -> None:
        issues.append(CompatibilityIssue(
            stage_id=stage, level=CompatibilityLevel.BLOCKED, message=message
        ))

    for stage in StageId:
        if not getattr(toggle_config, stage.value):
            continue
        defaults = _DEFAULT_SELECTIONS.get(stage, ())
        ids = toggle_config.selected_algorithms.get(stage, defaults)
        for algorithm_id in dict.fromkeys(ids):
            descriptor = registry.get(algorithm_id)
            if descriptor is None or descriptor.algorithm_id != algorithm_id:
                block(stage, f"Unregistered algorithm: {algorithm_id}")
                continue
            if descriptor.stage != stage:
                block(stage, f"{algorithm_id} belongs to {descriptor.stage.value}, not {stage.value}")
                continue
            active[stage].append(descriptor)
            selected.add(algorithm_id)

    conflicts = set()
    for stage, algorithms in active.items():
        for item in algorithms:
            for other in item.blocked_with:
                if other not in selected:
                    continue
                pair = tuple(sorted((item.algorithm_id, other)))
                if pair not in conflicts:
                    conflicts.add(pair)
                    block(stage, f"{pair[0]} conflicts with {pair[1]}")

    warnings = _adapter_issues(active)
    level = CompatibilityLevel.COMPATIBLE
    if issues:
        level = CompatibilityLevel.BLOCKED
    elif warnings:
        level = CompatibilityLevel.CONDITIONAL

    adapters = []
    for issue in warnings:
        if issue.required_adapter and issue.required_adapter not in adapters:
            adapters.append(issue.required_adapter)
    return CompatibilityReport(
        level=level,
        issues=tuple(issues + warnings),
        required_adapters=tuple(adapters),
    )

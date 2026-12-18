"""Immutable contracts for chat pipeline stages."""

import hashlib
import json
from collections.abc import Mapping
from enum import StrEnum
from typing import Annotated, Literal, Self
from uuid import uuid4

from pydantic import BaseModel, BeforeValidator, ConfigDict, Field, ValidationError, model_validator


class ContractError(Exception):
    pass


class ImmutableFieldViolationError(ContractError):
    pass


class AuthorizationBoundaryError(ContractError):
    pass


class VersionConflictError(ContractError):
    pass


class ContractViolationError(ContractError):
    pass


class StageId(StrEnum):
    QUERY = "query"
    ROUTING = "routing"
    RETRIEVAL = "retrieval"
    RERANKING = "reranking"
    SYNTHESIS = "synthesis"


class StageOutcome(StrEnum):
    PENDING = "pending"
    COMMITTED = "committed"
    BYPASSED = "bypassed"
    DEGRADED = "degraded"
    FAILED = "failed"


class ResultReason(StrEnum):
    SUCCESS = "success"
    DISABLED = "disabled"
    NO_RESULTS = "no_results"
    FALLBACK = "fallback"
    ERROR = "error"


class ScoreType(StrEnum):
    COSINE_SIMILARITY = "cosine_similarity"
    LEXICAL_FTS = "lexical_fts"
    BM25 = "bm25"
    HYBRID = "hybrid"
    RERANK = "rerank"


class CompatibilityLevel(StrEnum):
    COMPATIBLE = "compatible"
    CONDITIONAL = "conditional"
    BLOCKED = "blocked"


class ErrorCategory(StrEnum):
    VALIDATION = "validation"
    AUTHORIZATION = "authorization"
    TIMEOUT = "timeout"
    INTERNAL = "internal"


class CompletionStatus(StrEnum):
    PENDING = "pending"
    COMPLETE = "complete"
    PARTIAL = "partial"
    FAILED = "failed"


class _Contract(BaseModel):
    model_config = ConfigDict(
        frozen=True, extra="forbid", strict=True, revalidate_instances="always",
        allow_inf_nan=False,
    )


def _digest(value: object) -> str:
    data = json.dumps(value, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(data.encode()).hexdigest()


class QueryVariant(_Contract):
    text: str = Field(min_length=1)
    weight: float = 1.0


class InferenceSummary(_Contract):
    llm_calls_used: int = 0
    llm_budget_exhausted: bool = False
    hyde_skipped_reason: str | None = None
    multi_query_skipped_reason: str | None = None
    self_critique_applied: bool = False
    self_critique_revised: bool = False
    self_critique_skipped_reason: str | None = None


class RoutingDecision(_Contract):
    query_vec: tuple[float, ...] | None = None
    rack_ids: tuple[str, ...] = ()
    shard_ids: tuple[str, ...] = ()


class Evidence(_Contract):
    evidence_id: str = Field(default_factory=lambda: str(uuid4()), min_length=1)
    content: str
    source_url: str | None
    title_or_url: str
    dia_level: str
    score: float
    calibrated_score: float | None = None
    transformation_history: tuple[str, ...] = ()
    document_id: str | None = None
    chunk_id: str | None = None
    score_type: ScoreType = ScoreType.COSINE_SIMILARITY
    rack_id: str | None = None
    shard_id: str | None = None
    provenance_hash: str = ""

    @property
    def original_score(self) -> float:
        return self.score

    @model_validator(mode="after")
    def _verify_provenance(self) -> Self:
        # Ranking and per-request IDs can change without changing the source.
        digest = _digest((self.content, self.source_url, self.title_or_url,
                          self.dia_level, self.rack_id, self.shard_id))
        if self.provenance_hash and self.provenance_hash != digest:
            raise ValueError("Evidence does not match its provenance hash")
        object.__setattr__(self, "provenance_hash", digest)
        return self

    @classmethod
    def from_legacy_chunk(
        cls,
        chunk: Mapping[str, object],
        *,
        rack_id: str | None = None,
        shard_id: str | None = None,
        evidence_id: str | None = None,
    ) -> Self:
        fields = dict(chunk)
        if evidence_id is not None:
            fields["evidence_id"] = evidence_id
        return cls(**fields, rack_id=rack_id, shard_id=shard_id)


class StageRecord(_Contract):
    stage_id: StageId
    outcome: StageOutcome = StageOutcome.PENDING
    reason: ResultReason | None = None


class CompatibilityIssue(_Contract):
    stage_id: StageId
    level: CompatibilityLevel
    message: str
    required_adapter: str | None = None


class CompatibilityReport(_Contract):
    level: CompatibilityLevel = CompatibilityLevel.COMPATIBLE
    issues: tuple[CompatibilityIssue, ...] = ()
    required_adapters: tuple[str, ...] = ()

    @property
    def status(self) -> str:
        return self.level.name


_SYNTHESIS_FIELDS = {"provider", "fallback_used", "fallback_reason", "model_used"}


class TraceEvent(StageRecord):
    provider: str | None = Field(default=None, exclude_if=lambda value: value is None)
    fallback_used: bool | None = Field(default=None, exclude_if=lambda value: value is None)
    fallback_reason: str | None = Field(default=None, exclude_if=lambda value: value is None)
    model_used: str | None = Field(default=None, exclude_if=lambda value: value is None)
    state_version: int = Field(ge=1)


class ErrorRecord(_Contract):
    stage_id: StageId
    category: ErrorCategory
    message: str


class AnswerObject(_Contract):
    provider: str | None = None
    fallback_used: bool = False
    fallback_reason: str | None = None
    model_used: str | None = None
    text: str
    status: CompletionStatus = CompletionStatus.COMPLETE


class StageToggleConfig(_Contract):
    query: bool = True
    routing: bool = True
    retrieval: bool = True
    reranking: bool = True
    synthesis: bool = True
    selected_algorithms: dict[StageId, tuple[str, ...]] = Field(default_factory=dict)

    @property
    def bitmask(self) -> int:
        mask = 0
        for bit, stage in enumerate(StageId):
            if getattr(self, stage.value):
                mask |= 1 << bit
        return mask

    @classmethod
    def from_bitmask(cls, mask: int) -> Self:
        if type(mask) is not int or not 0 <= mask < 32:
            raise ContractViolationError("Expected a five-bit integer")
        flags = {}
        for bit, stage in enumerate(StageId):
            flags[stage.value] = bool(mask & (1 << bit))
        return cls(**flags)


class PipelineConfig(_Contract):
    version: int = Field(default=1, ge=1, le=1)
    preset: Literal["naive", "adaptive", "modular", "agentic"] | None = None
    stage_mask: int = Field(ge=0, le=31)
    selected_algorithms: dict[str, list[str]] = Field(default_factory=dict)

    def metadata(self) -> dict:
        canonical = self.model_dump()
        canonical["selected_algorithms"] = {
            stage: sorted(set(ids)) for stage, ids in self.selected_algorithms.items()
        }
        return {**canonical, "config_hash": _digest(canonical)}


class _RoutedShard(_Contract):
    shard_id: str
    title: str
    category: str | None
    similarity: float


class _Neighbor(_Contract):
    shard_id: str
    title: str
    via_shard_id: str
    relation_type: str
    weight: float
    shared_entities: str


def _freeze_list(value: object) -> object:
    return tuple(value) if isinstance(value, list) else value


type _LegacyArray[T] = Annotated[tuple[T, ...], BeforeValidator(_freeze_list)]


class CitationGrounding(_Contract):
    citations_found: int
    citations_verified: int
    unverified_citations: tuple[str, ...]


class Gas2Trace(_Contract):
    routing_bypassed: bool | None = Field(default=None, exclude_if=lambda value: value is None)
    retrieval_mode: str | None = Field(default=None, exclude_if=lambda value: value is None)
    mode: str
    mounted_shard_ids: _LegacyArray[str]
    mounted_rack_ids: _LegacyArray[str]
    stage1_routed_shards: _LegacyArray[_RoutedShard]
    stage2_graph_neighbors: _LegacyArray[_Neighbor]
    total_shards: int
    shards_searched: int
    search_space_reduction_pct: float
    fusion_method: str | None = Field(default=None, exclude_if=lambda value: value is None)
    dense_candidates: int | None = Field(default=None, ge=0, exclude_if=lambda value: value is None)
    lexical_candidates: int | None = Field(default=None, ge=0, exclude_if=lambda value: value is None)


_BOUNDARY = frozenset({
    "request_id", "schema_version", "original_query", "mounted_rack_ids",
    "mounted_shard_ids", "model", "online", "top_k", "pipeline_config",
})


class PipelineState(_Contract):
    request_id: str = Field(default_factory=lambda: str(uuid4()), min_length=1)
    schema_version: str = "1.0"
    original_query: str = Field(min_length=1)
    mounted_rack_ids: tuple[str, ...] = ()
    mounted_shard_ids: tuple[str, ...] = ()
    model: str = "llama3-8b"
    online: bool = False
    top_k: int = 5
    state_version: int = Field(default=0, ge=0)
    pipeline_config: PipelineConfig | None = None
    toggles: StageToggleConfig = StageToggleConfig()
    query_variants: tuple[QueryVariant, ...] = ()
    hyde_passage: str | None = None
    inference: InferenceSummary = InferenceSummary()
    routing: RoutingDecision = RoutingDecision()
    evidence_ledger: tuple[Evidence, ...] = ()
    selected_context_ids: tuple[str, ...] = ()
    gas2_trace: Gas2Trace | None = None
    answer: AnswerObject | None = None
    citation_grounding: CitationGrounding | None = None
    compatibility: CompatibilityReport = CompatibilityReport()
    errors: tuple[ErrorRecord, ...] = ()
    stage_records: tuple[StageRecord, ...] = ()
    trace: tuple[TraceEvent, ...] = ()

    @classmethod
    def from_chat_request(cls, request: BaseModel | Mapping[str, object]) -> Self:
        data = request.model_dump() if isinstance(request, BaseModel) else dict(request)
        data.pop("llm_provider", None)
        data.pop("llm_base_url", None)
        query = data.pop("query")
        if not isinstance(query, str) or not query.strip():
            raise ContractViolationError("Query cannot be empty.")
        if data.keys() - {"rack_ids", "shard_ids", "model", "online", "top_k", "pipeline_config"}:
            raise ContractViolationError("Unexpected chat request fields")
        return cls(
            original_query=query.strip(),
            mounted_rack_ids=_freeze_list(data.pop("rack_ids", ())),
            mounted_shard_ids=_freeze_list(data.pop("shard_ids", ())),
            **data,
        )

    @model_validator(mode="after")
    def _check_context(self) -> Self:
        ids = {item.evidence_id for item in self.evidence_ledger}
        if len(ids) != len(self.evidence_ledger):
            raise ValueError("Duplicate evidence ID")
        selected = set(self.selected_context_ids)
        if len(selected) != len(self.selected_context_ids) or not selected <= ids:
            raise ValueError("Context IDs must be unique ledger entries")

        racks = set(self.mounted_rack_ids)
        shards = set(self.mounted_shard_ids)
        legacy = self.gas2_trace
        if legacy and (legacy.mounted_rack_ids != self.mounted_rack_ids
                       or legacy.mounted_shard_ids != self.mounted_shard_ids):
            raise AuthorizationBoundaryError("Trace mounts differ from request")
        if not racks and not shards:
            return self

        if not racks.issuperset(self.routing.rack_ids) or not shards.issuperset(self.routing.shard_ids):
            raise AuthorizationBoundaryError("Route exceeds mounted sources")
        if legacy:
            for route in legacy.stage1_routed_shards:
                if route.shard_id not in shards:
                    raise AuthorizationBoundaryError("Unapproved routed shard")
            for neighbor in legacy.stage2_graph_neighbors:
                if neighbor.shard_id not in shards or neighbor.via_shard_id not in shards:
                    raise AuthorizationBoundaryError("Unapproved shard hop")
        for item in self.evidence_ledger:
            if item.rack_id is None and item.shard_id is None:
                raise AuthorizationBoundaryError("Mounted evidence requires a source ID")
            if item.rack_id is not None and item.rack_id not in racks:
                raise AuthorizationBoundaryError("Unapproved rack")
            if item.shard_id is not None and item.shard_id not in shards:
                raise AuthorizationBoundaryError("Unapproved shard")
        return self

    def semantic_fingerprint(self) -> str:
        audit = {"state_version", "trace", "stage_records"}
        return _digest(self.model_dump(mode="json", exclude=audit))

    def to_api_response(self, include_pase_meta: bool = False) -> dict:
        ledger = {item.evidence_id: item for item in self.evidence_ledger}
        sources = []
        for key in self.selected_context_ids:
            item = ledger[key]
            sources.append({
                "title_or_url": item.title_or_url,
                "source_type": "rack" if item.source_url else "shard",
                "score": item.calibrated_score if item.calibrated_score is not None else item.original_score,
            })
        response = {
            "answer": self.answer.text if self.answer else "",
            "chunks_used": len(sources),
            "gas2_trace": self.gas2_trace.model_dump(mode="json") if self.gas2_trace else {},
            "sources": sources,
        }
        if include_pase_meta:
            response["pase_meta"] = {
                "request_id": self.request_id,
                "schema_version": self.schema_version,
                "state_version": self.state_version,
                "trace": [event.model_dump(mode="json") for event in self.trace],
            }
            if self.answer and self.answer.provider:
                response["pase_meta"].update(self.answer.model_dump(include=_SYNTHESIS_FIELDS))
            if self.pipeline_config is not None:
                meta = response["pase_meta"]
                meta.update(self.pipeline_config.metadata())
                meta.update(self.inference.model_dump())
                meta["query_variants_count"] = len(self.query_variants)
                meta["hyde_generated"] = bool(self.hyde_passage)
                if not self.toggles.routing:
                    meta["routing_bypassed"] = True
                if self.gas2_trace and self.gas2_trace.retrieval_mode:
                    for key in ("retrieval_mode", "dense_candidates", "lexical_candidates"):
                        meta[key] = getattr(self.gas2_trace, key)
                if self.citation_grounding:
                    meta["citation_grounding"] = self.citation_grounding.model_dump(mode="json")
        return response


def commit_transition(
    state: PipelineState,
    stage_id: StageId,
    *,
    expected_version: int,
    updates: Mapping[str, object] | None = None,
    outcome: StageOutcome = StageOutcome.COMMITTED,
    reason: ResultReason = ResultReason.SUCCESS,
) -> PipelineState:
    """Validate a candidate snapshot before publishing its new version."""
    if type(expected_version) is not int or expected_version != state.state_version:
        raise VersionConflictError(f"Expected {expected_version}, found {state.state_version}")
    changes = dict(updates) if updates is not None else {}
    locked = _BOUNDARY.intersection(changes)
    if locked:
        raise ImmutableFieldViolationError(f"Locked fields: {sorted(locked)}")
    if changes.keys() & {"trace", "stage_records", "state_version"}:
        raise ContractViolationError("Transition history is managed by the pipeline")
    if outcome == StageOutcome.BYPASSED and changes:
        raise ContractViolationError("Bypass cannot change semantic state")

    version = state.state_version + 1
    try:
        record = StageRecord(stage_id=stage_id, outcome=outcome, reason=reason)
        details = {}
        answer = changes.get("answer")
        if stage_id == StageId.SYNTHESIS and isinstance(answer, AnswerObject):
            details = answer.model_dump(include=_SYNTHESIS_FIELDS)
        event = TraceEvent(**record.model_dump(), state_version=version, **details)
        candidate = state.model_dump()
        candidate.update(changes)
        candidate.update(
            state_version=version,
            stage_records=state.stage_records + (record,),
            trace=state.trace + (event,),
        )
        result = PipelineState.model_validate(candidate)
    except ValidationError as exc:
        raise ContractViolationError(str(exc)) from exc

    if result.evidence_ledger[:len(state.evidence_ledger)] != state.evidence_ledger:
        raise ContractViolationError("Evidence ledger is append-only")
    return result


def record_bypass_transition(
    state: PipelineState, stage_id: StageId, *, expected_version: int
) -> PipelineState:
    return commit_transition(
        state, stage_id, expected_version=expected_version,
        outcome=StageOutcome.BYPASSED, reason=ResultReason.DISABLED,
    )

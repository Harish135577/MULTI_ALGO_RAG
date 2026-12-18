"""Async adapters for the synchronous GAS² backend."""

import asyncio
import re
from collections.abc import Callable
from contextlib import closing, contextmanager
from threading import Lock
from typing import Any

from core.contracts import (
    AnswerObject,
    AuthorizationBoundaryError,
    CitationGrounding,
    CompletionStatus,
    Evidence,
    Gas2Trace,
    PipelineState,
    RoutingDecision,
    StageId,
    StageOutcome,
)
from core.merge import deduplicate, guard_evidence_selection, mmr
from core.orchestrator import (
    EmptyResult,
    PipelineOrchestrator,
    StageExecutionResult,
    StageHandler,
)


type ConnectionFactory = Callable[[], Any]
_CHUNK_FIELDS = {"content", "source_url", "title_or_url", "dia_level", "score"}


class SearchSession:
    """One request may lend its idle routing connection to the retrieval worker."""

    def __init__(self, factory: ConnectionFactory):
        self.factory = factory
        self.idle = None
        self.closed = False
        self.lock = Lock()

    @contextmanager
    def borrow(self, *, retain=False):
        with self.lock:
            conn, self.idle = self.idle, None
        if conn is None:
            conn = self.factory()
        try:
            yield conn
            if retain:
                with self.lock:
                    if not self.closed:
                        self.idle = conn
                        conn = None
        finally:
            if conn is not None:
                conn.close()

    def close(self):
        # A timed-out worker still owns its connection until its query returns.
        with self.lock:
            self.closed = True
            conn, self.idle = self.idle, None
        if conn is not None:
            conn.close()


def _connection(factory, *, retain=False):
    if isinstance(factory, SearchSession):
        return factory.borrow(retain=retain)
    return closing(factory())


def _route(conn_factory: ConnectionFactory | SearchSession, query: str, expand: bool) -> tuple[Gas2Trace, tuple[float, ...]]:
    import retrieval

    query_vec = tuple(retrieval.compute_query_fingerprint(query))
    vector = retrieval._vec_to_pg(query_vec)
    with _connection(conn_factory, retain=True) as conn, conn.cursor() as cursor:
        primary, total = retrieval.stage1_route_shards(cursor, vector, top_shards=2)
        ids = [item["shard_id"] for item in primary]
        neighbors = []
        if expand and ids:
            neighbors = retrieval.get_one_hop_neighbors(cursor, ids, max_neighbors=2)

    count = len(primary) + len(neighbors)
    reduction = 0.0
    if total:
        reduction = round(max(0, total - count) / total * 100.0, 1)
    return Gas2Trace(
        mode="GAS2_THREE_STAGE",
        mounted_shard_ids=(),
        mounted_rack_ids=(),
        stage1_routed_shards=primary,
        stage2_graph_neighbors=neighbors,
        total_shards=total,
        shards_searched=count,
        search_space_reduction_pct=reduction,
    ), query_vec


def make_routing_handler(conn_factory: ConnectionFactory | SearchSession) -> StageHandler:
    async def route(
        state: PipelineState, active_algorithms: tuple[str, ...], required_adapters: tuple[str, ...],
    ) -> StageExecutionResult:
        if state.mounted_rack_ids or state.mounted_shard_ids:
            decision = RoutingDecision(
                rack_ids=state.mounted_rack_ids, shard_ids=state.mounted_shard_ids
            )
            return StageExecutionResult({"routing": decision})

        if "metadata_router" in active_algorithms:
            trace = Gas2Trace(
                mode="EMPTY_SCOPE", mounted_shard_ids=(), mounted_rack_ids=(),
                stage1_routed_shards=(), stage2_graph_neighbors=(), total_shards=0,
                shards_searched=0, search_space_reduction_pct=0.0,
            )
            return EmptyResult({"routing": RoutingDecision(), "gas2_trace": trace})

        trace, vector = await asyncio.to_thread(
            _route, conn_factory, state.original_query, "cskg_expansion" in active_algorithms
        )
        targets = trace.stage1_routed_shards + trace.stage2_graph_neighbors
        decision = RoutingDecision(shard_ids=tuple(item.shard_id for item in targets), query_vec=vector)
        return StageExecutionResult({"routing": decision, "gas2_trace": trace})

    return route


def _evidence(state: PipelineState, chunk: dict) -> Evidence:
    rack = chunk.get("rack_id")
    shard = chunk.get("shard_id")
    racks = state.mounted_rack_ids
    shards = state.mounted_shard_ids
    if racks or shards:
        # The legacy query accepts a row matching either mount.
        if rack is None and shard is None and len(racks) + len(shards) == 1:
            rack = racks[0] if racks else None
            shard = shards[0] if shards else None
        if rack not in racks and shard not in shards:
            raise AuthorizationBoundaryError("Cannot attribute chunk to a mounted source")
        rack = rack if rack in racks else None
        shard = shard if shard in shards else None

    fields = {key: chunk[key] for key in _CHUNK_FIELDS}
    for key in ("calibrated_score", "transformation_history", "document_id", "chunk_id", "score_type"):
        if key in chunk:
            fields[key] = chunk[key]
    return Evidence.from_legacy_chunk(fields, rack_id=rack, shard_id=shard)


def _retrieve(
    conn_factory: ConnectionFactory | SearchSession, state: PipelineState, algorithms: tuple[str, ...]
) -> StageExecutionResult:
    from retrieval import run_gas2_retrieval

    shards = state.mounted_shard_ids
    planned = (
        not shards and not state.mounted_rack_ids
        and state.gas2_trace is not None
        and bool(state.stage_records)
        and state.stage_records[-1].stage_id == StageId.ROUTING
        and state.stage_records[-1].outcome == StageOutcome.COMMITTED
    )
    options: dict[str, Any] = {}
    if not state.toggles.routing:
        options["bypass_routing"] = True
    configured = state.pipeline_config is not None or bool(state.toggles.selected_algorithms)
    if configured or not state.toggles.routing:
        mode = "gas2_retrieval"
        if algorithms in (("dense_vector",), ("lexical_fts",)):
            mode = algorithms[0]
        options["retrieval_mode"] = mode
        if state.toggles.routing and not shards and not state.mounted_rack_ids and not planned:
            # A degraded routing stage must never silently widen the search scope.
            return EmptyResult({"selected_context_ids": ()})
        if planned and state.gas2_trace is not None and not state.routing.shard_ids:
            trace = state.gas2_trace.model_copy(update={
                "retrieval_mode": mode, "dense_candidates": 0, "lexical_candidates": 0,
            })
            return EmptyResult({"gas2_trace": trace, "selected_context_ids": ()})
    if planned:
        options["planned_shard_ids"] = list(state.routing.shard_ids)
        options["query_vec"] = state.routing.query_vec

    with _connection(conn_factory) as conn:
        chunks, trace = run_gas2_retrieval(
            conn=conn,
            query=state.original_query,
            rack_ids=list(state.mounted_rack_ids) or None,
            shard_ids=list(shards) or None,
            top_k=state.top_k,
            **options,
        )

    if planned and state.gas2_trace is not None:
        routing_trace = state.gas2_trace.model_dump()
        for key in ("fusion_method", "dense_candidates", "lexical_candidates", "retrieval_mode"):
            if key in trace:
                routing_trace[key] = trace[key]
        trace = routing_trace
    items = [_evidence(state, chunk) for chunk in chunks]
    updates = {
        "evidence_ledger": state.evidence_ledger + tuple(items),
        "selected_context_ids": tuple(item.evidence_id for item in items),
        "gas2_trace": trace,
    }
    if not items:
        return EmptyResult(updates)
    return StageExecutionResult(updates)


def make_retrieval_handler(conn_factory: ConnectionFactory | SearchSession) -> StageHandler:
    async def retrieve(
        state: PipelineState, active_algorithms: tuple[str, ...], required_adapters: tuple[str, ...],
    ) -> StageExecutionResult:
        return await asyncio.to_thread(_retrieve, conn_factory, state, active_algorithms)

    return retrieve


def _synthesize(
    state: PipelineState, provider: str | None, base_url: str | None, api_key: str | None,
) -> AnswerObject:
    import llm_engine
    import retrieval

    ledger = {item.evidence_id: item for item in state.evidence_ledger}
    chunks = []
    for key in state.selected_context_ids:
        chunks.append(ledger[key].model_dump(include=_CHUNK_FIELDS))
    detailed = vars(retrieval).get("synthesize_grounded_answer_detailed")
    if state.online or provider == "ollama":
        result = llm_engine.synthesize_grounded_answer_detailed(
            state.original_query, chunks, model=state.model, online=state.online,
            provider=provider, base_url=base_url, api_key=api_key,
        )
    elif detailed is not None:
        result = detailed(state.original_query, chunks, model=state.model, online=False)
    else:
        text = retrieval.synthesize_grounded_answer(
            state.original_query, chunks, model=state.model, online=state.online
        )
        return AnswerObject(text=text)

    snippets = result["used_fallback"] and not result["model_used"]
    return AnswerObject(
        text=result["answer"],
        provider=result.get("provider"),
        status=CompletionStatus.PARTIAL if snippets else CompletionStatus.COMPLETE,
        fallback_used=result["used_fallback"],
        fallback_reason=result["fallback_reason"],
        model_used=result["model_used"],
    )


_CITATION = re.compile(r"\[(?:(source|chunk)\s*[:#]?\s*([^\]\n]+)|(\d+))\]", re.I)


def verify_citations(state: PipelineState, text: str) -> CitationGrounding:
    positions = {str(i) for i in range(1, len(state.selected_context_ids) + 1)}
    sources = set()
    chunks = set()
    for item in state.evidence_ledger:
        sources.update((item.title_or_url, item.source_url, item.document_id, item.shard_id, item.rack_id))
        chunks.update((item.chunk_id, item.evidence_id))
    found = 0
    unverified = []
    for match in _CITATION.finditer(text):
        found += 1
        kind, reference, number = match.groups()
        key = (reference or number).strip()
        if kind and kind.lower() == "chunk":
            valid = key in chunks
        elif number:
            valid = key in positions
        else:
            valid = key in sources or key in positions
        if not valid:
            unverified.append(match.group())
    return CitationGrounding(
        citations_found=found, citations_verified=found - len(unverified),
        unverified_citations=tuple(unverified),
    )


def make_synthesis_handler(
    *, provider: str | None = None, base_url: str | None = None, api_key: str | None = None,
) -> StageHandler:
    async def synthesize(
        state: PipelineState, active_algorithms: tuple[str, ...], required_adapters: tuple[str, ...],
    ) -> StageExecutionResult:
        answer = await asyncio.to_thread(_synthesize, state, provider, base_url, api_key)
        updates: dict[str, Any] = {"answer": answer}
        if "citation_grounding" in active_algorithms:
            updates["citation_grounding"] = verify_citations(state, answer.text)
        return StageExecutionResult(
            updates,
            insufficient_evidence=not state.selected_context_ids,
        )

    return synthesize


async def _keep_query(
    state: PipelineState, active_algorithms: tuple[str, ...], required_adapters: tuple[str, ...],
) -> StageExecutionResult:
    return StageExecutionResult()


async def _guard_context(
    state: PipelineState, active_algorithms: tuple[str, ...], required_adapters: tuple[str, ...],
) -> StageExecutionResult:
    ledger = {item.evidence_id: item for item in state.evidence_ledger}
    items = [ledger[key] for key in state.selected_context_ids]
    if "deduplication" in active_algorithms:
        items = deduplicate(items)
    if "mmr" in active_algorithms:
        items = mmr(items)
    ids = guard_evidence_selection(
        state.evidence_ledger, [item.evidence_id for item in items], min_keep=1
    )
    return StageExecutionResult({"selected_context_ids": ids})


def build_default_gas2_orchestrator(
    conn_factory: ConnectionFactory | SearchSession,
    *, provider: str | None = None, base_url: str | None = None, api_key: str | None = None,
) -> PipelineOrchestrator:
    return PipelineOrchestrator({
        StageId.QUERY: _keep_query,
        StageId.ROUTING: make_routing_handler(conn_factory),
        StageId.RETRIEVAL: make_retrieval_handler(conn_factory),
        StageId.RERANKING: _guard_context,
        StageId.SYNTHESIS: make_synthesis_handler(provider=provider, base_url=base_url, api_key=api_key),
    })

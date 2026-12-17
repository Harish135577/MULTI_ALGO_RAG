"""Async adapters for the synchronous GAS² backend."""

import asyncio
from collections.abc import Callable
from contextlib import closing, contextmanager
from typing import Any

from core.contracts import (
    AnswerObject,
    AuthorizationBoundaryError,
    Evidence,
    Gas2Trace,
    PipelineState,
    RoutingDecision,
    StageId,
    StageOutcome,
)
from core.merge import guard_evidence_selection
from core.orchestrator import (
    EmptyResult,
    PipelineOrchestrator,
    StageExecutionResult,
    StageHandler,
)


type ConnectionFactory = Callable[[], Any]
_CHUNK_FIELDS = {"content", "source_url", "title_or_url", "dia_level", "score"}


def _route(conn_factory: ConnectionFactory, query: str) -> Gas2Trace:
    import retrieval

    vector = retrieval._vec_to_pg(retrieval.compute_query_fingerprint(query))
    with closing(conn_factory()) as conn, conn.cursor() as cursor:
        primary, total = retrieval.stage1_route_shards(cursor, vector, top_shards=2)
        ids = [item["shard_id"] for item in primary]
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
    )


def make_routing_handler(conn_factory: ConnectionFactory) -> StageHandler:
    async def route(state: PipelineState, active_algorithms, required_adapters):
        if state.mounted_rack_ids or state.mounted_shard_ids:
            decision = RoutingDecision(
                rack_ids=state.mounted_rack_ids, shard_ids=state.mounted_shard_ids
            )
            return StageExecutionResult({"routing": decision})

        trace = await asyncio.to_thread(_route, conn_factory, state.original_query)
        targets = trace.stage1_routed_shards + trace.stage2_graph_neighbors
        decision = RoutingDecision(shard_ids=tuple(item.shard_id for item in targets))
        return StageExecutionResult({"routing": decision, "gas2_trace": trace})

    return route


class _ChunkReader:
    """Retain source columns that the legacy retriever omits from its output."""

    def __init__(self, conn):
        self.conn = conn
        self.rows = []

    @contextmanager
    def cursor(self):
        with self.conn.cursor() as cursor:
            self._cursor = cursor
            try:
                yield self
            finally:
                self._cursor = None

    def execute(self, *args, **kwargs):
        return self._cursor.execute(*args, **kwargs)

    def fetchone(self):
        return self._cursor.fetchone()

    def fetchall(self):
        rows = self._cursor.fetchall()
        if rows and "content" in rows[0]:
            self.rows = rows
        return rows


def _evidence(state: PipelineState, chunk: dict, row: dict) -> Evidence:
    rack = row.get("rackId", chunk.get("rack_id"))
    shard = row.get("shardId", chunk.get("shard_id"))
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
    return Evidence.from_legacy_chunk(fields, rack_id=rack, shard_id=shard)


def _retrieve(conn_factory: ConnectionFactory, state: PipelineState) -> StageExecutionResult:
    from retrieval import run_gas2_retrieval

    shards = state.mounted_shard_ids
    planned = (
        not shards and not state.mounted_rack_ids
        and state.gas2_trace is not None
        and bool(state.stage_records)
        and state.stage_records[-1].stage_id == StageId.ROUTING
        and state.stage_records[-1].outcome == StageOutcome.COMMITTED
    )
    if planned:
        shards = state.routing.shard_ids
        if not shards:
            return EmptyResult({"selected_context_ids": ()})

    with closing(conn_factory()) as conn:
        reader = _ChunkReader(conn)
        chunks, trace = run_gas2_retrieval(
            conn=reader,
            query=state.original_query,
            rack_ids=list(state.mounted_rack_ids) or None,
            shard_ids=list(shards) or None,
            top_k=state.top_k,
        )

    if reader.rows and len(reader.rows) != len(chunks):
        raise AuthorizationBoundaryError("Chunk source count differs from retrieval results")
    items = []
    for index, chunk in enumerate(chunks):
        row = reader.rows[index] if reader.rows else {}
        if row and row["content"] != chunk["content"]:
            raise AuthorizationBoundaryError("Chunk order differs from retrieval results")
        items.append(_evidence(state, chunk, row))

    updates = {
        "evidence_ledger": state.evidence_ledger + tuple(items),
        "selected_context_ids": tuple(item.evidence_id for item in items),
        "gas2_trace": state.gas2_trace if planned else trace,
    }
    if not items:
        return EmptyResult(updates)
    return StageExecutionResult(updates)


def make_retrieval_handler(conn_factory: ConnectionFactory) -> StageHandler:
    async def retrieve(state: PipelineState, active_algorithms, required_adapters):
        return await asyncio.to_thread(_retrieve, conn_factory, state)

    return retrieve


def _synthesize(state: PipelineState) -> str:
    from retrieval import synthesize_grounded_answer

    ledger = {item.evidence_id: item for item in state.evidence_ledger}
    chunks = []
    for key in state.selected_context_ids:
        chunks.append(ledger[key].model_dump(include=_CHUNK_FIELDS))
    return synthesize_grounded_answer(
        state.original_query, chunks, model=state.model, online=state.online
    )


def make_synthesis_handler() -> StageHandler:
    async def synthesize(state: PipelineState, active_algorithms, required_adapters):
        answer = await asyncio.to_thread(_synthesize, state)
        return StageExecutionResult(
            {"answer": AnswerObject(text=answer)},
            insufficient_evidence=not state.selected_context_ids,
        )

    return synthesize


async def _keep_query(state, active_algorithms, required_adapters):
    return StageExecutionResult()


async def _guard_context(state, active_algorithms, required_adapters):
    ids = guard_evidence_selection(state.evidence_ledger, state.selected_context_ids)
    return StageExecutionResult({"selected_context_ids": ids})


def build_default_gas2_orchestrator(conn_factory: ConnectionFactory) -> PipelineOrchestrator:
    return PipelineOrchestrator({
        StageId.QUERY: _keep_query,
        StageId.ROUTING: make_routing_handler(conn_factory),
        StageId.RETRIEVAL: make_retrieval_handler(conn_factory),
        StageId.RERANKING: _guard_context,
        StageId.SYNTHESIS: make_synthesis_handler(),
    })

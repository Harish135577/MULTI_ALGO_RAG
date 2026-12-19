from math import isfinite
from typing import Dict, List, Literal, Optional, Tuple

import llm_engine
import router
from core.contracts import AuthorizationBoundaryError, Evidence, ScoreType
from core.merge import RRF_DENSE_WEIGHT, RRF_LEXICAL_WEIGHT, fuse_evidence_lists
from cskg import get_one_hop_neighbors
from llm_engine import generate_offline_answer
from sfe import compute_query_fingerprint


def _vec_to_pg(vec: List[float]) -> str:
    return "[" + ",".join(f"{x:.6f}" for x in vec) + "]"


def stage1_route_shards(
    cur,
    query_vec_str: str,
    top_shards: int | None = None,
    min_similarity: float = 0.20,
    *,
    top_k: int | None = None,
) -> Tuple[List[Dict], int]:
    """Return the best matching shards and the total active shard count."""
    cur.execute(
        '''
        SELECT COUNT(*) AS total
        FROM knowledge_shards
        WHERE "isEncrypted" = false AND "docCount" > 0;
        '''
    )
    total_active_shards = int(cur.fetchone()["total"])
    if top_k is not None:
        if top_shards is not None:
            raise ValueError("Specify only one shard limit")
        top_shards = top_k
    if top_shards is None:
        top_shards = router.compute_adaptive_shard_k(total_active_shards)
    if total_active_shards == 0:
        return [], 0

    cur.execute(
        '''
        SELECT
            id,
            title,
            category,
            (1 - (centroid <=> %s::vector)) AS similarity
        FROM knowledge_shards
        WHERE "isEncrypted" = false
          AND "docCount" > 0
          AND centroid IS NOT NULL
        ORDER BY centroid <=> %s::vector ASC
        LIMIT %s;
        ''',
        (query_vec_str, query_vec_str, top_shards),
    )
    rows = cur.fetchall()

    selected = []
    for row in rows:
        sim = round(float(row["similarity"]), 4)
        # Keep the nearest shard even when none meet the threshold.
        if top_k is not None or sim >= min_similarity or not selected:
            selected.append({
                "shard_id": row["id"],
                "title": row["title"],
                "category": row["category"],
                "similarity": sim,
            })

    return selected, total_active_shards


type RetrievalMode = Literal["dense_vector", "lexical_fts", "gas2_retrieval"]


def run_gas2_retrieval(
    conn,
    query: str,
    rack_ids: Optional[List[str]] = None,
    shard_ids: Optional[List[str]] = None,
    top_k: int = 5,
    query_vec: Optional[List[float]] = None,
    planned_shard_ids: Optional[List[str]] = None,
    *,
    bypass_routing: bool = False,
    retrieval_mode: RetrievalMode | None = None,
    hyde_passage: str | None = None,
    query_variants: tuple[str, ...] = (),
) -> Tuple[List[Dict], Dict]:
    """Search mounted sources or route the query to matching shards and their neighbors."""
    dense_enabled = retrieval_mode != "lexical_fts"
    lexical_enabled = retrieval_mode != "dense_vector"
    global_search = bypass_routing and not (rack_ids or shard_ids)
    needs_route = not (rack_ids or shard_ids or bypass_routing) and planned_shard_ids is None
    if global_search or query_variants or hyde_passage:
        top_k = max(0, min(top_k, 50))
    if query_vec is None and (needs_route or dense_enabled):
        query_vec = compute_query_fingerprint(query)
    q_vec_str = _vec_to_pg(query_vec) if query_vec is not None else None

    trace: Dict = {
        "mode": "GAS2_THREE_STAGE",
        "mounted_shard_ids": shard_ids or [],
        "mounted_rack_ids": rack_ids or [],
        "stage1_routed_shards": [],
        "stage2_graph_neighbors": [],
        "total_shards": 0,
        "shards_searched": 0,
        "search_space_reduction_pct": 0.0,
    }

    if bypass_routing:
        trace["routing_bypassed"] = True
    if retrieval_mode:
        trace["retrieval_mode"] = retrieval_mode

    title = "s.title"
    join = 'LEFT JOIN knowledge_shards s ON s.id = c."shardId"'
    predicate = 'c."shardId" = ANY(%s)'

    with conn.cursor() as cur:
        if shard_ids and rack_ids:
            trace["mode"] = "MOUNTED_SHARDS_AND_RACKS"
            predicate = 'c."shardId" = ANY(%s) OR c."rackId" = ANY(%s)'
            filters = (shard_ids, rack_ids)
        elif shard_ids:
            trace["mode"] = "MOUNTED_SHARDS"
            trace["shards_searched"] = len(shard_ids)
            filters = (shard_ids,)
        elif rack_ids:
            trace["mode"] = "SCRAPING_RACKS"
            title = "NULL"
            join = ""
            predicate = 'c."rackId" = ANY(%s)'
            filters = (rack_ids,)
        elif global_search:
            trace["mode"] = "CORPUS_WIDE"
            predicate = 's."isEncrypted" = false AND s."docCount" > 0'
            filters = ()
        elif planned_shard_ids is not None:
            trace["shards_searched"] = len(planned_shard_ids)
            filters = (list(planned_shard_ids),) if planned_shard_ids else ()
        else:
            primary_shards, total_shards = stage1_route_shards(cur, q_vec_str)
            primary_ids = [s["shard_id"] for s in primary_shards]

            neighbors = get_one_hop_neighbors(cur, primary_ids, max_neighbors=2)
            neighbor_ids = [n["shard_id"] for n in neighbors]

            target_shard_ids = primary_ids + neighbor_ids

            trace["stage1_routed_shards"] = primary_shards
            trace["stage2_graph_neighbors"] = neighbors
            trace["total_shards"] = total_shards
            trace["shards_searched"] = len(target_shard_ids)
            if total_shards > 0:
                saved = max(0, total_shards - len(target_shard_ids))
                trace["search_space_reduction_pct"] = round((saved / total_shards) * 100.0, 1)

            filters = (target_shard_ids,) if target_shard_ids else ()

        batches: list[list[dict]] = []
        weights: list[float] = []
        dense_count = lexical_count = 0
        if filters or global_search:
            candidate_k = max(top_k * 4, 20)
            score = "1 - (c.embedding <=> %s::vector) AS dense_score"
            if not dense_enabled:
                score = "ts_rank(to_tsvector('english', c.content), plainto_tsquery('english', %s)) AS lexical_score"
            select = f"""
                SELECT c.id, c."documentId", c.content, c.metadata, c."rackId", c."shardId",
                       {title} AS shard_title, {score}
                FROM document_chunks c
                {join}
            """
            searches = [(query, lexical_enabled)]
            if dense_enabled and hyde_passage:
                searches.append((hyde_passage, False))
            for alternative in query_variants[:2]:
                searches.append((alternative, lexical_enabled))

            for text, use_lexical in searches:
                vector = q_vec_str
                if dense_enabled:
                    if text != query:
                        vector = _vec_to_pg(compute_query_fingerprint(text))
                    cur.execute(
                        select + f"""
                            WHERE ({predicate}) AND c.embedding IS NOT NULL
                            ORDER BY c.embedding <=> %s::vector ASC
                            LIMIT %s
                        """,
                        (vector, *filters, vector, candidate_k),
                    )
                    rows = cur.fetchall()
                    dense_count += len(rows)
                    weights.append(RRF_DENSE_WEIGHT)
                    batches.append(rows)
                if use_lexical:
                    cur.execute(
                        select + f"""
                            WHERE to_tsvector('english', c.content) @@ plainto_tsquery('english', %s)
                              AND ({predicate})
                            ORDER BY ts_rank(to_tsvector('english', c.content),
                                             plainto_tsquery('english', %s)) DESC, c.id
                            LIMIT %s
                        """,
                        (vector if dense_enabled else text, text, *filters, text, candidate_k),
                    )
                    rows = cur.fetchall()
                    lexical_count += len(rows)
                    weights.append(RRF_LEXICAL_WEIGHT if dense_enabled else 1.0)
                    batches.append(rows)

    groups = []
    for rows in batches:
        group = []
        for row in rows:
            item = _candidate(row)
            if shard_ids or rack_ids:
                if item.shard_id not in (shard_ids or ()) and item.rack_id not in (rack_ids or ()):
                    raise AuthorizationBoundaryError("Chunk outside mounted sources")
            elif not global_search and item.shard_id not in filters[0]:
                raise AuthorizationBoundaryError("Chunk outside planned shards")
            group.append(item)
        groups.append(group)

    if retrieval_mode:
        trace.update(dense_candidates=dense_count, lexical_candidates=lexical_count)
    if not groups and not (dense_enabled and lexical_enabled):
        ranked = []
    elif len(groups) == 1:
        ranked = groups[0][:top_k]
    elif retrieval_mode is None and not query_variants and not hyde_passage and any(
        item.chunk_id is None for group in groups for item in group
    ):
        # Older projections have no stable identity for cross-branch matches.
        ranked = (groups[0] or groups[1])[:top_k]
    else:
        ranked = fuse_evidence_lists(groups, rrf_k=60, top_k=top_k, weights=weights)
        trace.update(fusion_method="rrf", dense_candidates=dense_count, lexical_candidates=lexical_count)

    results = []
    for item in ranked:
        chunk = item.model_dump(exclude={"provenance_hash", "evidence_id", "score_type"})
        if not dense_enabled:
            chunk["score_type"] = ScoreType.LEXICAL_FTS
        results.append(chunk)
    return results, trace


def _candidate(row: dict) -> Evidence:
    meta = row.get("metadata") or {}
    title = meta.get("source_url")
    if not title and row.get("shard_title"):
        title = f"Shard: {row['shard_title']}"
    if not title:
        title = meta.get("title") or (f"Rack: {row['rackId']}" if row.get("rackId") else "Local Shard")
    # A lexical hit may have a missing or zero-norm embedding (undefined cosine).
    score = float(row.get("lexical_score", row.get("dense_score")) or 0.0)
    return Evidence(
        content=row["content"],
        source_url=meta.get("source_url"),
        title_or_url=title,
        dia_level=meta.get("dia_level") or "L0",
        score=round(score, 4) if isfinite(score) else 0.0,
        rack_id=row.get("rackId"),
        shard_id=row.get("shardId"),
        document_id=row.get("documentId"),
        chunk_id=row.get("id"),
    )


synthesize_grounded_answer_detailed = vars(llm_engine).get("synthesize_grounded_answer_detailed")


def synthesize_grounded_answer(
    query: str,
    chunks: List[Dict],
    model: str = "llama3-8b",
    online: bool = False,
) -> str:
    """Generate an offline answer regardless of the legacy online flag."""
    return generate_offline_answer(query=query, chunks=chunks, selected_model=model)

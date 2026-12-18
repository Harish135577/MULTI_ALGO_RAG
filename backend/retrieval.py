from math import isfinite
from typing import Dict, List, Optional, Tuple

import llm_engine
from core.contracts import AuthorizationBoundaryError, Evidence
from core.merge import fuse_evidence_lists
from cskg import get_one_hop_neighbors
from llm_engine import generate_offline_answer
from sfe import compute_query_fingerprint


def _vec_to_pg(vec: List[float]) -> str:
    return "[" + ",".join(f"{x:.6f}" for x in vec) + "]"


def stage1_route_shards(
    cur,
    query_vec_str: str,
    top_shards: int = 2,
    min_similarity: float = 0.20,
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
        if sim >= min_similarity or not selected:
            selected.append({
                "shard_id": row["id"],
                "title": row["title"],
                "category": row["category"],
                "similarity": sim,
            })

    return selected, total_active_shards


def run_gas2_retrieval(
    conn,
    query: str,
    rack_ids: Optional[List[str]] = None,
    shard_ids: Optional[List[str]] = None,
    top_k: int = 5,
    query_vec: Optional[List[float]] = None,
    planned_shard_ids: Optional[List[str]] = None,
) -> Tuple[List[Dict], Dict]:
    """Search mounted sources or route the query to matching shards and their neighbors."""
    if query_vec is None:
        query_vec = compute_query_fingerprint(query)
    q_vec_str = _vec_to_pg(query_vec)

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
        elif planned_shard_ids is not None:
            trace["shards_searched"] = len(planned_shard_ids)
            filters = (list(planned_shard_ids),) if planned_shard_ids else ()
        else:
            primary_shards, total_shards = stage1_route_shards(cur, q_vec_str, top_shards=2)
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

        dense, lexical = [], []
        if filters:
            candidate_k = max(top_k * 4, 20)
            select = f"""
                SELECT c.id, c."documentId", c.content, c.metadata, c."rackId", c."shardId",
                       {title} AS shard_title, 1 - (c.embedding <=> %s::vector) AS dense_score
                FROM document_chunks c
                {join}
            """
            cur.execute(
                select + f"""
                    WHERE ({predicate}) AND c.embedding IS NOT NULL
                    ORDER BY c.embedding <=> %s::vector ASC
                    LIMIT %s
                """,
                (q_vec_str, *filters, q_vec_str, candidate_k),
            )
            dense = cur.fetchall()
            cur.execute(
                select + f"""
                    WHERE to_tsvector('english', c.content) @@ plainto_tsquery('english', %s)
                      AND ({predicate})
                    ORDER BY ts_rank(to_tsvector('english', c.content),
                                     plainto_tsquery('english', %s)) DESC, c.id
                    LIMIT %s
                """,
                (q_vec_str, query, *filters, query, candidate_k),
            )
            lexical = cur.fetchall()

    groups = []
    for rows in (dense, lexical):
        group = []
        for row in rows:
            item = _candidate(row)
            if shard_ids or rack_ids:
                if item.shard_id not in (shard_ids or ()) and item.rack_id not in (rack_ids or ()):
                    raise AuthorizationBoundaryError("Chunk outside mounted sources")
            elif item.shard_id not in filters[0]:
                raise AuthorizationBoundaryError("Chunk outside planned shards")
            group.append(item)
        groups.append(group)

    # Older projections without chunk IDs cannot safely identify cross-branch matches.
    if any(item.chunk_id is None for group in groups for item in group):
        ranked = (groups[0] or groups[1])[:top_k]
    else:
        ranked = fuse_evidence_lists(groups, rrf_k=60, top_k=top_k)
        trace.update(fusion_method="rrf", dense_candidates=len(dense), lexical_candidates=len(lexical))

    results = []
    for item in ranked:
        results.append(item.model_dump(exclude={"provenance_hash", "evidence_id", "score_type"}))
    return results, trace


def _candidate(row: dict) -> Evidence:
    meta = row.get("metadata") or {}
    title = meta.get("source_url")
    if not title and row.get("shard_title"):
        title = f"Shard: {row['shard_title']}"
    if not title:
        title = meta.get("title") or (f"Rack: {row['rackId']}" if row.get("rackId") else "Local Shard")
    # A lexical hit may have a missing or zero-norm embedding (undefined cosine).
    cosine = float(row.get("dense_score") or 0.0)
    return Evidence(
        content=row["content"],
        source_url=meta.get("source_url"),
        title_or_url=title,
        dia_level=meta.get("dia_level") or "L0",
        score=round(cosine, 4) if isfinite(cosine) else 0.0,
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

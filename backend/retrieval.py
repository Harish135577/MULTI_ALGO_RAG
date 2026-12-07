from typing import Dict, List, Optional, Tuple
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
    """
    Stage 1 (Shard Routing):
    Maps the query fingerprint directly to the top relevant semantic shard(s).
    """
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
        if sim >= min_similarity or len(selected) == 0:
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
) -> Tuple[List[Dict], Dict]:
    """
    GAS²-RAG Retrieval Engine:
      - If specific `shard_ids` and/or `rack_ids` are mounted by the user,
        strictly restricts search to those mounted sources.
      - If nothing is manually locked, executes full 3-stage GAS²-RAG:
          Stage 1: Shard Routing (Query Fingerprint -> Top Shards)
          Stage 2: CSKG Graph Traversal (Maximum Cross-Shard Jump = 1)
          Stage 3: Targeted Local Hybrid Search inside selected shards only
    """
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

    with conn.cursor() as cur:
        if shard_ids and rack_ids:
            trace["mode"] = "MOUNTED_SHARDS_AND_RACKS"
            sql = """
                SELECT
                    c.id,
                    c.content,
                    c.metadata,
                    c."rackId",
                    c."shardId",
                    s.title AS shard_title,
                    (1 - (c.embedding <=> %s::vector)) AS dense_score,
                    COALESCE(ts_rank(to_tsvector('english', c.content), plainto_tsquery('english', %s)), 0.0) AS lex_score
                FROM document_chunks c
                LEFT JOIN knowledge_shards s ON s.id = c."shardId"
                WHERE c."shardId" = ANY(%s) OR c."rackId" = ANY(%s)
                ORDER BY (0.75 * (1 - (c.embedding <=> %s::vector)) + 0.25 * COALESCE(ts_rank(to_tsvector('english', c.content), plainto_tsquery('english', %s)), 0.0)) DESC
                LIMIT %s;
            """
            cur.execute(sql, (q_vec_str, query, shard_ids, rack_ids, q_vec_str, query, top_k))
            rows = cur.fetchall()

        elif shard_ids:
            trace["mode"] = "MOUNTED_SHARDS"
            trace["shards_searched"] = len(shard_ids)
            sql = """
                SELECT
                    c.id,
                    c.content,
                    c.metadata,
                    c."rackId",
                    c."shardId",
                    s.title AS shard_title,
                    (1 - (c.embedding <=> %s::vector)) AS dense_score,
                    COALESCE(ts_rank(to_tsvector('english', c.content), plainto_tsquery('english', %s)), 0.0) AS lex_score
                FROM document_chunks c
                LEFT JOIN knowledge_shards s ON s.id = c."shardId"
                WHERE c."shardId" = ANY(%s)
                ORDER BY (0.75 * (1 - (c.embedding <=> %s::vector)) + 0.25 * COALESCE(ts_rank(to_tsvector('english', c.content), plainto_tsquery('english', %s)), 0.0)) DESC
                LIMIT %s;
            """
            cur.execute(sql, (q_vec_str, query, shard_ids, q_vec_str, query, top_k))
            rows = cur.fetchall()

        elif rack_ids:
            trace["mode"] = "SCRAPING_RACKS"
            sql = """
                SELECT
                    c.id,
                    c.content,
                    c.metadata,
                    c."rackId",
                    c."shardId",
                    NULL AS shard_title,
                    (1 - (c.embedding <=> %s::vector)) AS dense_score,
                    COALESCE(ts_rank(to_tsvector('english', c.content), plainto_tsquery('english', %s)), 0.0) AS lex_score
                FROM document_chunks c
                WHERE c."rackId" = ANY(%s)
                ORDER BY (0.75 * (1 - (c.embedding <=> %s::vector)) + 0.25 * COALESCE(ts_rank(to_tsvector('english', c.content), plainto_tsquery('english', %s)), 0.0)) DESC
                LIMIT %s;
            """
            cur.execute(sql, (q_vec_str, query, rack_ids, q_vec_str, query, top_k))
            rows = cur.fetchall()

        else:
            # Unmounted global query: Full GAS²-RAG 3-Stage Cascading Retrieval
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

            if target_shard_ids:
                sql = """
                    SELECT
                        c.id,
                        c.content,
                        c.metadata,
                        c."rackId",
                        c."shardId",
                        s.title AS shard_title,
                        (1 - (c.embedding <=> %s::vector)) AS dense_score,
                        COALESCE(ts_rank(to_tsvector('english', c.content), plainto_tsquery('english', %s)), 0.0) AS lex_score
                    FROM document_chunks c
                    LEFT JOIN knowledge_shards s ON s.id = c."shardId"
                    WHERE c."shardId" = ANY(%s)
                    ORDER BY (0.75 * (1 - (c.embedding <=> %s::vector)) + 0.25 * COALESCE(ts_rank(to_tsvector('english', c.content), plainto_tsquery('english', %s)), 0.0)) DESC
                    LIMIT %s;
                """
                cur.execute(sql, (q_vec_str, query, target_shard_ids, q_vec_str, query, top_k))
                rows = cur.fetchall()
            else:
                rows = []

    results = []
    for r in rows:
        meta = r.get("metadata") or {}
        if meta.get("source_url"):
            source_label = meta["source_url"]
        elif r.get("shard_title"):
            source_label = f"Shard: {r['shard_title']}"
        elif meta.get("title"):
            source_label = meta["title"]
        elif r.get("rackId"):
            source_label = f"Rack: {r['rackId']}"
        else:
            source_label = "Local Shard"

        results.append({
            "content": r["content"],
            "source_url": meta.get("source_url"),
            "title_or_url": source_label,
            "dia_level": meta.get("dia_level", "L0"),
            "score": round(float(r.get("dense_score") or 0.0), 4),
        })

    return results, trace


def retrieve_relevant_chunks(
    conn,
    query: str,
    rack_ids: Optional[List[str]] = None,
    shard_ids: Optional[List[str]] = None,
    top_k: int = 5,
) -> List[Dict]:
    """Backward-compatible helper returning only the retrieved chunks."""
    chunks, _ = run_gas2_retrieval(
        conn=conn,
        query=query,
        rack_ids=rack_ids,
        shard_ids=shard_ids,
        top_k=top_k,
    )
    return chunks


def synthesize_grounded_answer(
    query: str,
    chunks: List[Dict],
    model: str = "llama3-8b",
    online: bool = False,
) -> str:
    """Generates a grounded answer using local Ollama (offline mode)."""
    return generate_offline_answer(query=query, chunks=chunks, selected_model=model)
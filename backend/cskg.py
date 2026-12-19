from collections import Counter
from typing import Dict, List, Set
import numpy as np

from router import parse_pg_vector
from sfe import extract_entities

# Graph Edge Thresholds (Lightweight & Fully Offline — No LLM Required)
MIN_CENTROID_SIM_FOR_EDGE = 0.45
MIN_EDGE_WEIGHT_FOR_HOP = 0.35


def ensure_cskg_tables(cur) -> None:
    """Creates the CSKG tables automatically if they do not exist yet."""
    cur.execute(
        '''
        CREATE TABLE IF NOT EXISTS shard_entities (
            "shardId" TEXT NOT NULL REFERENCES knowledge_shards(id) ON DELETE CASCADE,
            entity TEXT NOT NULL,
            frequency INTEGER NOT NULL DEFAULT 1,
            PRIMARY KEY ("shardId", entity)
        );
        '''
    )
    cur.execute(
        '''
        CREATE TABLE IF NOT EXISTS shard_edges (
            "sourceShardId" TEXT NOT NULL REFERENCES knowledge_shards(id) ON DELETE CASCADE,
            "targetShardId" TEXT NOT NULL REFERENCES knowledge_shards(id) ON DELETE CASCADE,
            relation_type TEXT NOT NULL,
            weight DOUBLE PRECISION NOT NULL,
            shared_entities TEXT NOT NULL DEFAULT '',
            updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            PRIMARY KEY ("sourceShardId", "targetShardId")
        );
        '''
    )


def register_shard_entities(cur, shard_id: str, entities: List[str]) -> None:
    """Stores extracted document entities against their assigned shard."""
    if not entities:
        return

    ensure_cskg_tables(cur)
    cleaned_entities = []
    for item in entities:
        normalized = item.strip()
        if len(normalized) >= 2:
            cleaned_entities.append(normalized)

    for entity in cleaned_entities:
        cur.execute(
            '''
            INSERT INTO shard_entities ("shardId", entity, frequency)
            VALUES (%s, %s, 1)
            ON CONFLICT ("shardId", entity)
            DO UPDATE SET frequency = shard_entities.frequency + 1;
            ''',
            (shard_id, entity),
        )


def rebuild_shard_entities(cur, shard_id: str) -> None:
    # New documents retain their original fingerprint entities on chunk zero.
    cur.execute(
        '''SELECT c.metadata->'entities' AS entities,
                  CASE WHEN c.metadata->'entities' IS NULL THEN (
                      SELECT left(string_agg(part.content, ' ' ORDER BY part."chunkIndex"), 15000)
                      FROM document_chunks part WHERE part."documentId" = c."documentId"
                  ) END AS legacy_text
           FROM document_chunks c
           JOIN documents d ON d.id = c."documentId"
           WHERE c."shardId" = %s AND c."chunkIndex" = 0 AND d."routingStatus" IS DISTINCT FROM 'NEEDS_REVIEW' ''',
        (shard_id,),
    )
    frequencies = Counter()
    for row in cur.fetchall():
        entities = row["entities"]
        if entities is None:
            entities = extract_entities(row["legacy_text"] or "")
        frequencies.update(set(entities))

    cur.execute('DELETE FROM shard_entities WHERE "shardId" = %s', (shard_id,))
    if frequencies:
        cur.executemany(
            'INSERT INTO shard_entities ("shardId", entity, frequency) VALUES (%s, %s, %s)',
            [(shard_id, entity, count) for entity, count in frequencies.items()],
        )


def prune_edges(cur, shard_id, neighbors):
    cur.execute(
        '''DELETE FROM shard_edges
           WHERE ("sourceShardId" = %s AND NOT ("targetShardId" = ANY(%s)))
              OR ("targetShardId" = %s AND NOT ("sourceShardId" = ANY(%s)))''',
        (shard_id, neighbors, shard_id, neighbors),
    )


def _cosine_similarity(vec_a: np.ndarray, vec_b: np.ndarray) -> float:
    denom = float(np.linalg.norm(vec_a) * np.linalg.norm(vec_b))
    if denom <= 1e-12:
        return 0.0
    return float(np.dot(vec_a, vec_b) / denom)


def _get_shard_entity_map(cur) -> Dict[str, Set[str]]:
    """Loads lowercase entity sets grouped by shard_id."""
    cur.execute('SELECT "shardId" AS shard_id, entity FROM shard_entities;')
    entity_map: Dict[str, Set[str]] = {}
    for row in cur.fetchall():
        sid = row["shard_id"]
        if sid not in entity_map:
            entity_map[sid] = set()
        entity_map[sid].add(row["entity"].lower())
    return entity_map


def update_cskg_edges_for_shard(cur, shard_id: str) -> List[Dict]:
    """
    Recomputes lightweight semantic + entity bridges between `shard_id`
    and all other unlocked shards in the system.
    """
    ensure_cskg_tables(cur)

    cur.execute(
        '''
        SELECT id, title, centroid::text AS centroid_text
        FROM knowledge_shards
        WHERE "isEncrypted" = false AND centroid IS NOT NULL;
        '''
    )
    shards = cur.fetchall()
    shard_lookup = {s["id"]: s for s in shards}

    if shard_id not in shard_lookup:
        prune_edges(cur, shard_id, [])
        return []

    target_shard = shard_lookup[shard_id]
    target_vec = parse_pg_vector(target_shard["centroid_text"])

    entity_map = _get_shard_entity_map(cur)
    target_entities = entity_map.get(shard_id, set())

    created_edges = []

    for other_id, other_shard in shard_lookup.items():
        if other_id == shard_id:
            continue

        other_vec = parse_pg_vector(other_shard["centroid_text"])
        centroid_sim = max(0.0, _cosine_similarity(target_vec, other_vec))

        other_entities = entity_map.get(other_id, set())
        overlap = sorted(target_entities.intersection(other_entities))

        # Only build a graph bridge if shards share entities OR strong semantic similarity
        if not overlap and centroid_sim < MIN_CENTROID_SIM_FOR_EDGE:
            continue

        entity_score = min(1.0, len(overlap) / 5.0)
        weight = round(0.60 * centroid_sim + 0.40 * entity_score, 4)

        if len(overlap) >= 2:
            relation_type = "SHARED_ENTITY"
        elif centroid_sim >= 0.60:
            relation_type = "SEMANTIC_BRIDGE"
        else:
            relation_type = "RELATED_CONTEXT"

        shared_str = ", ".join(overlap[:8])

        # Store symmetric bridge (A <-> B) so 1-hop traversal works from either shard
        for src, dst in sorted([(shard_id, other_id), (other_id, shard_id)]):
            cur.execute(
                '''
                INSERT INTO shard_edges
                ("sourceShardId", "targetShardId", relation_type, weight, shared_entities, updated_at)
                VALUES (%s, %s, %s, %s, %s, NOW())
                ON CONFLICT ("sourceShardId", "targetShardId")
                DO UPDATE SET
                    relation_type = EXCLUDED.relation_type,
                    weight = EXCLUDED.weight,
                    shared_entities = EXCLUDED.shared_entities,
                    updated_at = NOW();
                ''',
                (src, dst, relation_type, weight, shared_str),
            )

        created_edges.append({
            "target_shard_id": other_id,
            "target_title": other_shard["title"],
            "relation_type": relation_type,
            "weight": weight,
            "shared_entities": overlap[:8],
        })

    prune_edges(cur, shard_id, [edge["target_shard_id"] for edge in created_edges])
    return created_edges


def get_one_hop_neighbors(
    cur,
    seed_shard_ids: List[str],
    max_neighbors: int = 2,
    min_weight: float = MIN_EDGE_WEIGHT_FOR_HOP,
) -> List[Dict]:
    """
    Stage 2 of GAS²-RAG:
    Expands context strictly within Maximum Cross-Shard Jump = 1.
    """
    if not seed_shard_ids:
        return []

    # Check safely in case CSKG tables have not been initialized yet
    cur.execute("SELECT to_regclass('public.shard_edges') AS tbl;")
    if not cur.fetchone().get("tbl"):
        return []

    cur.execute(
        '''
        SELECT
            e."sourceShardId" AS source_shard_id,
            e."targetShardId" AS target_shard_id,
            s.title AS target_title,
            e.relation_type,
            e.weight,
            e.shared_entities
        FROM shard_edges e
        JOIN knowledge_shards s ON s.id = e."targetShardId"
        WHERE e."sourceShardId" = ANY(%s)
          AND NOT (e."targetShardId" = ANY(%s))
          AND s."isEncrypted" = false
          AND e.weight >= %s
        ORDER BY e.weight DESC
        LIMIT 20;
        ''',
        (seed_shard_ids, seed_shard_ids, min_weight),
    )
    rows = cur.fetchall()

    # Keep highest-weight unique 1-hop neighbors up to max_neighbors
    neighbors: List[Dict] = []
    seen_targets = set()
    for row in rows:
        tid = row["target_shard_id"]
        if tid in seen_targets:
            continue
        seen_targets.add(tid)
        neighbors.append({
            "shard_id": tid,
            "title": row["target_title"],
            "via_shard_id": row["source_shard_id"],
            "relation_type": row["relation_type"],
            "weight": round(float(row["weight"]), 4),
            "shared_entities": row["shared_entities"],
        })
        if len(neighbors) >= max_neighbors:
            break

    return neighbors


def get_full_cskg(cur) -> Dict:
    """Returns all shard nodes and cross-shard edges for inspection or UI display."""
    ensure_cskg_tables(cur)

    cur.execute(
        '''
        SELECT id, title, category, "docCount"
        FROM knowledge_shards
        WHERE "isEncrypted" = false
        ORDER BY "createdAt" DESC;
        '''
    )
    nodes = cur.fetchall()

    cur.execute(
        '''
        SELECT
            e."sourceShardId" AS source_shard_id,
            s1.title AS source_title,
            e."targetShardId" AS target_shard_id,
            s2.title AS target_title,
            e.relation_type,
            e.weight,
            e.shared_entities,
            e.updated_at
        FROM shard_edges e
        JOIN knowledge_shards s1 ON s1.id = e."sourceShardId"
        JOIN knowledge_shards s2 ON s2.id = e."targetShardId"
        WHERE e."sourceShardId" < e."targetShardId"
        ORDER BY e.weight DESC;
        '''
    )
    edges = cur.fetchall()

    return {
        "node_count": len(nodes),
        "edge_count": len(edges),
        "nodes": nodes,
        "edges": edges,
    }
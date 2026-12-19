import uuid
from datetime import datetime
from typing import Dict, List, Optional, Tuple
import numpy as np

from router import (
    add_to_resultant, compute_resultant_cohesion, compute_welford_from_similarities,
    format_storage_size, generate_shard_centroid_from_text, infer_topic_label,
    normalize_resultant, parse_pg_vector, update_welford,
)

# Self-Evolving Shard Split Configuration
SPLIT_MIN_DOCS = 6               # Minimum documents in a shard before checking for split
MIN_CLUSTER_SIZE = 2             # Minimum documents required in each child shard
SPLIT_COHESION_THRESHOLD = 0.68  # If avg similarity to centroid drops below this, try splitting
MAX_CHILD_SIMILARITY = 0.80      # Hysteresis guard: child centroids must be clearly distinct (< 0.88 merge threshold)


def vec_to_pg(vec: List[float]) -> str:
    return "[" + ",".join(map(str, vec)) + "]"


def normalize_vector(vec: np.ndarray) -> np.ndarray:
    norm = float(np.linalg.norm(vec))
    if norm > 1e-12:
        return vec / norm
    return vec


def run_spherical_two_means(
    vectors: List[np.ndarray], max_iters: int = 15
) -> Tuple[List[int], np.ndarray, np.ndarray]:
    """Initialize by two farthest-point passes over unit vectors."""
    n = len(vectors)
    matrix = np.asarray(vectors)
    norms = np.linalg.norm(matrix, axis=1, keepdims=True)
    matrix = matrix / np.maximum(norms, 1e-12)
    direction = normalize_vector(matrix.mean(axis=0))
    seed_a = int(np.argmin(matrix @ direction))
    seed_b = int(np.argmin(matrix @ matrix[seed_a]))

    c0 = matrix[seed_a].copy()
    c1 = matrix[seed_b].copy()
    labels = [0] * n

    for _ in range(max_iters):
        new_labels = []
        for idx in range(n):
            sim0 = float(np.dot(matrix[idx], c0))
            sim1 = float(np.dot(matrix[idx], c1))
            new_labels.append(0 if sim0 >= sim1 else 1)

        if new_labels == labels:
            break
        labels = new_labels

        group0 = [matrix[i] for i, lbl in enumerate(labels) if lbl == 0]
        group1 = [matrix[i] for i, lbl in enumerate(labels) if lbl == 1]

        if group0:
            c0 = normalize_vector(np.mean(group0, axis=0))
        if group1:
            c1 = normalize_vector(np.mean(group1, axis=0))

    return labels, c0, c1


def load_members(cur, shard_id):
    cur.execute(
        '''SELECT id, filename, "fileSize", "routingStatus", "docVector"::text AS vector_text
           FROM documents WHERE "shardId" = %s ORDER BY "createdAt", id''',
        (shard_id,),
    )
    docs = cur.fetchall()
    for doc in docs:
        if doc.get("routingStatus") == "NEEDS_REVIEW":
            doc["vector"] = None
            continue
        if doc["vector_text"]:
            doc["vector"] = parse_pg_vector(doc["vector_text"])
            continue

        cur.execute(
            '''SELECT avg(embedding)::text AS average FROM document_chunks
               WHERE "documentId" = %s''',
            (doc["id"],),
        )
        average = cur.fetchone()["average"]
        doc["vector"] = None
        if average:
            vector = normalize_resultant(parse_pg_vector(average))
            if vector.any():
                doc["vector"] = vector
                cur.execute(
                    'UPDATE documents SET "docVector" = %s::vector WHERE id = %s',
                    (vec_to_pg(vector), doc["id"]),
                )
    return docs


def member_state(vectors):
    """Sum members directly so merged shards recover R_a + R_b without cached rounding."""
    resultant = np.sum(vectors, axis=0, dtype=np.float64)
    centroid = normalize_resultant(resultant)
    similarities = np.dot(vectors, centroid)
    return resultant, centroid, compute_welford_from_similarities(similarities)


def save_state(cur, shard_id, count, size, resultant, centroid, stats, now):
    cur.execute(
        '''UPDATE knowledge_shards
           SET "docCount" = %s, "storageSize" = %s, "resultant" = %s::vector,
               centroid = %s::vector, "simCount" = %s, "simMean" = %s, "simM2" = %s,
               "updatedAt" = %s, "syncStatus" = 'Synced'
           WHERE id = %s''',
        (count, format_storage_size(size) if size else "0 MB",
         vec_to_pg(resultant) if resultant is not None else None,
         vec_to_pg(centroid), *stats, now, shard_id),
    )


def reconcile_shard(cur, shard_id, now, docs=None):
    if docs is None:
        docs = load_members(cur, shard_id)
    accepted = [doc for doc in docs if doc.get("routingStatus") != "NEEDS_REVIEW"]
    vectors = [doc["vector"] for doc in accepted if doc["vector"] is not None]
    if vectors:
        resultant, centroid, stats = member_state(vectors)
        if len(vectors) == 1:
            stats = (0, 0.0, 0.0)
    else:
        cur.execute("SELECT title, category FROM knowledge_shards WHERE id = %s", (shard_id,))
        shard = cur.fetchone()
        centroid = generate_shard_centroid_from_text(f"{shard['title']} - {shard['category']}")
        resultant = np.zeros(384)
        stats = (0, 0.0, 0.0)

    # A partial sum cannot safely drive the constant-time cohesion gate.
    if len(vectors) != len(accepted):
        resultant = None
    size = sum(doc["fileSize"] for doc in docs)
    save_state(cur, shard_id, len(docs), size, resultant, centroid, stats, now)
    return np.asarray(centroid)


def record_addition(cur, shard_id, vector, now, *, review: bool = False):
    cur.execute(
        '''SELECT "resultant"::text AS total, "docCount", "simCount", "simMean", "simM2",
                  (SELECT sum("fileSize") FROM documents WHERE "shardId" = s.id) AS bytes
           FROM knowledge_shards s WHERE id = %s''',
        (shard_id,),
    )
    shard = cur.fetchone()
    if review:
        cur.execute(
            '''UPDATE knowledge_shards SET "docCount" = "docCount" + 1,
               "storageSize" = %s, "updatedAt" = %s WHERE id = %s''',
            (format_storage_size(shard["bytes"]), now, shard_id),
        )
        return
    if not shard["total"] or vector is None:
        reconcile_shard(cur, shard_id, now)
        return

    previous = parse_pg_vector(shard["total"])
    stats = (shard["simCount"], shard["simMean"], shard["simM2"])
    # Online samples measure admission against the pre-insert prototype.
    if shard["docCount"] and previous.any():
        similarity = float(np.dot(vector, normalize_resultant(previous)))
        stats = update_welford(*stats, similarity)
    total = add_to_resultant(previous, vector)
    save_state(cur, shard_id, shard["docCount"] + 1, shard["bytes"], total,
               normalize_resultant(total), stats, now)


def maybe_split_shard(cur, shard_id: str, now: datetime) -> Optional[Dict]:
    cur.execute(
        '''SELECT title, "docCount", "isEncrypted", "resultant"::text AS total
           FROM knowledge_shards WHERE id = %s''',
        (shard_id,),
    )
    shard = cur.fetchone()
    if not shard or shard["isEncrypted"] or shard["docCount"] < SPLIT_MIN_DOCS:
        return None

    if shard["total"]:
        cohesion = compute_resultant_cohesion(parse_pg_vector(shard["total"]), shard["docCount"])
        if cohesion >= SPLIT_COHESION_THRESHOLD:
            return None

    doc_records = load_members(cur, shard_id)
    pending = [doc for doc in doc_records if doc.get("routingStatus") == "NEEDS_REVIEW"]
    doc_records = [doc for doc in doc_records if doc.get("routingStatus") != "NEEDS_REVIEW"]
    if len(doc_records) < SPLIT_MIN_DOCS:
        return None
    doc_vectors = [doc["vector"] for doc in doc_records]
    if any(vector is None for vector in doc_vectors):
        return None
    if not shard["total"]:
        reconcile_shard(cur, shard_id, now, doc_records + pending)
    if not shard["total"] or pending:
        total = np.sum(doc_vectors, axis=0, dtype=np.float64)
        if compute_resultant_cohesion(total, len(doc_vectors)) >= SPLIT_COHESION_THRESHOLD:
            return None

    labels, c0, c1 = run_spherical_two_means(doc_vectors)
    cluster0_docs = [doc_records[i] for i, lbl in enumerate(labels) if lbl == 0]
    cluster1_docs = [doc_records[i] for i, lbl in enumerate(labels) if lbl == 1]

    if len(cluster0_docs) < MIN_CLUSTER_SIZE or len(cluster1_docs) < MIN_CLUSTER_SIZE:
        return None

    # Hysteresis check: ensure the two child shards are genuinely different topics
    child_similarity = float(np.dot(c0, c1))
    if child_similarity >= MAX_CHILD_SIMILARITY:
        return None

    # Keep larger cluster in the original shard, move smaller cluster to a newly evolved shard
    if len(cluster1_docs) > len(cluster0_docs):
        keep_docs, move_docs = cluster1_docs, cluster0_docs
    else:
        keep_docs, move_docs = cluster0_docs, cluster1_docs

    combined_filenames = " ".join(d["filename"] for d in move_docs[:3])
    samples = []
    for doc in move_docs[:3]:
        cur.execute(
            'SELECT content FROM document_chunks WHERE "documentId" = %s ORDER BY "chunkIndex" LIMIT 3',
            (doc["id"],),
        )
        samples.extend(row["content"] for row in cur.fetchall())
    combined_text = " ".join(samples)
    new_title, new_category = infer_topic_label(combined_filenames, combined_text)
    if new_title.lower() == shard["title"].lower():
        new_title = f"{shard['title']} — Sub-Topic"

    new_shard_id = str(uuid.uuid4())
    move_ids = [d["id"] for d in move_docs]

    cur.execute(
        '''INSERT INTO knowledge_shards (id, title, category, "createdAt", "updatedAt")
           VALUES (%s, %s, %s, %s, %s)''',
        (new_shard_id, new_title, new_category, now, now),
    )
    cur.execute(
        'UPDATE documents SET "shardId" = %s WHERE id = ANY(%s);',
        (new_shard_id, move_ids),
    )
    cur.execute(
        'UPDATE document_chunks SET "shardId" = %s WHERE "documentId" = ANY(%s);',
        (new_shard_id, move_ids),
    )

    reconcile_shard(cur, shard_id, now, keep_docs + pending)
    reconcile_shard(cur, new_shard_id, now, move_docs)

    return {
        "evolved": True,
        "parent_shard": shard["title"],
        "new_shard_id": new_shard_id,
        "new_shard_title": new_title,
        "moved_docs": len(move_docs),
        "remaining_docs": len(keep_docs),
        "child_centroid_similarity": round(child_similarity, 4),
    }

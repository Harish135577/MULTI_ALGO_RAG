import uuid
from datetime import datetime
from typing import Dict, List, Optional, Tuple
import numpy as np

from router import format_storage_size, infer_topic_label, parse_pg_vector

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
    """
    Deterministic Spherical 2-Means clustering.
    Picks the two most semantically distant documents as initial seeds,
    then partitions documents into two cohesive clusters (0 and 1).
    """
    n = len(vectors)
    matrix = np.vstack([normalize_vector(v) for v in vectors])

    # Find the pair of documents with the lowest cosine similarity as initial seeds
    sim_matrix = matrix @ matrix.T
    min_sim = 2.0
    seed_a, seed_b = 0, 1
    for i in range(n):
        for j in range(i + 1, n):
            if sim_matrix[i, j] < min_sim:
                min_sim = float(sim_matrix[i, j])
                seed_a, seed_b = i, j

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


def maybe_split_shard(cur, shard_id: str, now: datetime) -> Optional[Dict]:
    """
    Checks whether a shard has grown semantically broad enough to evolve.
    If triggered, automatically splits it into two cohesive sub-shards and
    migrates documents, chunks, and updated centroids cleanly.
    """
    cur.execute(
        '''
        SELECT id, title, category, "docCount", "isEncrypted", centroid::text AS centroid_text
        FROM knowledge_shards
        WHERE id = %s;
        ''',
        (shard_id,),
    )
    shard = cur.fetchone()
    if not shard or shard["isEncrypted"]:
        return None
    if (shard["docCount"] or 0) < SPLIT_MIN_DOCS:
        return None

    # Fetch documents in this shard
    cur.execute(
        '''
        SELECT id, filename, "fileSize"
        FROM documents
        WHERE "shardId" = %s
        ORDER BY "createdAt" ASC;
        ''',
        (shard_id,),
    )
    docs = cur.fetchall()
    if len(docs) < SPLIT_MIN_DOCS:
        return None

    # Compute a representative vector and sample text for each document from its chunks
    doc_vectors: List[np.ndarray] = []
    doc_records: List[Dict] = []

    for doc in docs:
        cur.execute(
            '''
            SELECT content, embedding::text AS emb_text
            FROM document_chunks
            WHERE "documentId" = %s
            ORDER BY "chunkIndex" ASC
            LIMIT 8;
            ''',
            (doc["id"],),
        )
        chunks = cur.fetchall()
        if not chunks:
            continue

        chunk_vecs = [parse_pg_vector(c["emb_text"]) for c in chunks if c.get("emb_text")]
        if not chunk_vecs:
            continue

        mean_vec = normalize_vector(np.mean(chunk_vecs, axis=0))
        sample_text = " ".join(c["content"] for c in chunks[:3])

        doc_vectors.append(mean_vec)
        doc_records.append({
            "id": doc["id"],
            "filename": doc["filename"],
            "fileSize": doc["fileSize"] or 0,
            "sample_text": sample_text,
        })

    if len(doc_records) < SPLIT_MIN_DOCS:
        return None

    # Measure current semantic cohesion against shard centroid
    shard_centroid = (
        normalize_vector(parse_pg_vector(shard["centroid_text"]))
        if shard.get("centroid_text")
        else normalize_vector(np.mean(doc_vectors, axis=0))
    )
    similarities = [float(np.dot(v, shard_centroid)) for v in doc_vectors]
    avg_cohesion = sum(similarities) / len(similarities)

    if avg_cohesion >= SPLIT_COHESION_THRESHOLD:
        return None

    # Run Spherical 2-Means to propose two child shards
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
        keep_centroid, move_centroid = c1, c0
    else:
        keep_docs, move_docs = cluster0_docs, cluster1_docs
        keep_centroid, move_centroid = c0, c1

    # Infer a clean topic label for the newly emerged shard
    combined_filenames = " ".join(d["filename"] for d in move_docs[:3])
    combined_text = " ".join(d["sample_text"] for d in move_docs[:3])
    new_title, new_category = infer_topic_label(combined_filenames, combined_text)
    if new_title.lower() == shard["title"].lower():
        new_title = f"{shard['title']} — Sub-Topic"

    new_shard_id = str(uuid.uuid4())
    move_ids = [d["id"] for d in move_docs]

    move_bytes = sum(d["fileSize"] for d in move_docs)
    keep_bytes = sum(d["fileSize"] for d in keep_docs)
    move_size_str = "0 MB" if move_bytes == 0 else format_storage_size(move_bytes)
    keep_size_str = "0 MB" if keep_bytes == 0 else format_storage_size(keep_bytes)

    # 1. Create the newly emerged shard
    cur.execute(
        '''
        INSERT INTO knowledge_shards
        (id, title, category, "docCount", "storageSize", "syncStatus", "isEncrypted", centroid, "simCount", "simMean", "simM2", "createdAt", "updatedAt")
        VALUES (%s, %s, %s, %s, %s, 'Synced', false, %s::vector, %s, 0.85, 0.0, %s, %s);
        ''',
        (
            new_shard_id,
            new_title,
            new_category,
            len(move_docs),
            move_size_str,
            vec_to_pg(move_centroid.tolist()),
            len(move_docs),
            now,
            now,
        ),
    )

    # 2. Migrate documents and their chunks to the new shard
    cur.execute(
        'UPDATE documents SET "shardId" = %s WHERE id = ANY(%s);',
        (new_shard_id, move_ids),
    )
    cur.execute(
        'UPDATE document_chunks SET "shardId" = %s WHERE "documentId" = ANY(%s);',
        (new_shard_id, move_ids),
    )

    # 3. Update the original shard's centroid, document count, and storage size
    cur.execute(
        '''
        UPDATE knowledge_shards
        SET "docCount" = %s, "storageSize" = %s, centroid = %s::vector, "updatedAt" = %s
        WHERE id = %s;
        ''',
        (
            len(keep_docs),
            keep_size_str,
            vec_to_pg(keep_centroid.tolist()),
            now,
            shard_id,
        ),
    )

    return {
        "evolved": True,
        "parent_shard": shard["title"],
        "new_shard_id": new_shard_id,
        "new_shard_title": new_title,
        "moved_docs": len(move_docs),
        "remaining_docs": len(keep_docs),
        "child_centroid_similarity": round(child_similarity, 4),
    }
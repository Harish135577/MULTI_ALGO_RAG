import hashlib
import math
import re
from collections import Counter

import numpy as np


TAU_0 = 0.42
TAU_MIN = 0.35
TAU_MAX = 0.78
N_WARMUP = 5
LAMBDA_STD = 1.5
HIGH_CONFIDENCE = 0.72
MERGE_THRESHOLD = 0.88

STOPWORDS = {
    "the", "and", "for", "that", "with", "this", "from", "are", "was", "were",
    "have", "has", "had", "not", "but", "what", "all", "can", "your", "will",
    "one", "our", "out", "into", "about", "which", "when", "there", "their",
    "they", "them", "been", "being", "also", "more", "than", "then",
    "document", "page", "file", "pdf", "section", "table", "figure"
}


def compute_file_hash(file_bytes: bytes) -> str:
    return hashlib.sha256(file_bytes).hexdigest()


def format_storage_size(total_bytes: int) -> str:
    if total_bytes < 1024 * 1024:
        return f"{max(1, round(total_bytes / 1024))} KB"
    return f"{total_bytes / (1024 * 1024):.2f} MB"


def parse_pg_vector(vec_str: str) -> np.ndarray:
    cleaned = vec_str.strip().lstrip("[").rstrip("]")
    return np.fromstring(cleaned, sep=",", dtype=np.float32)


def _keywords(text: str) -> list[str]:
    keywords = []
    for word in re.findall(r"[a-zA-Z]{4,}", text):
        token = word.lower()
        if token not in STOPWORDS:
            keywords.append(token)
    return keywords


def build_semantic_fingerprint(filename: str, raw_text: str) -> str:
    """Combine the title, opening, highest-scoring middle sentences, and ending."""
    clean_name = re.sub(r"[_\-\.]+", " ", filename.rsplit(".", 1)[0])
    words = raw_text.split()
    if len(words) <= 450:
        return f"Title: {clean_name}\n{raw_text}"

    head = " ".join(words[:200])
    tail = " ".join(words[-100:])
    middle_text = " ".join(words[200:-100])

    frequencies = Counter(_keywords(middle_text))
    scored = []
    for sentence in re.split(r"(?<=[.!?])\s+", middle_text):
        if len(sentence.split()) < 5:
            continue
        sentence = sentence.strip()
        tokens = _keywords(sentence)
        score = sum(frequencies[token] for token in tokens) / max(1, len(tokens))
        scored.append((score, sentence))

    scored.sort(key=lambda pair: pair[0], reverse=True)
    salient_words = []
    for _, sentence in scored:
        salient_words.extend(sentence.split())
        if len(salient_words) >= 150:
            break
    salient = " ".join(salient_words[:150])

    return f"Title: {clean_name}\n{head}\n{salient}\n{tail}"


def generate_shard_centroid_from_text(text: str) -> list[float]:
    from ingestion import embedder

    vec = embedder.encode([text], normalize_embeddings=True)[0]
    return vec.tolist()


def infer_topic_label(filename: str, raw_text: str) -> tuple[str, str]:
    clean_name = re.sub(r"[_\-\.]+", " ", filename.rsplit(".", 1)[0]).strip()
    tokens = _keywords(raw_text[:3000])
    top_words = [w.capitalize() for w, _ in Counter(tokens).most_common(2)]
    if len(clean_name) >= 4:
        title = clean_name[:40]
    else:
        title = " ".join(top_words) or "General Knowledge"
    category = top_words[0] if top_words else "Auto-Sharded"
    return title, category


def compute_adaptive_threshold(sim_count: int, sim_mean: float, sim_m2: float) -> float:
    """Use a fixed threshold until enough samples are available to estimate variance."""
    if sim_count < N_WARMUP:
        return TAU_0
    variance = sim_m2 / max(1, sim_count - 1)
    std = math.sqrt(max(0.0, variance))
    raw_tau = sim_mean - (LAMBDA_STD * std)
    return float(max(TAU_MIN, min(TAU_MAX, raw_tau)))


def update_welford(
    sim_count: int, sim_mean: float, sim_m2: float, new_sim: float,
) -> tuple[int, float, float]:
    """Update the count, mean, and sum of squared deviations."""
    n = sim_count + 1
    delta = new_sim - sim_mean
    mean = sim_mean + delta / n
    delta2 = new_sim - mean
    m2 = sim_m2 + delta * delta2
    return n, float(mean), float(m2)


def add_to_resultant(resultant, vector) -> np.ndarray:
    return np.asarray(resultant, dtype=np.float64) + vector


def remove_from_resultant(resultant, vector) -> np.ndarray:
    return np.asarray(resultant, dtype=np.float64) - vector


def normalize_resultant(resultant) -> np.ndarray:
    vector = np.asarray(resultant, dtype=np.float64)
    norm = np.linalg.norm(vector)
    if norm == 0:
        return np.zeros_like(vector)
    return vector / norm


def canonical_document_vector(fingerprint) -> np.ndarray:
    vector = normalize_resultant(fingerprint)
    if vector.shape != (384,) or not np.isfinite(vector).all() or not vector.any():
        raise ValueError("Expected a nonzero finite 384-dimensional fingerprint")
    return vector


def compute_resultant_cohesion(resultant, count: int) -> float:
    return float(np.linalg.norm(resultant) / count) if count else 0.0


def compute_welford_from_similarities(similarities) -> tuple[int, float, float]:
    stats = (0, 0.0, 0.0)
    for similarity in similarities:
        stats = update_welford(*stats, float(similarity))
    return stats


def select_best_candidate_shard(candidates):
    best = None
    best_score = -math.inf
    for shard in candidates:
        score = float(shard["similarity"])
        threshold = compute_adaptive_threshold(
            shard["simCount"], shard["simMean"], shard["simM2"]
        )
        if score >= threshold and score > best_score:
            best = shard
            best_score = score
    return best


def spherical_two_means(
    vectors: np.ndarray, max_iter: int = 20,
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Return binary cluster labels and both centroids using spherical two-means."""
    norms = np.linalg.norm(vectors, axis=1, keepdims=True)
    X = vectors / np.maximum(norms, 1e-12)

    # Seed from the farthest points to keep shard splits reproducible.
    mean_v = np.mean(X, axis=0)
    mean_v /= max(np.linalg.norm(mean_v), 1e-12)
    idx_a = int(np.argmin(X @ mean_v))
    idx_b = int(np.argmin(X @ X[idx_a]))

    c0 = X[idx_a].copy()
    c1 = X[idx_b].copy()
    labels = np.zeros(len(X), dtype=int)

    for _ in range(max_iter):
        sim0 = X @ c0
        sim1 = X @ c1
        new_labels = (sim1 > sim0).astype(int)
        if np.array_equal(new_labels, labels):
            break
        labels = new_labels

        if np.any(labels == 0):
            c0 = np.mean(X[labels == 0], axis=0)
            c0 /= max(np.linalg.norm(c0), 1e-12)
        if np.any(labels == 1):
            c1 = np.mean(X[labels == 1], axis=0)
            c1 /= max(np.linalg.norm(c1), 1e-12)

    return labels, c0, c1

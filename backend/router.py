import hashlib
import math
import re
import textwrap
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


def compute_adaptive_shard_k(total_shards: int, min_k: int = 2, max_k: int = 8) -> int:
    if total_shards <= 0:
        return 0
    target = math.ceil(math.log2(max(2, total_shards))) - 1
    return min(total_shards, max(min_k, min(max_k, target)))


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


def generate_shard_centroid_from_text(text: str) -> list[float]:
    from ingestion import generate_embeddings

    return generate_embeddings([text])[0]


def infer_topic_label(filename: str, raw_text: str) -> tuple[str, str]:
    clean_name = re.sub(r"[_\-\.]+", " ", filename.rsplit(".", 1)[0]).strip()
    sample = f"{clean_name} {raw_text[:4000]}".lower()
    topics = {
        "Resumes": r"\b(resume|curriculum vitae|professional experience)\b",
        "Finance": r"\b(finance|financial|accounting|investments?)\b",
        "Machine Learning": r"\b(machine learning|neural networks?|deep learning)\b",
        "Healthcare": r"\b(medical|clinical|healthcare|patients?)\b",
        "Software Engineering": r"\b(software|programming|databases?)\b",
    }
    words = Counter(word for word in _keywords(sample) if 5 <= len(word) <= 20)
    category = " ".join(word.title() for word, count in words.most_common(2) if count > 1)
    for label, pattern in topics.items():
        if re.search(pattern, sample):
            category = label
            break
    category = category or "General Knowledge"
    title = textwrap.shorten(clean_name, width=48, placeholder="…")
    return (title if len(title) >= 4 else category), category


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


def select_best_candidate_shard(candidates, *, minimum: float = 0.0):
    best = None
    best_score = -math.inf
    for shard in candidates:
        score = float(shard["similarity"])
        threshold = compute_adaptive_threshold(
            shard["simCount"], shard["simMean"], shard["simM2"]
        )
        if score >= max(minimum, threshold) and score > best_score:
            best = shard
            best_score = score
    return best

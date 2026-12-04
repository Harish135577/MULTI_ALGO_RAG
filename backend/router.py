import re
import math
import hashlib
from collections import Counter
import numpy as np
from ingestion import embedder

# Adaptive AMFS Hyperparameters
TAU_0 = 0.42          # Warmup baseline similarity threshold
TAU_MIN = 0.35        # Lower clamp
TAU_MAX = 0.78        # Upper clamp
N_WARMUP = 5          # Min docs before adaptive variance kicks in
LAMBDA_STD = 1.5      # Adaptive sensitivity: mean - lambda * std
HIGH_CONFIDENCE = 0.72
MERGE_THRESHOLD = 0.88

STOPWORDS = {
    "the", "and", "for", "that", "with", "this", "from", "are", "was", "were",
    "have", "has", "had", "not", "but", "what", "all", "can", "your", "will",
    "one", "our", "out", "into", "about", "which", "when", "there", "their",
    "they", "them", "been", "being", "also", "more", "than", "then", "into",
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


def build_semantic_fingerprint(filename: str, raw_text: str) -> str:
    """
    Head-Salient-Tail Fingerprinting:
      - Head (200 words): captures title, abstract, headers
      - Salient Middle (150 words): top sentences by keyword density (beats boilerplate)
      - Tail (100 words): captures conclusions, totals, summaries
    """
    clean_name = re.sub(r"[_\-\.]+", " ", filename.rsplit(".", 1)[0])
    words = raw_text.split()
    if len(words) <= 450:
        return f"Title: {clean_name}\n{raw_text}"

    head = " ".join(words[:200])
    tail = " ".join(words[-100:])
    middle_text = " ".join(words[200:-100])

    # Score middle sentences by non-stopword term frequency
    tokens = [w.lower() for w in re.findall(r"[a-zA-Z]{4,}", middle_text) if w.lower() not in STOPWORDS]
    freq = Counter(tokens)
    sentences = [s.strip() for s in re.split(r"(?<=[.!?])\s+", middle_text) if len(s.split()) >= 5]

    scored = []
    for sent in sentences:
        s_tokens = [w.lower() for w in re.findall(r"[a-zA-Z]{4,}", sent) if w.lower() not in STOPWORDS]
        score = sum(freq[t] for t in s_tokens) / max(1, len(s_tokens))
        scored.append((score, sent))

    scored.sort(key=lambda x: x[0], reverse=True)
    salient_words = []
    for _, sent in scored:
        salient_words.extend(sent.split())
        if len(salient_words) >= 150:
            break
    salient = " ".join(salient_words[:150])

    return f"Title: {clean_name}\n{head}\n{salient}\n{tail}"


def generate_shard_centroid_from_text(text: str) -> list[float]:
    vec = embedder.encode([text], normalize_embeddings=True)[0]
    return vec.tolist()


def infer_topic_label(filename: str, raw_text: str) -> tuple[str, str]:
    clean_name = re.sub(r"[_\-\.]+", " ", filename.rsplit(".", 1)[0]).strip()
    tokens = [w.lower() for w in re.findall(r"[a-zA-Z]{4,}", raw_text[:3000]) if w.lower() not in STOPWORDS]
    top_words = [w.capitalize() for w, _ in Counter(tokens).most_common(2)]
    title = clean_name[:40] if len(clean_name) >= 4 else (" ".join(top_words) or "General Knowledge")
    category = top_words[0] if top_words else "Auto-Sharded"
    return title, category


def compute_adaptive_threshold(sim_count: int, sim_mean: float, sim_m2: float) -> float:
    """
    Clamped Welford Adaptive Threshold:
      tau_i = tau_0 if n < n_warmup else clip(mu_i - lambda * sigma_i, tau_min, tau_max)
    """
    if sim_count < N_WARMUP:
        return TAU_0
    variance = sim_m2 / max(1, sim_count - 1)
    std = math.sqrt(max(0.0, variance))
    raw_tau = sim_mean - (LAMBDA_STD * std)
    return float(max(TAU_MIN, min(TAU_MAX, raw_tau)))


def update_welford(sim_count: int, sim_mean: float, sim_m2: float, new_sim: float) -> tuple[int, float, float]:
    """O(1) incremental mean and M2 update."""
    n = sim_count + 1
    delta = new_sim - sim_mean
    mean = sim_mean + delta / n
    delta2 = new_sim - mean
    m2 = sim_m2 + delta * delta2
    return n, float(mean), float(m2)


def blend_centroid(existing_centroid_str: str, new_vec: list[float], doc_count: int) -> list[float]:
    old_v = parse_pg_vector(existing_centroid_str)
    new_v = np.array(new_vec, dtype=np.float32)
    weight = max(1, doc_count)
    blended = (old_v * weight + new_v) / (weight + 1)
    norm = np.linalg.norm(blended)
    if norm > 0:
        blended = blended / norm
    return blended.tolist()


def spherical_two_means(vectors: np.ndarray, max_iter: int = 20) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """
    Deterministic Spherical 2-Means on L2-normalized vectors.
    Initializes with the two most distant points (zero randomness, zero -1 noise orphans).
    Returns: (labels [0 or 1], centroid_0, centroid_1)
    """
    norms = np.linalg.norm(vectors, axis=1, keepdims=True)
    X = vectors / np.maximum(norms, 1e-12)

    # Deterministic init: pick point farthest from mean, then point farthest from that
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
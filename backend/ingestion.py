from __future__ import annotations

import logging
from functools import cache
from threading import Lock
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from analyzer import DocumentProfile

logger = logging.getLogger("ingestion")
_model_lock = Lock()


@cache
def _embedding_model():
    from sentence_transformers import SentenceTransformer

    return SentenceTransformer("all-MiniLM-L6-v2")


def analyze_and_extract(file_bytes: bytes, filename: str) -> tuple[str, DocumentProfile]:
    """
    Runs the full DIA -> UCEL pipeline and returns (sanitized_text, profile).
    """
    from analyzer import analyze_document
    from ucel import extract_with_ucel

    profile = analyze_document(file_bytes, filename)
    logger.info(
        f"[DIA] {filename} -> Level={profile.level}, Path={profile.recommended_path}, "
        f"Pages={profile.pages}, Tables={profile.has_tables}, Images={profile.has_images}"
    )
    text = extract_with_ucel(file_bytes, profile).replace("\x00", "")
    profile.page_texts.clear()
    return text, profile


def chunk_text(text: str, chunk_size: int = 180, overlap: int = 32) -> list[str]:
    if not 0 <= overlap < chunk_size:
        raise ValueError("Overlap must be nonnegative and smaller than the chunk size")
    cleaned = text.replace("\x00", "").strip()
    words = cleaned.split()
    if len(words) <= chunk_size:
        return [cleaned] if words else []

    chunks = []
    start = 0
    while start + chunk_size < len(words):
        end = start + chunk_size
        earliest = max(start + overlap + 1, end - 24)
        for boundary in range(end, earliest - 1, -1):
            if words[boundary - 1].rstrip("\"’”')]}").endswith((".", "!", "?")):
                end = boundary
                break
        chunks.append(" ".join(words[start:end]))
        start = end - overlap
    chunks.append(" ".join(words[start:]))
    return chunks


def generate_embeddings(texts: list[str]) -> list[list[float]]:
    if not texts:
        return []
    # Concurrent first uploads must not initialize multiple copies of the model.
    with _model_lock:
        model = _embedding_model()
    vectors = model.encode(texts, batch_size=32, normalize_embeddings=True)
    return [vec.tolist() for vec in vectors]

import logging
from sentence_transformers import SentenceTransformer
from analyzer import analyze_document, DocumentProfile, QuarantineError
from ucel import extract_with_ucel

logger = logging.getLogger("ingestion")

# Load local 384-dim embedding model once at startup
embedder = SentenceTransformer("all-MiniLM-L6-v2")


def analyze_and_extract(file_bytes: bytes, filename: str) -> tuple[str, DocumentProfile]:
    """
    Runs the full DIA -> UCEL pipeline and returns (sanitized_text, profile).
    """
    profile = analyze_document(file_bytes, filename)
    logger.info(
        f"[DIA] {filename} -> Level={profile.level}, Path={profile.recommended_path}, "
        f"Pages={profile.pages}, Tables={profile.has_tables}, Images={profile.has_images}"
    )
    text = extract_with_ucel(file_bytes, profile).replace("\x00", "")
    return text, profile


def extract_text(file_bytes: bytes, filename: str) -> str:
    """
    Backwards-compatible entry point used by main.py.
    Converts QuarantineError to ValueError so existing HTTP 400 handlers catch it cleanly.
    """
    try:
        text, _ = analyze_and_extract(file_bytes, filename)
        return text
    except QuarantineError as e:
        raise ValueError(str(e))


def chunk_text(text: str, chunk_size: int = 500, overlap: int = 80) -> list[str]:
    """
    Sanitizes NUL bytes and splits text into overlapping word chunks
    while preserving short 1-page documents.
    """
    cleaned = text.replace("\x00", "").strip()
    if not cleaned:
        return []

    words = cleaned.split()
    if len(words) <= chunk_size:
        return [cleaned]

    chunks = []
    start = 0
    while start < len(words):
        end = start + chunk_size
        chunk = " ".join(words[start:end]).strip()
        if chunk:
            chunks.append(chunk)
        if end >= len(words):
            break
        start += chunk_size - overlap
    return chunks


def generate_embeddings(texts: list[str]) -> list[list[float]]:
    if not texts:
        return []
    vectors = embedder.encode(texts, batch_size=32, normalize_embeddings=True)
    return [vec.tolist() for vec in vectors]
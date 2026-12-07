import re
from collections import Counter
from typing import Dict, List
import numpy as np

from ingestion import generate_embeddings

# GAS²-RAG Fingerprint Weights: SF(d) = αM + βS + γT + δE
ALPHA_METADATA = 0.15
BETA_STRUCTURE = 0.20
GAMMA_TOPIC = 0.40
DELTA_ENTITY = 0.25

STOPWORDS = {
    "the", "and", "for", "that", "this", "with", "from", "are", "was", "were",
    "have", "has", "had", "not", "but", "can", "will", "into", "about", "which",
    "their", "there", "these", "those", "such", "also", "more", "than", "then",
    "when", "where", "what", "who", "how", "why", "all", "any", "each", "other",
    "some", "only", "over", "under", "between", "through", "during", "before",
    "after", "above", "below", "using", "used", "use", "file", "page", "document",
}


def extract_metadata_text(filename: str, file_type: str, raw_text: str) -> str:
    """Builds the M (Metadata) representation from filename, format, and size bucket."""
    clean_name = re.sub(r"[_\-\.]+", " ", filename).strip()
    word_count = len(raw_text.split())

    if word_count < 300:
        length_bucket = "short document"
    elif word_count < 1500:
        length_bucket = "medium document"
    else:
        length_bucket = "long detailed document"

    return f"Title: {clean_name}. Format: {file_type.upper()}. Size: {length_bucket}."


def extract_structure_text(raw_text: str) -> str:
    """Builds the S (Structure) representation from headings, sections, tables, and code."""
    lines = [line.strip() for line in raw_text.splitlines() if line.strip()]
    headings: List[str] = []

    for line in lines:
        is_markdown_heading = line.startswith("#")
        is_numbered_heading = bool(re.match(r"^\d+(\.\d+)*\s+[A-Z]", line)) and len(line) < 90
        is_upper_heading = line.isupper() and 3 <= len(line) <= 60

        if is_markdown_heading or is_numbered_heading or is_upper_heading:
            cleaned = line.lstrip("#").strip()
            if cleaned and cleaned not in headings:
                headings.append(cleaned)
        if len(headings) >= 12:
            break

    has_table = "|" in raw_text or "\t" in raw_text
    has_code = "```" in raw_text or "def " in raw_text or "class " in raw_text

    layout_tags = []
    if has_table:
        layout_tags.append("tabular data")
    if has_code:
        layout_tags.append("source code")
    if not layout_tags:
        layout_tags.append("narrative text")

    heading_summary = "; ".join(headings) if headings else "standard prose sections"
    return f"Structure: {', '.join(layout_tags)}. Headings: {heading_summary}"


def extract_topic_text(raw_text: str) -> str:
    """Builds the T (Topic) representation using Head-Middle-Tail sampling + top keywords."""
    cleaned = re.sub(r"\s+", " ", raw_text).strip()
    if not cleaned:
        return "General topic content."

    total_len = len(cleaned)
    if total_len <= 1800:
        sampled_text = cleaned
    else:
        head = cleaned[:700]
        mid_start = total_len // 2 - 300
        middle = cleaned[mid_start : mid_start + 600]
        tail = cleaned[-500:]
        sampled_text = f"{head} ... {middle} ... {tail}"

    words = re.findall(r"\b[a-zA-Z]{4,}\b", cleaned.lower())
    filtered_words = [w for w in words if w not in STOPWORDS]
    top_keywords = [word for word, _ in Counter(filtered_words).most_common(12)]

    keyword_str = ", ".join(top_keywords) if top_keywords else "general"
    return f"Keywords: {keyword_str}. Summary: {sampled_text}"


def extract_entities(raw_text: str, max_entities: int = 20) -> List[str]:
    """
    Lightweight offline entity extractor (no external LLM required).
    Extracts capitalized phrases (organizations, concepts, people) and technical acronyms.
    """
    sample = raw_text[:15000]

    # Multi-word capitalized phrases like "Human Resources", "Machine Learning", "FastAPI Docs"
    phrases = re.findall(r"\b[A-Z][a-z]+(?:\s+[A-Z][a-z]+){1,3}\b", sample)

    # Technical or domain acronyms like "RAG", "SQL", "HR", "KPI", "API", "AWS"
    acronyms = re.findall(r"\b[A-Z]{2,6}\b", sample)

    counts = Counter()
    for item in phrases:
        clean_item = item.strip()
        if len(clean_item) > 3:
            counts[clean_item] += 1

    for acr in acronyms:
        if acr not in {"THE", "AND", "FOR", "NOT", "THIS", "THAT", "WITH", "FROM", "HTTP", "HTTPS"}:
            counts[acr] += 1

    return [entity for entity, _ in counts.most_common(max_entities)]


def compute_semantic_fingerprint(filename: str, file_type: str, raw_text: str) -> Dict:
    """
    Computes the 4-component GAS²-RAG Semantic Fingerprint:
        SF(d) = α*M + β*S + γ*T + δ*E
    Projects M, S, T, and E into the shared local 384-dim embedding space,
    combines them with weights, and returns the L2-normalized vector + extracted entities.
    """
    m_text = extract_metadata_text(filename, file_type, raw_text)
    s_text = extract_structure_text(raw_text)
    t_text = extract_topic_text(raw_text)

    entities = extract_entities(raw_text)
    e_text = "Entities: " + (", ".join(entities) if entities else "general concepts")

    # Single fast local batch call (4 short strings -> 4 aligned 384-dim vectors)
    vectors = generate_embeddings([m_text, s_text, t_text, e_text])

    m_vec = np.array(vectors[0], dtype=np.float32)
    s_vec = np.array(vectors[1], dtype=np.float32)
    t_vec = np.array(vectors[2], dtype=np.float32)
    e_vec = np.array(vectors[3], dtype=np.float32)

    combined = (
        ALPHA_METADATA * m_vec
        + BETA_STRUCTURE * s_vec
        + GAMMA_TOPIC * t_vec
        + DELTA_ENTITY * e_vec
    )

    norm = float(np.linalg.norm(combined))
    if norm > 1e-12:
        combined = combined / norm

    return {
        "vector": combined.tolist(),
        "entities": entities,
        "metadata_summary": m_text,
        "structure_summary": s_text,
    }


def compute_query_fingerprint(query: str) -> List[float]:
    """Generates a normalized query fingerprint vector for Stage 1 Shard Routing."""
    vec = np.array(generate_embeddings([query.strip()])[0], dtype=np.float32)
    norm = float(np.linalg.norm(vec))
    if norm > 1e-12:
        vec = vec / norm
    return vec.tolist()

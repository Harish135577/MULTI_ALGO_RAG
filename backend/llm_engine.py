import httpx
from typing import List

OLLAMA_BASE_URL = "http://127.0.0.1:11434"

# Maps the Workspace UI dropdown names to local Ollama model names
LOCAL_MODEL_MAP = {
    "llama3-8b": "llama3.1",
    "mistral-7b": "mistral",
    "qwen3.5-4b": "qwen3.5:4b",
}


def build_rag_prompt(query: str, chunks: List[dict]) -> str:
    """Builds a strict context block so the local LLM only answers from retrieved chunks."""
    context_parts = []
    for idx, chunk in enumerate(chunks, start=1):
        source = chunk.get("title_or_url", "Unknown Source")
        text = chunk.get("content", "").strip()
        context_parts.append(f"[{idx}] Source: {source}\n{text}")

    context_block = "\n\n---\n\n".join(context_parts)
    return (
        f"CONTEXT PASSAGES:\n{context_block}\n\n"
        f"USER QUESTION:\n{query}\n\n"
        "INSTRUCTIONS:\n"
        "1. Answer the user's question using ONLY the context passages above.\n"
        "2. Cite the passage number inline like [1] or [2] whenever you use a fact.\n"
        "3. If the context does not contain the answer, clearly say you could not find it in the indexed documents.\n"
        "4. Keep the answer clear, structured, and easy to read."
    )


def generate_offline_answer(query: str, chunks: List[dict], selected_model: str = "llama3-8b") -> str:
    """
    Sends retrieved chunks to local Ollama (localhost:11434) and returns a grounded answer.
    Falls back safely to raw chunks if Ollama is not running.
    """
    if not chunks:
        return (
            f'No relevant passages were found for "{query}". '
            "Try crawling a rack or uploading documents first."
        )

    ollama_model = LOCAL_MODEL_MAP.get(selected_model, "llama3.1")
    user_prompt = build_rag_prompt(query, chunks)

    payload = {
        "model": ollama_model,
        "stream": False,
        "options": {
            "temperature": 0.2,
            "num_ctx": 4096,
        },
        "messages": [
            {
                "role": "system",
                "content": (
                    "You are the GAS²-RAG offline assistant. "
                    "Be accurate, concise, and strictly grounded in the provided context."
                ),
            },
            {
                "role": "user",
                "content": user_prompt,
            },
        ],
    }

    try:
        with httpx.Client(timeout=120.0) as client:
            response = client.post(f"{OLLAMA_BASE_URL}/api/chat", json=payload)

            # If the user picked a model not yet downloaded, fall back to llama3.1
            if response.status_code == 404 and ollama_model != "llama3.1":
                payload["model"] = "llama3.1"
                response = client.post(f"{OLLAMA_BASE_URL}/api/chat", json=payload)

            response.raise_for_status()
            data = response.json()
            answer = data.get("message", {}).get("content", "").strip()
            if answer:
                return answer
    except Exception as err:
        fallback_lines = [
            f"(Offline LLM unavailable: {err} — showing raw retrieved passages instead)\n"
        ]
        for idx, c in enumerate(chunks, start=1):
            snippet = c["content"].strip().replace("\n", " ")[:350]
            fallback_lines.append(f"[{idx}] ({c['title_or_url']} | score {c['score']})\n{snippet}...\n")
        return "\n".join(fallback_lines).strip()

    return "Local model returned an empty response."
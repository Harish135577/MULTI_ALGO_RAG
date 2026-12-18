from time import monotonic
from typing import List

import httpx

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
    return synthesize_grounded_answer_detailed(query, chunks, selected_model)["answer"]


def synthesize_grounded_answer_detailed(
    query: str, chunks: List[dict], model: str = "llama3-8b", online: bool = False,
) -> dict:
    if not chunks:
        return {
            "answer": f'No relevant passages were found for "{query}". '
                      "Try crawling a rack or uploading documents first.",
            "used_fallback": False,
            "model_used": None,
            "fallback_reason": None,
        }

    ollama_model = LOCAL_MODEL_MAP.get(model, "llama3.1")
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
        # Leave time for snippet recovery within the 120-second synthesis stage.
        deadline = monotonic() + 110.0
        with httpx.Client(timeout=110.0) as client:
            response = client.post(f"{OLLAMA_BASE_URL}/api/chat", json=payload)

            # If the user picked a model not yet downloaded, fall back to llama3.1
            if response.status_code == 404 and ollama_model != "llama3.1":
                payload["model"] = "llama3.1"
                remaining = deadline - monotonic()
                if remaining <= 0:
                    raise httpx.TimeoutException("Model retry budget exhausted")
                response = client.post(f"{OLLAMA_BASE_URL}/api/chat", json=payload, timeout=remaining)

            response.raise_for_status()
            data = response.json()
            answer = data.get("message", {}).get("content", "").strip()
            if answer:
                switched = payload["model"] != ollama_model
                return {
                    "answer": answer,
                    "used_fallback": switched,
                    "model_used": payload["model"],
                    "fallback_reason": "requested_model_unavailable" if switched else None,
                }
            reason = "empty_response"
    except httpx.TimeoutException:
        reason = "ollama_timeout"
    except httpx.HTTPStatusError:
        reason = "ollama_http_error"
    except Exception:
        reason = "ollama_unavailable"

    lines = ["Offline LLM unavailable. Showing retrieved passages."]
    for index, chunk in enumerate(chunks, 1):
        snippet = chunk["content"].strip().replace("\n", " ")[:350]
        lines.append(f"[{index}] {chunk.get('title_or_url', 'Local source')}\n{snippet}")
    return {
        "answer": "\n\n".join(lines),
        "used_fallback": True,
        "model_used": None,
        "fallback_reason": reason,
    }

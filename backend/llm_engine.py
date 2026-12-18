import os
import re
import socket
from dataclasses import dataclass
from ipaddress import IPv6Address, ip_address
from threading import BoundedSemaphore
from time import monotonic
from typing import Any
from urllib.parse import urlsplit

import httpx

from core.inference import current_budget, positive_limit

OLLAMA_BASE_URL = "http://127.0.0.1:11434"
_OLLAMA_SLOTS = BoundedSemaphore(positive_limit("OLLAMA_MAX_CONCURRENCY", 1))


@dataclass(frozen=True, slots=True)
class ProviderPreset:
    name: str
    base_url: str | None
    env_key: str | None = None


PROVIDERS = {
    "ollama": ProviderPreset("Ollama", OLLAMA_BASE_URL),
    "gemini": ProviderPreset("Gemini", "https://generativelanguage.googleapis.com/v1beta/openai", "GEMINI_API_KEY"),
    "groq": ProviderPreset("Groq", "https://api.groq.com/openai/v1", "GROQ_API_KEY"),
    "openrouter": ProviderPreset("OpenRouter", "https://openrouter.ai/api/v1", "OPENROUTER_API_KEY"),
    "openai": ProviderPreset("OpenAI", "https://api.openai.com/v1", "OPENAI_API_KEY"),
    "custom": ProviderPreset("Custom", None),
}
_LOCAL_HOSTS = {"localhost", "127.0.0.1", "::1", "host.docker.internal"}


class ProviderError(ValueError):
    """Only public error codes may cross the provider boundary."""


def provider_presets() -> list[dict[str, Any]]:
    presets = []
    for key, preset in PROVIDERS.items():
        presets.append({
            "id": key,
            "display_name": preset.name,
            "default_base_url": preset.base_url,
            "requires_api_key": preset.env_key is not None,
            "env_key_configured": bool(preset.env_key and os.getenv(preset.env_key, "").strip()),
        })
    return presets


def _check_public_ip(address: str) -> None:
    ip = ip_address(address)
    if not ip.is_global or ip.is_multicast or ip.is_reserved:
        raise ProviderError("invalid_base_url")
    if isinstance(ip, IPv6Address) and (ip.is_site_local or ip.ipv4_mapped or ip.sixtofour or ip.teredo):
        raise ProviderError("invalid_base_url")


def validate_provider_base_url(url: str, provider: str) -> str:
    if provider not in PROVIDERS:
        raise ProviderError("invalid_provider")
    if not url or re.search(r"[\x00-\x20\x7f\\?#%]", url):
        raise ProviderError("invalid_base_url")
    try:
        parsed = urlsplit(url)
        host = parsed.hostname
        port = parsed.port
    except ValueError:
        raise ProviderError("invalid_base_url") from None
    if (parsed.scheme not in {"http", "https"} or not host or "@" in parsed.netloc
            or port == 0 or parsed.netloc.endswith(":") or not parsed.netloc.isascii()):
        raise ProviderError("invalid_base_url")
    try:
        target = httpx.URL(url)
    except httpx.InvalidURL:
        raise ProviderError("invalid_base_url") from None
    if target.host != host or target.scheme != parsed.scheme:
        raise ProviderError("invalid_base_url")
    if host in _LOCAL_HOSTS:
        if provider not in {"ollama", "custom"}:
            raise ProviderError("invalid_base_url")
    else:
        if parsed.scheme != "https":
            raise ProviderError("invalid_base_url")
        try:
            ip_address(host)
        except ValueError:
            if not re.fullmatch(r"[a-z0-9-]+(?:\.[a-z0-9-]+)+", host) or host.split(".")[-1].isdigit():
                raise ProviderError("invalid_base_url") from None
        else:
            _check_public_ip(host)
    return url.rstrip("/")


class _ProviderTransport(httpx.HTTPTransport):
    def handle_request(self, request: httpx.Request) -> httpx.Response:
        host = request.url.host
        if host == "localhost":
            address = "127.0.0.1"
        elif host in _LOCAL_HOSTS:
            return super().handle_request(request)
        else:
            records = socket.getaddrinfo(host, request.url.port or 443, type=socket.SOCK_STREAM)
            if not records:
                raise ProviderError("provider_unavailable")
            for record in records:
                _check_public_ip(record[4][0])
            address = records[0][4][0]
        # Pin the validated address while retaining the original Host and TLS identity.
        request.extensions["sni_hostname"] = host
        request.url = request.url.copy_with(host=address)
        return super().handle_request(request)


def _endpoint(provider: str, base_url: str | None) -> str:
    preset = PROVIDERS.get(provider)
    if preset is None:
        raise ProviderError("invalid_provider")
    if base_url is None:
        base_url = preset.base_url
        if provider == "ollama":
            base_url = os.getenv("OLLAMA_BASE_URL", OLLAMA_BASE_URL)
    url = validate_provider_base_url(base_url or "", provider)
    if preset.env_key and url != preset.base_url:
        raise ProviderError("invalid_base_url")
    return url


def _credential(provider: str, api_key: str | None) -> str:
    if provider == "ollama":
        return ""
    env_key = PROVIDERS[provider].env_key
    key = (api_key or "").strip()
    if not key and env_key:
        key = os.getenv(env_key, "").strip()
        if not key:
            raise ProviderError("missing_api_key")
    if key and (not key.isascii() or not key.isprintable()):
        raise ProviderError("provider_auth_error")
    return key


def _http_error(status: int, local: bool) -> str:
    if status in (401, 403):
        return "provider_auth_error"
    if local:
        return "ollama_http_error"
    if status == 429:
        return "provider_rate_limit"
    return "provider_http_error"


def _request(
    provider: str, url: str, key: str, payload: dict[str, Any] | None,
    *, timeout: float, retry_local: bool = False,
) -> tuple[dict[str, Any], bool]:
    local = provider == "ollama"
    if key and provider == "custom" and key in url:
        raise ProviderError("invalid_base_url")
    headers = {"Authorization": f"Bearer {key}"} if key else {}
    retried = False
    deadline = monotonic() + timeout
    if local and not _OLLAMA_SLOTS.acquire(timeout=min(5.0, timeout)):
        raise ProviderError("ollama_timeout")
    try:
        timeout = deadline - monotonic()
        if timeout <= 0:
            raise ProviderError("ollama_timeout" if local else "provider_timeout")
        with httpx.Client(
            timeout=timeout, transport=_ProviderTransport(trust_env=False),
            follow_redirects=False, trust_env=False,
        ) as client:
            if payload is None:
                response = client.get(url, headers=headers)
            else:
                response = client.post(url, json=payload, headers=headers)
                if retry_local and response.status_code == 404 and payload["model"] != "llama3.1":
                    remaining = deadline - monotonic()
                    if remaining <= 0:
                        raise ProviderError("ollama_timeout")
                    budget = current_budget.get()
                    if budget is not None and not budget.claim():
                        raise ProviderError("budget_exhausted")
                    retried = True
                    payload = {**payload, "model": "llama3.1"}
                    response = client.post(url, json=payload, timeout=remaining)
            if not 200 <= response.status_code < 300:
                raise ProviderError(_http_error(response.status_code, local))
            data = response.json()
            if not isinstance(data, dict):
                raise ProviderError("empty_response")
            return data, retried
    except ProviderError:
        raise
    except httpx.TimeoutException:
        raise ProviderError("ollama_timeout" if local else "provider_timeout") from None
    except httpx.HTTPStatusError as exc:
        raise ProviderError(_http_error(exc.response.status_code, local)) from None
    except httpx.InvalidURL:
        raise ProviderError("invalid_base_url") from None
    except ValueError:
        raise ProviderError("empty_response") from None
    except (httpx.HTTPError, OSError):
        raise ProviderError("ollama_unavailable" if local else "provider_unavailable") from None
    finally:
        if local:
            _OLLAMA_SLOTS.release()


def _complete(
    provider: str, model: str, messages: list[dict[str, str]],
    base_url: str | None, api_key: str | None, *, probe: bool = False,
    timeout_sec: float = 110.0, max_tokens: int | None = None,
) -> tuple[str, str, bool]:
    url = _endpoint(provider, base_url)
    key = _credential(provider, api_key)
    local = provider == "ollama"
    payload: dict[str, Any] = {"model": model, "messages": messages, "stream": False}
    if probe:
        max_tokens = 8
    if local:
        payload["options"] = {"temperature": 0.2, "num_ctx": 4096}
        if max_tokens is not None:
            payload["options"]["num_predict"] = max_tokens
    elif max_tokens is not None:
        payload["max_tokens"] = max_tokens
    data, retried = _request(
        provider, url + ("/api/chat" if local else "/chat/completions"), key, payload,
        timeout=10.0 if probe else timeout_sec, retry_local=local and max_tokens is None,
    )
    try:
        message = data["message"] if local else data["choices"][0]["message"]
        content = message["content"]
    except (KeyError, IndexError, TypeError):
        raise ProviderError("empty_response") from None
    if not isinstance(content, str) or not content.strip():
        raise ProviderError("empty_response")
    actual = data.get("model")
    if not isinstance(actual, str) or not actual.strip():
        actual = "llama3.1" if retried else model
    if key and (key in content or key in actual):
        raise ProviderError("provider_unavailable")
    return content.strip(), actual, retried


def list_provider_models(
    provider: str, base_url: str | None = None, api_key: str | None = None,
) -> dict[str, Any]:
    url = _endpoint(provider, base_url)
    key = _credential(provider, api_key)
    local = provider == "ollama"
    data, _ = _request(provider, url + ("/api/tags" if local else "/models"), key, None, timeout=10.0)
    rows = data.get("models" if local else "data")
    if not isinstance(rows, list):
        raise ProviderError("empty_response")
    ids = set()
    for row in rows:
        if isinstance(row, dict):
            name = row.get("name" if local else "id")
            if isinstance(name, str) and name.strip() and not (key and key in name):
                ids.add(name.strip())
    return {
        "provider": provider, "display_name": PROVIDERS[provider].name,
        "requires_api_key": PROVIDERS[provider].env_key is not None, "models": sorted(ids),
    }


def test_provider_connection(
    provider: str, model: str, base_url: str | None = None, api_key: str | None = None,
) -> dict[str, Any]:
    started = monotonic()
    error = None
    try:
        _complete(provider, model, [{"role": "user", "content": "Reply OK."}], base_url, api_key, probe=True)
    except ProviderError as exc:
        error = str(exc)
    return {
        "ok": error is None, "provider": provider, "model": model,
        "latency_ms": round((monotonic() - started) * 1000, 2), "error": error,
    }


LOCAL_MODEL_MAP = {
    "llama3-8b": "llama3.1",
    "mistral-7b": "mistral",
    "qwen3.5-4b": "qwen3.5:4b",
}


def build_rag_prompt(query: str, chunks: list[dict[str, Any]]) -> str:
    """Build a grounded prompt with numbered evidence passages."""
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


def generate_offline_answer(query: str, chunks: list[dict[str, Any]], selected_model: str = "llama3-8b") -> str:
    return synthesize_grounded_answer_detailed(query, chunks, selected_model)["answer"]


def _generation_target(model: str, online: bool, provider: str | None) -> tuple[str, str]:
    if online and provider != "ollama":
        return provider or "", model
    return "ollama", LOCAL_MODEL_MAP.get(model, model if provider == "ollama" else "llama3.1")


def generate_auxiliary_text(
    prompt: str, system_prompt: str, model: str, online: bool = False,
    provider: str | None = None, base_url: str | None = None, api_key: str | None = None,
    timeout_sec: float = 20.0, max_tokens: int = 140,
) -> str:
    selected, requested = _generation_target(model, online, provider)
    messages = [
        {"role": "system", "content": system_prompt},
        {"role": "user", "content": prompt},
    ]
    text, _, _ = _complete(
        selected, requested, messages, base_url if online or provider == "ollama" else None,
        api_key, timeout_sec=timeout_sec, max_tokens=max_tokens,
    )
    return text


def synthesize_grounded_answer_detailed(
    query: str, chunks: list[dict[str, Any]], model: str = "llama3-8b", online: bool = False,
    provider: str | None = None, base_url: str | None = None, api_key: str | None = None,
    timeout_sec: float = 110.0,
) -> dict[str, Any]:
    if not chunks:
        return {
            "answer": f'No relevant passages were found for "{query}". '
                      "Try crawling a rack or uploading documents first.",
            "used_fallback": False, "model_used": None, "provider": None, "fallback_reason": None,
        }

    if not online and provider != "ollama":
        base_url = None
    selected, requested = _generation_target(model, online, provider)
    local = selected == "ollama"
    system = "You are the GAS²-RAG offline assistant. " if local else ""
    messages = [
        {"role": "system", "content": system + "Be accurate, concise, and strictly grounded in the provided context."},
        {"role": "user", "content": build_rag_prompt(query, chunks)},
    ]
    try:
        answer, actual, switched = _complete(
            selected, requested, messages, base_url, api_key, timeout_sec=timeout_sec,
        )
        return {
            "answer": answer, "provider": selected, "model_used": actual,
            "used_fallback": switched,
            "fallback_reason": "requested_model_unavailable" if switched else None,
        }
    except ProviderError as exc:
        reason = str(exc)

    return snippet_fallback(chunks, selected, reason)


def snippet_fallback(chunks: list[dict[str, Any]], selected: str, reason: str) -> dict[str, Any]:
    label = "Offline" if selected == "ollama" else "Online"
    lines = [f"{label} LLM unavailable. Showing retrieved passages."]
    for index, chunk in enumerate(chunks, 1):
        snippet = chunk["content"].strip().replace("\n", " ")[:350]
        lines.append(f"[{index}] {chunk.get('title_or_url', 'Local source')}\n{snippet}")
    return {
        "answer": "\n\n".join(lines), "used_fallback": True,
        "provider": selected if selected in PROVIDERS else None,
        "model_used": None, "fallback_reason": reason,
    }

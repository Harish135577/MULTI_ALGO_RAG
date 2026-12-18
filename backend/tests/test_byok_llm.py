import json
import sys
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
from unittest.mock import Mock

import httpx
import pytest
from fastapi.testclient import TestClient

BACKEND = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND))

import llm_engine as engine
from core.contracts import PipelineState

KEY = "session-secret-123"
HEADERS = {"X-LLM-API-Key": KEY}
CHUNKS = [{
    "content": "Retrieved evidence", "source_url": None, "title_or_url": "Notes",
    "score": 0.9, "dia_level": "L0", "shard_id": "s",
}]
GROQ = "https://api.groq.com/openai/v1"
COMPLETION = {"model": "served", "choices": [{"message": {"content": "Answer [1]"}}]}


@pytest.fixture(autouse=True)
def isolated(monkeypatch):
    for preset in engine.PROVIDERS.values():
        if preset.env_key:
            monkeypatch.delenv(preset.env_key, raising=False)
    monkeypatch.delenv("OLLAMA_BASE_URL", raising=False)
    monkeypatch.setattr(engine.socket, "getaddrinfo", Mock(side_effect=AssertionError("unexpected DNS")))
    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", Mock(side_effect=AssertionError("unexpected HTTP")))


@pytest.fixture
def upstream(monkeypatch):
    send = Mock(return_value=httpx.Response(200, json=COMPLETION))
    monkeypatch.setattr(engine._ProviderTransport, "handle_request", send)
    return send


@pytest.fixture
def endpoint(monkeypatch):
    monkeypatch.setattr("dotenv.load_dotenv", Mock())
    monkeypatch.delenv("USE_PASE_ORCHESTRATOR", raising=False)
    for name in ("analyzer", "crawler", "cskg", "evolution", "ingestion", "router", "sfe"):
        monkeypatch.setitem(sys.modules, name, Mock())
    retrieval = Mock()
    retrieval.run_gas2_retrieval.return_value = CHUNKS, {
        "mode": "MOUNTED_SHARDS", "mounted_shard_ids": ["s"], "mounted_rack_ids": [],
        "stage1_routed_shards": [], "stage2_graph_neighbors": [],
        "total_shards": 1, "shards_searched": 1, "search_space_reduction_pct": 0.0,
    }
    monkeypatch.setitem(sys.modules, "retrieval", retrieval)
    spec = spec_from_file_location("byok_app", BACKEND / "main.py")
    app = module_from_spec(spec)
    spec.loader.exec_module(app)
    app.get_db_connection = Mock()
    with TestClient(app.app) as client:
        yield client


@pytest.mark.parametrize("url", [
    "http://169.254.169.254/latest/meta-data", "https://169.254.169.254",
    "file:///tmp/data", "https://user:pass@api.groq.com", "http://api.groq.com",
    "https://[fe80::1]", "https://0.0.0.0", "https://192.168.1.7",
    "https://10.1.2.3", "https://172.16.0.1", "https://[::ffff:127.0.0.1]",
    "https://2130706433", "https://127.1", "https://gateway.example/?key=private",
    "http://localhost:65536", "http://localhost@evil.example",
])
def test_invalid_url(url):
    with pytest.raises(engine.ProviderError, match="^invalid_base_url$"):
        engine.validate_provider_base_url(url, "custom")


@pytest.mark.parametrize("url, provider", [
    (GROQ, "groq"), ("http://127.0.0.1:11434", "ollama"),
    ("http://[::1]:8080/v1", "custom"), ("http://localhost:1234", "custom"),
    ("http://host.docker.internal:11434", "ollama"),
])
def test_valid_url(url, provider):
    assert engine.validate_provider_base_url(url + "/", provider) == url


def test_dns_guard_and_pinning(monkeypatch):
    resolve = Mock(return_value=[(2, 1, 6, "", ("10.0.0.1", 443))])
    monkeypatch.setattr(engine.socket, "getaddrinfo", resolve)
    url = "https://gateway.example/v1"
    with pytest.raises(engine.ProviderError, match="invalid_base_url"):
        engine.list_provider_models("custom", url)
    resolve.return_value = [(2, 1, 6, "", ("8.8.8.8", 443))]
    send = Mock(return_value=httpx.Response(200, json={"data": []}))
    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", send)
    engine.list_provider_models("custom", url)
    request = send.call_args.args[0]
    assert request.url.host == "8.8.8.8"
    assert request.headers["host"] == request.extensions["sni_hostname"] == "gateway.example"


def test_compatible_synthesis(upstream, monkeypatch):
    monkeypatch.setenv("GROQ_API_KEY", "env-secret")
    result = engine.synthesize_grounded_answer_detailed("q", CHUNKS, "my-model", True, "groq", api_key=KEY)
    assert result == {
        "answer": "Answer [1]", "used_fallback": False, "provider": "groq",
        "model_used": "served", "fallback_reason": None,
    }
    upstream.assert_called_once()
    request = upstream.call_args.args[0]
    assert str(request.url) == GROQ + "/chat/completions"
    assert request.headers["authorization"] == f"Bearer {KEY}"
    body = json.loads(request.content)
    assert set(body) == {"model", "stream", "messages"}
    assert body["model"] == "my-model" and body["stream"] is False
    assert "Retrieved evidence" in body["messages"][-1]["content"]
    assert KEY not in str(body)


@pytest.mark.parametrize("status,reason", [
    (401, "provider_auth_error"), (403, "provider_auth_error"), (429, "provider_rate_limit"),
    (503, "provider_http_error"), (302, "provider_http_error"), (200, "empty_response"),
    (None, "provider_timeout"), (0, "provider_unavailable"),
])
def test_remote_failure_is_sanitized(upstream, status, reason, caplog):
    if status:
        upstream.return_value = httpx.Response(status, json={"error": KEY}, headers={"location": "http://localhost"})
    else:
        upstream.side_effect = httpx.ReadTimeout(KEY) if status is None else httpx.ConnectError(KEY)
    result = engine.synthesize_grounded_answer_detailed("q", CHUNKS, online=True, provider="groq", api_key=KEY)
    assert result["provider"] == "groq" and result["used_fallback"] and result["model_used"] is None
    assert result["fallback_reason"] == reason
    assert "Retrieved evidence" in result["answer"]
    assert KEY not in str(result) + caplog.text
    upstream.assert_called_once()
    assert upstream.call_args.args[0].url.host == "api.groq.com"


def test_missing_key_and_untrusted_override(upstream, monkeypatch):
    result = engine.synthesize_grounded_answer_detailed("q", CHUNKS, online=True, provider="groq")
    assert result["fallback_reason"] == "missing_api_key" and result["used_fallback"]
    monkeypatch.setenv("GROQ_API_KEY", KEY)
    result = engine.synthesize_grounded_answer_detailed(
        "q", CHUNKS, online=True, provider="groq", base_url="https://other.example",
    )
    assert result["fallback_reason"] == "invalid_base_url"
    upstream.assert_not_called()


def test_native_and_keyless_custom(upstream, monkeypatch):
    monkeypatch.setenv("OLLAMA_BASE_URL", "http://localhost:11435")
    upstream.side_effect = [
        httpx.Response(200, json={"models": [{"name": "native"}]}),
        httpx.Response(200, json={"message": {"content": "local"}}),
        httpx.Response(200, json=COMPLETION),
    ]
    assert engine.list_provider_models("ollama")["models"] == ["native"]
    local = engine.synthesize_grounded_answer_detailed("q", CHUNKS, provider="groq", api_key=KEY)
    assert local["provider"] == "ollama"
    custom = engine.synthesize_grounded_answer_detailed(
        "q", CHUNKS, online=True, provider="custom", base_url="http://localhost:1234/v1",
    )
    assert custom["provider"] == "custom"
    tags, native, compatible = [call.args[0] for call in upstream.call_args_list]
    assert str(tags.url) == "http://localhost:11435/api/tags"
    assert str(native.url) == "http://localhost:11435/api/chat"
    assert json.loads(native.content)["options"]["num_ctx"] == 4096
    assert str(compatible.url) == "http://localhost:1234/v1/chat/completions"
    assert all("authorization" not in req.headers for req in (tags, native, compatible))


def test_discovery_and_probe(endpoint, upstream, monkeypatch):
    monkeypatch.setenv("GROQ_API_KEY", "env-secret")
    presets = endpoint.get("/api/llm/providers", headers=HEADERS)
    rows = {item["id"]: item for item in presets.json()["providers"]}
    assert set(rows) == {"ollama", "gemini", "groq", "openrouter", "openai", "custom"}
    assert rows["groq"]["env_key_configured"] and not rows["custom"]["requires_api_key"]
    assert "env-secret" not in presets.text
    upstream.side_effect = [
        httpx.Response(200, json={"data": [{"id": "z"}, {"id": KEY}, {"id": "a"}]}),
        httpx.Response(200, json=COMPLETION),
    ]
    models = endpoint.post("/api/llm/models", json={"provider": "groq"}, headers=HEADERS)
    assert models.json()["models"] == ["a", "z"]
    probe = endpoint.post("/api/llm/test", json={"provider": "groq", "model": "m"})
    assert probe.json()["ok"] and probe.json()["latency_ms"] >= 0
    assert KEY not in presets.text + models.text + probe.text
    listing, completion = [call.args[0] for call in upstream.call_args_list]
    assert listing.method == "GET" and str(listing.url) == GROQ + "/models"
    assert listing.headers["authorization"] == f"Bearer {KEY}"
    assert completion.headers["authorization"] == "Bearer env-secret"
    assert json.loads(completion.content)["max_tokens"] == 8


def test_endpoint_errors_and_cors(endpoint, upstream):
    response = endpoint.options("/api/llm/models", headers={
        "Origin": "http://localhost:3000", "Access-Control-Request-Method": "POST",
        "Access-Control-Request-Headers": "X-LLM-API-Key",
    })
    assert "x-llm-api-key" in response.headers["access-control-allow-headers"].lower()
    for body in ({"provider": "invalid"}, {"provider": "custom", "base_url": "file:///tmp"}):
        assert endpoint.post("/api/llm/models", json=body).status_code == 400
    assert endpoint.post("/api/llm/models", json={"provider": "groq", "api_key": KEY}).status_code == 401
    upstream.assert_not_called()
    for status, expected in ((401, 401), (500, 502)):
        upstream.return_value = httpx.Response(status, text=KEY)
        result = endpoint.post("/api/llm/models", json={"provider": "groq"}, headers=HEADERS)
        assert result.status_code == expected and KEY not in result.text
    upstream.side_effect = httpx.ConnectError(KEY)
    result = endpoint.post("/api/llm/test", json={"provider": "groq", "model": "m"}, headers=HEADERS)
    assert result.json()["error"] == "provider_unavailable" and not result.json()["ok"]
    assert KEY not in result.text


@pytest.mark.parametrize("trace,status", [(False, 200), (True, 200), (True, 401)])
def test_chat_runtime_secret(endpoint, upstream, monkeypatch, trace, status):
    snapshots = []
    original = PipelineState.to_api_response

    def capture(self, include_pase_meta=False):
        snapshots.append(self.model_dump_json())
        return original(self, include_pase_meta)

    monkeypatch.setattr(PipelineState, "to_api_response", capture)
    upstream.return_value = httpx.Response(status, json=COMPLETION if status == 200 else {"message": KEY})
    response = endpoint.post("/api/chat/query", headers=HEADERS, json={
        "query": "q", "shard_ids": ["s"], "online": True, "model": "requested",
        "llm_provider": "groq", "include_pase_meta": trace,
    })
    assert response.status_code == 200
    upstream.assert_called_once()
    assert upstream.call_args.args[0].headers["authorization"] == f"Bearer {KEY}"
    assert KEY not in response.text + str(snapshots)
    assert "api_key" not in response.text + str(snapshots)
    if not trace:
        assert response.json()["answer"] == "Answer [1]" and not snapshots
        return
    assert snapshots
    meta = response.json()["pase_meta"]
    event = meta["trace"][-1]
    assert meta["provider"] == event["provider"] == "groq"
    assert meta["fallback_used"] == event["fallback_used"] == (status == 401)
    if status == 401:
        assert event["fallback_reason"] == "provider_auth_error" and event["outcome"] == "degraded"
    else:
        assert event["model_used"] == "served"


def test_unconfigured_online_request_never_sends_evidence(upstream, monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", KEY)
    result = engine.synthesize_grounded_answer_detailed("q", CHUNKS, online=True)
    assert result["used_fallback"] and result["model_used"] is None
    assert "Retrieved evidence" in result["answer"]
    upstream.assert_not_called()


def test_successful_response_cannot_reflect_credentials(upstream):
    upstream.return_value = httpx.Response(200, json={
        "choices": [{"message": {"content": f"Bearer {KEY}"}}],
    })
    result = engine.synthesize_grounded_answer_detailed("q", CHUNKS, online=True, provider="groq", api_key=KEY)
    assert result["used_fallback"] and KEY not in str(result)


def test_configured_chat_and_retry_without_header(endpoint, upstream):
    body = {
        "query": "q", "shard_ids": ["s"], "online": True, "llm_provider": "groq",
        "model": "requested", "include_pase_meta": True, "pipeline_config": {"stage_mask": 20},
    }
    first = endpoint.post("/api/chat/query", headers=HEADERS, json=body)
    second = endpoint.post("/api/chat/query", json=body)
    assert first.json()["pase_meta"]["model_used"] == "served"
    assert second.json()["pase_meta"]["fallback_reason"] == "missing_api_key"
    assert KEY not in first.text + second.text
    upstream.assert_called_once()


def test_explicit_ollama_reports_native_retry(upstream):
    upstream.side_effect = [
        httpx.Response(404),
        httpx.Response(200, json={"model": "llama3.1:latest", "message": {"content": "answer"}}),
    ]
    result = engine.synthesize_grounded_answer_detailed("q", CHUNKS, "local-model", True, "ollama", api_key=KEY)
    assert result["model_used"] == "llama3.1:latest" and result["provider"] == "ollama"
    assert result["used_fallback"] and result["fallback_reason"] == "requested_model_unavailable"
    requests = [call.args[0] for call in upstream.call_args_list]
    assert [json.loads(req.content)["model"] for req in requests] == ["local-model", "llama3.1"]
    assert all("authorization" not in req.headers for req in requests)

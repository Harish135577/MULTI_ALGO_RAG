import asyncio
import socket
import sys
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, Mock

import httpx
import numpy as np
import pytest

BACKEND = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND))

import crawler
import ingestion
from evolution import reconcile_shard
from router import infer_topic_label, parse_pg_vector


@pytest.fixture
def upload(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr("dotenv.load_dotenv", Mock())
    monkeypatch.setitem(sys.modules, "analyzer", Mock())
    spec = spec_from_file_location("upload_api", BACKEND / "main.py")
    api = module_from_spec(spec)
    spec.loader.exec_module(api)
    conn = MagicMock()
    api.get_db_connection = Mock(return_value=conn)
    profile = SimpleNamespace(level="L0", page_strategies=[], recommended_path="NATIVE")
    api.analyze_and_extract = Mock(return_value=("Financial accounting", profile))
    api.generate_embeddings = Mock(return_value=[np.ones(384)])
    api.compute_semantic_fingerprint = Mock(return_value={"vector": np.ones(384), "entities": []})
    api.store_chunks = Mock()
    api.repair_legacy_shards = Mock()
    api.register_shard_entities = Mock()
    api.update_cskg_edges_for_shard = Mock(return_value=[])
    api.maybe_split_shard = Mock(return_value=None)
    return api, conn.cursor.return_value.__enter__.return_value


def candidate(key: str, similarity: float) -> dict:
    return dict(id=key, title=key, similarity=similarity, simCount=2, simMean=0.92,
                simM2=0.0, isEncrypted=False, version=1)


def test_auto_creation_separates_topics(upload) -> None:
    api, cur = upload
    api.record_addition = Mock()
    cur.fetchone.return_value = None
    first = api.ingest_auto("first.pdf", b"1", True)
    a = candidate(first["shard_id"], 0.92)
    cur.fetchall.side_effect = [[a], [a], [a], [a], [dict(a, similarity=0.47)]]
    second = api.ingest_auto("second.pdf", b"2", True)
    third = api.ingest_auto("third.pdf", b"3", True)
    fourth = api.ingest_auto("fourth.pdf", b"4", True)
    b = candidate(fourth["shard_id"], 0.85)
    cur.fetchall.side_effect = [[b, dict(a, similarity=0.47)], [b]]
    fifth = api.ingest_auto("fifth.pdf", b"5", True)
    assert first["action"] == fourth["action"] == "AUTO_CREATED_SHARD"
    assert second["action"] == third["action"] == fifth["action"] == "AUTO_ROUTED"
    assert first["shard_id"] == second["shard_id"] == third["shard_id"]
    assert fourth["shard_id"] == fifth["shard_id"] != first["shard_id"]
    assert infer_topic_label("A.HARISH_RESUME.pdf", "Ebcs Ebcs")[1] == "Resumes"


def test_pending_review_preserves_prototype_and_rebuild(upload) -> None:
    api, cur = upload
    target = candidate("a", 0.47)
    cur.fetchall.side_effect = [[target], [target]]
    cur.fetchone.side_effect = [None, None, {"bytes": 100}]
    result = api.ingest_auto("other.pdf", b"other", False)
    assert result["action"] == "NEEDS_REVIEW"
    updates = [call.args[0] for call in cur.execute.call_args_list if "UPDATE knowledge_shards" in call.args[0]]
    assert len(updates) == 1
    assert all(field not in updates[0] for field in ("centroid", "resultant", "simCount"))
    api.register_shard_entities.assert_not_called()
    api.maybe_split_shard.assert_not_called()
    cur.fetchall.side_effect = [[
        dict(vector_text="[1,0]", routingStatus="MANUAL", fileSize=10),
        dict(vector_text="[0,1]", routingStatus="NEEDS_REVIEW", fileSize=90),
    ]]
    reconcile_shard(cur, "a", None)
    params = cur.execute.call_args.args[1]
    assert params[0] == 2
    np.testing.assert_array_equal(parse_pg_vector(params[2]), [1, 0])
    np.testing.assert_array_equal(parse_pg_vector(params[3]), [1, 0])


def test_duplicate_skips_processing(upload) -> None:
    api, cur = upload
    cur.fetchone.return_value = {"shard_id": "a", "shard_title": "Finance"}
    api.chunk_text = Mock()
    assert api.ingest_auto("renamed.pdf", b"same", True)["action"] == "SKIPPED_DUPLICATE"
    api.analyze_and_extract.assert_not_called()
    api.chunk_text.assert_not_called()
    api.generate_embeddings.assert_not_called()
    api.compute_semantic_fingerprint.assert_not_called()


def test_single_batch_encode(monkeypatch: pytest.MonkeyPatch) -> None:
    model = Mock()
    chunks = [str(i) for i in range(65)]
    model.encode.return_value = np.ones((65, 384))
    monkeypatch.setattr(ingestion, "_embedding_model", lambda: model)
    assert len(ingestion.generate_embeddings(chunks)) == 65
    model.encode.assert_called_once_with(chunks, batch_size=32, normalize_embeddings=True)


@pytest.fixture
def rack(monkeypatch: pytest.MonkeyPatch):
    conn = MagicMock()
    cur = conn.cursor.return_value.__enter__.return_value
    cur.fetchone.return_value = dict(url="https://example.org/docs/", maxDataMb=1, maxFileSizeMb=1)
    cur.fetchall.return_value = []
    monkeypatch.setattr(crawler, "SCRAPER_API_URL", "")
    monkeypatch.setattr(socket, "getaddrinfo", Mock(return_value=[(0, 0, 0, "", ("93.184.216.34", 443))]))
    monkeypatch.setattr(crawler, "generate_embeddings", Mock(return_value=[[1.0, 0.0]]))
    monkeypatch.setattr(crawler, "execute_values", Mock())
    handler = Mock()
    client = httpx.AsyncClient
    monkeypatch.setattr(httpx, "AsyncClient", lambda **kw: client(transport=httpx.MockTransport(handler), **kw))
    return conn, handler


@pytest.mark.parametrize("external", ["", "http://scraper:8001"])
def test_html_fallback(rack, monkeypatch: pytest.MonkeyPatch, external: str) -> None:
    conn, handler = rack
    monkeypatch.setattr(crawler, "SCRAPER_API_URL", external)
    service = AsyncMock(side_effect=crawler.ScraperServiceError("unreachable"))
    monkeypatch.setattr(crawler.ScraperClient, "crawl", service)
    handler.side_effect = [
        httpx.Response(200, html="""
            <nav>Menu</nav><style>hidden</style><script>secret</script><article>First page</article>
            <a href="https://other.org/docs/">outside</a><a href="/docs2/">sibling</a>
            <a href="second">next</a><a href="third">last</a>"""),
        httpx.Response(200, html="<article>Second page</article>"),
    ]
    result = asyncio.run(crawler.crawl_rack(conn, "rack", 2))
    assert result["pages_indexed"] == 2
    assert service.await_count == int(bool(external))
    requests = [call.args[0] for call in handler.call_args_list]
    assert [r.url.path for r in requests] == ["/docs/", "/docs/second"]
    assert all(r.url.host == "93.184.216.34" and r.headers["host"] == "example.org" for r in requests)
    assert crawler.execute_values.call_count == 2
    text = crawler.execute_values.call_args_list[0].args[2][0][5]
    assert "First page" in text
    assert all(word not in text for word in ("Menu", "hidden", "secret"))


@pytest.mark.parametrize("address", ["127.0.0.1", "10.1.1.1", "169.254.169.254", "::1", "fd00::1"])
def test_nonpublic_dns_blocked(rack, address: str) -> None:
    conn, handler = rack
    socket.getaddrinfo.return_value.append((0, 0, 0, "", (address, 443)))
    with pytest.raises(crawler.CrawlError, match="SSRF"):
        asyncio.run(crawler.crawl_rack(conn, "rack"))
    handler.assert_not_called()


@pytest.mark.parametrize(("response", "reason"), [
    (httpx.Response(302, headers={"location": "http://169.254.169.254/"}), "SSRF"),
    (httpx.Response(403), "HTTP 403"),
    (httpx.Response(200, content=b"x" * 101), "size limit"),
])
def test_crawl_failure_is_bounded(rack, response: httpx.Response, reason: str) -> None:
    conn, handler = rack
    conn.cursor.return_value.__enter__.return_value.fetchone.return_value["usedBytes"] = 1024**2 - 100
    handler.return_value = response
    with pytest.raises(crawler.CrawlError, match=reason):
        asyncio.run(crawler.crawl_rack(conn, "rack"))
    assert handler.call_count == 1
    crawler.generate_embeddings.assert_not_called()


def test_external_service_preferred(rack, monkeypatch: pytest.MonkeyPatch) -> None:
    conn, handler = rack
    monkeypatch.setattr(crawler, "SCRAPER_API_URL", "http://scraper:8001")
    response = {"pages": [{"url": "https://example.org/docs/", "markdown": "External page"}]}
    service = AsyncMock(return_value=response)
    monkeypatch.setattr(crawler.ScraperClient, "crawl", service)
    assert asyncio.run(crawler.crawl_rack(conn, "rack", 3))["pages_indexed"] == 1
    assert service.await_args.kwargs["max_pages"] == 3
    handler.assert_not_called()


def test_file_cap_and_sanitized_failures(rack) -> None:
    conn, handler = rack
    config = conn.cursor.return_value.__enter__.return_value.fetchone.return_value
    config["maxFileSizeMb"] = 100 / 1024**2
    handler.return_value = httpx.Response(200, content=b"x" * 101)
    with pytest.raises(crawler.CrawlError, match="size limit"):
        asyncio.run(crawler.crawl_rack(conn, "rack"))
    handler.side_effect = httpx.ReadTimeout("sensitive URL")
    with pytest.raises(crawler.CrawlError, match="^Target request timed out[.]$"):
        asyncio.run(crawler.crawl_rack(conn, "rack"))
    socket.getaddrinfo.side_effect = socket.gaierror("sensitive hostname")
    with pytest.raises(crawler.CrawlError, match="^DNS resolution failed[.]$"):
        asyncio.run(crawler.crawl_rack(conn, "rack"))
    config["url"] = "file:///etc/hosts"
    with pytest.raises(crawler.CrawlError, match="SSRF"):
        asyncio.run(crawler.crawl_rack(conn, "rack"))

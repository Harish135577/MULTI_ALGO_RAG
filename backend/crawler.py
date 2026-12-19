import asyncio
import hashlib
import ipaddress
import json
import logging
import os
import re
import socket
import time
import uuid
from collections import deque
from datetime import datetime, timezone
from html.parser import HTMLParser
from typing import Dict, List, Optional, Set, Tuple
from urllib.parse import unquote, urljoin, parse_qsl, urlencode, urlparse, urlunparse

import httpx
import numpy as np
from psycopg2.extras import execute_values

from ingestion import analyze_and_extract, chunk_text, generate_embeddings
from scraper_client import ScraperClient, ScraperServiceError, to_rag_documents

logger = logging.getLogger("crawler")

SCRAPER_API_URL = os.getenv("SCRAPER_API_URL", "").strip()
HEADERS = {"User-Agent": "MultiAlgoRAG/1.1 (rack crawler)", "Accept-Encoding": "identity"}


# Tracking params stripped during canonicalization
STRIP_PARAMS = {
    "utm_source", "utm_medium", "utm_campaign", "utm_term",
    "utm_content", "ref", "fbclid", "gclid",
}

# Extensions handed off directly to Phase 1 DIA -> UCEL
HOSTED_DOC_EXTENSIONS = {
    "pdf", "docx", "pptx", "xlsx", "xls", "csv", "tsv", "epub", "rtf",
    "zip", "png", "jpg", "jpeg", "webp", "heic", "bmp", "tiff",
}

# Binary media blocked from wasting rack MAX DATA budget
BLOCKED_MIME_PREFIXES = ("audio/", "video/", "font/")


def vec_to_pg(vec: List[float]) -> str:
    return "[" + ",".join(f"{x:.6f}" for x in vec) + "]"


def canonicalize_url(raw_url: str) -> str:
    parsed = urlparse(raw_url.strip())
    scheme = parsed.scheme.lower() or "https"
    netloc = parsed.netloc.lower()
    path = re.sub(r"/+", "/", parsed.path) or "/"
    clean_query = [(k, v) for k, v in parse_qsl(parsed.query) if k.lower() not in STRIP_PARAMS]
    return urlunparse((scheme, netloc, path, "", urlencode(clean_query), ""))


class CrawlError(ValueError):
    """A crawl failure safe to display in the rack UI."""


def _public_address(url: str) -> str:
    try:
        target = httpx.URL(url)
        parsed = urlparse(url)
        if (parsed.scheme not in {"http", "https"} or not parsed.hostname
                or "@" in parsed.netloc or "\\" in url or "%" in parsed.netloc
                or target.host != parsed.hostname or parsed.port == 0):
            raise CrawlError("SSRF blocked: invalid target URL.")
        records = socket.getaddrinfo(target.host, target.port or 443, type=socket.SOCK_STREAM)
    except CrawlError:
        raise
    except (httpx.InvalidURL, ValueError, UnicodeError):
        raise CrawlError("Invalid crawl URL.") from None
    except OSError:
        raise CrawlError("DNS resolution failed.") from None
    if not records:
        raise CrawlError("DNS returned no addresses.")
    for record in records:
        ip = ipaddress.ip_address(record[4][0])
        if (not ip.is_global or ip.is_reserved or ip.is_multicast or ip.is_loopback
                or ip.is_link_local or str(ip) == "168.63.129.16"
                or isinstance(ip, ipaddress.IPv6Address) and (
                    ip.ipv4_mapped or ip.sixtofour or ip.teredo or ip.is_site_local
                    or ip in ipaddress.ip_network("64:ff9b::/96"))):
            raise CrawlError("SSRF blocked: target is not a public address.")
    return records[0][4][0]


def _in_scope(base: str, url: str) -> bool:
    try:
        root, target = urlparse(base), urlparse(url)
        prefix = unquote(root.path).rstrip("/")
        path = unquote(target.path)
        return (target.netloc == root.netloc and (target.scheme == root.scheme or
                (root.scheme == "http" and target.scheme == "https"))
                and "\\" not in path and "%" not in path and ".." not in path.split("/")
                and (path == prefix or path.startswith(prefix + "/")))
    except ValueError:
        return False


async def _fetch(base: str, url: str, cap: int) -> tuple[bytes, str, str]:
    try:
        async with asyncio.timeout(20), httpx.AsyncClient(
            headers=HEADERS, timeout=8, trust_env=False, follow_redirects=False,
            limits=httpx.Limits(max_keepalive_connections=0),
        ) as client:
            for _ in range(5):
                if not _in_scope(base, url):
                    raise CrawlError("SSRF blocked: redirect outside the rack host or path.")
                address = await asyncio.to_thread(_public_address, url)
                target = httpx.URL(url)
                async with client.stream(
                    "GET", target.copy_with(host=address),
                    headers={"Host": target.netloc.decode("ascii")},
                    extensions={"sni_hostname": target.host},
                ) as response:
                    if response.is_redirect and response.headers.get("location"):
                        url = urljoin(url, response.headers["location"])
                        continue
                    if not response.is_success:
                        raise CrawlError(f"Target returned HTTP {response.status_code}.")
                    mime = response.headers.get("content-type", "").split(";")[0].strip().lower()
                    if mime.startswith(BLOCKED_MIME_PREFIXES):
                        raise CrawlError("Unsupported media type.")
                    if response.headers.get("content-encoding", "identity").lower() != "identity":
                        raise CrawlError("Unsupported compressed response.")
                    length = response.headers.get("content-length", "")
                    if length.isdigit() and int(length) > cap:
                        raise CrawlError("Response exceeds the file or rack size limit.")
                    body = bytearray()
                    async for chunk in response.aiter_bytes(16384):
                        if len(body) + len(chunk) > cap:
                            raise CrawlError("Response exceeds the file or rack size limit.")
                        body.extend(chunk)
                    return bytes(body), mime, url
            raise CrawlError("Too many redirects.")
    except (TimeoutError, httpx.TimeoutException):
        raise CrawlError("Target request timed out.") from None
    except (httpx.HTTPError, httpx.InvalidURL, OSError):
        raise CrawlError("Could not connect to the target or verify TLS.") from None


class PageParser(HTMLParser):
    excluded = {"nav", "script", "style", "noscript", "footer", "header", "svg", "aside", "template"}

    def __init__(self) -> None:
        super().__init__()
        self.hidden: list[str] = []
        self.links: list[str] = []
        self.text: list[str] = []
        self.title = ""
        self.in_title = False

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in self.excluded:
            self.hidden.append(tag)
        elif tag == "title":
            self.in_title = True
        elif tag == "a" and len(self.links) < 500:
            href = dict(attrs).get("href")
            if href:
                self.links.append(href)

    def handle_endtag(self, tag: str) -> None:
        if self.hidden and self.hidden[-1] == tag:
            self.hidden.pop()
        if tag == "title":
            self.in_title = False

    def handle_data(self, data: str) -> None:
        if self.in_title:
            self.title += data.strip()
        elif not self.hidden and data.strip():
            self.text.append(data.strip())


async def _crawl_html(base: str, limit: int, remaining: int, file_cap: int) -> dict:
    queue = deque([base])
    seen = {base}
    pages = []
    used = 0
    while queue and used < remaining:
        url = queue.popleft()
        try:
            body, mime, final = await _fetch(base, url, min(file_cap, remaining - used))
        except CrawlError as exc:
            if url == base:
                raise
            pages.append({"url": url, "warning": str(exc)})
            continue
        used += len(body)
        if mime and mime not in {"text/html", "application/xhtml+xml", "text/plain"}:
            pages.append({"url": url, "warning": "Unsupported page type."})
            continue
        parser = PageParser()
        parser.feed(body.decode("utf-8", errors="replace"))
        parser.close()
        pages.append({"url": final, "title": parser.title, "markdown": " ".join(parser.text),
                      "tier_used": "BUILTIN_HTML"})
        seen.add(canonicalize_url(final))
        for href in parser.links:
            if len(seen) >= limit:
                break
            try:
                link = canonicalize_url(urljoin(final, href))
            except ValueError:
                continue
            if link not in seen and _in_scope(base, link):
                seen.add(link)
                queue.append(link)
    return {"pages": pages, "stats": {"total_bytes_downloaded": used}}


def _map_tier_to_dia(tier_used: str) -> str:
    return "W1" if tier_used == "T2_PLAYWRIGHT" else "W0"


def _compute_micro_centroids(vectors: List[List[float]], max_k: int = 3) -> List[Tuple[List[float], int]]:
    """
    Prevents centroid dilution on broad/heterogeneous sites.
    Computes up to k=3 spherical micro-centroids when dispersion is high.
    """
    if not vectors:
        return []
    mat = np.array(vectors, dtype=np.float32)
    norms = np.linalg.norm(mat, axis=1, keepdims=True)
    norms[norms == 0] = 1.0
    mat = mat / norms

    n = len(mat)
    if n < 6:
        mean_vec = mat.mean(axis=0)
        mean_vec /= max(np.linalg.norm(mean_vec), 1e-9)
        return [(mean_vec.tolist(), n)]

    # Check dispersion around single centroid
    single = mat.mean(axis=0)
    single /= max(np.linalg.norm(single), 1e-9)
    sims = mat @ single
    std_dev = float(np.std(sims))

    k = 1 if std_dev < 0.14 else min(max_k, 3)
    if k == 1:
        return [(single.tolist(), n)]

    # Lightweight Spherical K-Means (10 iterations)
    rng = np.random.default_rng(42)
    centers = mat[rng.choice(n, size=k, replace=False)].copy()
    labels = np.zeros(n, dtype=int)
    for _ in range(10):
        labels = np.argmax(mat @ centers.T, axis=1)
        for c in range(k):
            members = mat[labels == c]
            if len(members) > 0:
                new_c = members.mean(axis=0)
                centers[c] = new_c / max(np.linalg.norm(new_c), 1e-9)

    results = []
    for c in range(k):
        count = int(np.sum(labels == c))
        if count > 0:
            results.append((centers[c].tolist(), count))
    return results


def _persist_document_chunks(
    conn,
    rack_id: str,
    current_url: str,
    title: str,
    mime: str,
    dia_level: str,
    extraction_path: str,
    extracted_md: str,
    content_hash: str,
    json_ld_data: List[dict],
    fetch_ms: float,
    extra_meta: Optional[Dict] = None,
) -> Optional[List[float]]:
    """
    Chunks text, generates embeddings, and writes to document_chunks + telemetry_logs.
    Returns the first chunk's embedding vector (for micro-centroid computation), or None if skipped.
    """
    chunks = chunk_text(extracted_md)
    if not chunks:
        return None

    embeddings = generate_embeddings(chunks)
    now = datetime.now(timezone.utc)

    base_meta = {
        "source_url": current_url,
        "title": title,
        "mime_type": mime,
        "dia_level": dia_level,
        "content_hash": content_hash,
        "scraped_at": now.isoformat(),
        "json_ld": json_ld_data[:2] if json_ld_data else [],
    }
    if extra_meta:
        base_meta.update(extra_meta)

    chunk_rows = [
        (
            str(uuid.uuid4()),
            None,
            None,
            rack_id,
            idx,
            content,
            vec_to_pg(vec),
            json.dumps(base_meta),
            content_hash,
            now,
        )
        for idx, (content, vec) in enumerate(zip(chunks, embeddings))
    ]

    with conn.cursor() as cur:
        execute_values(
            cur,
            '''
            INSERT INTO document_chunks
            (id, "documentId", "shardId", "rackId", "chunkIndex", content, embedding, metadata, "contentHash", "createdAt")
            VALUES %s;
            ''',
            chunk_rows,
            template="(%s, %s, %s, %s, %s, %s, %s::vector, %s::jsonb, %s, %s)",
        )
        cur.execute(
            '''
            INSERT INTO telemetry_logs
            (id, event_type, filename, dia_level, extraction_path, ocr_pages, dia_ms, extraction_ms, routing_ms, chunks_created)
            VALUES (%s, 'WEB_CRAWL', %s, %s, %s, 0, 0.0, %s, 0.0, %s);
            ''',
            (str(uuid.uuid4()), current_url[:240], dia_level, extraction_path, round(fetch_ms, 2), len(chunks)),
        )
        conn.commit()

    return embeddings[0]


async def crawl_rack(conn, rack_id: str, max_pages_safety: int = 40) -> dict:
    """Index a hosted document or a bounded set of pages from one rack."""
    if not 1 <= max_pages_safety <= 40:
        raise CrawlError("Page limit must be between 1 and 40.")
    with conn.cursor() as cur:
        cur.execute('SELECT * FROM scraping_racks WHERE id = %s;', (rack_id,))
        rack = cur.fetchone()
        if not rack:
            raise CrawlError("Scraping Rack not found.")

        cur.execute(
            'SELECT DISTINCT "contentHash" FROM document_chunks WHERE "rackId" = %s AND "contentHash" IS NOT NULL;',
            (rack_id,),
        )
        existing_hashes: Set[str] = {row["contentHash"] for row in cur.fetchall() if row.get("contentHash")}

    try:
        if urlparse(rack["url"]).scheme not in {"http", "https"}:
            raise CrawlError("SSRF blocked: only HTTP and HTTPS are allowed.")
        base_url = canonicalize_url(rack["url"])
    except CrawlError:
        raise
    except ValueError:
        raise CrawlError("Invalid rack URL.") from None

    max_data_mb = float(rack.get("maxDataMb", 500))
    max_file_mb = float(rack.get("maxFileSizeMb", 10))
    max_data_bytes = int(max_data_mb * 1024 * 1024)
    max_file_bytes = int(max_file_mb * 1024 * 1024)
    used_bytes = int(rack.get("usedBytes") or rack.get("used_bytes") or rack.get("usedbytes") or 0)

    if max_file_bytes <= 0:
        raise CrawlError("The rack file limit must be positive.")
    remaining_bytes = max_data_bytes - used_bytes
    if remaining_bytes <= 0:
        return {
            "rack_id": rack_id,
            "pages_indexed": 0,
            "pages_skipped": 0,
            "used_mb": round(used_bytes / (1024 * 1024), 2),
            "web_dia_breakdown": {"W0": 0, "W1": 0, "W2": 0},
            "micro_centroids_stored": 0,
            "warning": "Rack MAX DATA budget exhausted.",
        }

    pages_indexed = 0
    pages_skipped = 0
    w0_count = 0
    w1_count = 0
    w2_count = 0
    all_page_vectors: List[List[float]] = []
    warning: Optional[str] = None

    ext = urlparse(base_url).path.lower().rsplit(".", 1)[-1] if "." in urlparse(base_url).path else ""

    if ext in HOSTED_DOC_EXTENSIONS:
        from analyzer import QuarantineError

        t0 = time.perf_counter()
        body, mime, _ = await _fetch(base_url, base_url, min(max_file_bytes, remaining_bytes))
        used_bytes += len(body)
        try:
            fname = urlparse(base_url).path.split("/")[-1] or f"download.{ext}"
            extracted_md, doc_profile = await asyncio.to_thread(analyze_and_extract, body, fname)
            warning = doc_profile.warning
            extracted_md = (extracted_md or "").replace("\x00", "").strip()
            if not extracted_md:
                pages_skipped += 1
            else:
                content_hash = hashlib.sha256(extracted_md.encode("utf-8")).hexdigest()
                if content_hash in existing_hashes:
                    pages_skipped += 1
                else:
                    fetch_ms = (time.perf_counter() - t0) * 1000.0
                    vec = await asyncio.to_thread(
                        _persist_document_chunks,
                        conn=conn,
                        rack_id=rack_id,
                        current_url=base_url,
                        title=fname,
                        mime=mime,
                        dia_level=doc_profile.level,
                        extraction_path=mime,
                        extracted_md=extracted_md,
                        content_hash=content_hash,
                        json_ld_data=[],
                        fetch_ms=fetch_ms,
                    )
                    if vec is not None:
                        all_page_vectors.append(vec)
                        existing_hashes.add(content_hash)
                        pages_indexed += 1
                        w0_count += 1
        except QuarantineError:
            w2_count += 1
            pages_skipped += 1
            warning = "Document quarantined during extraction."

    else:
        t0 = time.perf_counter()
        crawl_response = None
        if SCRAPER_API_URL:
            try:
                await asyncio.wait_for(asyncio.to_thread(_public_address, base_url), timeout=8)
            except TimeoutError:
                raise CrawlError("DNS lookup timed out.") from None
            try:
                crawl_response = await ScraperClient(base_url=SCRAPER_API_URL).crawl(
                    url=base_url,
                    max_pages=max_pages_safety,
                    max_data_mb=remaining_bytes / (1024 * 1024),
                    max_file_size_mb=max_file_mb,
                    allow_playwright_fallback=True,
                )
            except (ScraperServiceError, httpx.HTTPError, httpx.InvalidURL, json.JSONDecodeError):
                logger.info("External scraper unavailable, using local HTML extraction")
        local = crawl_response is None
        if local:
            crawl_response = await _crawl_html(base_url, max_pages_safety, remaining_bytes, max_file_bytes)

        total_fetch_ms = (time.perf_counter() - t0) * 1000.0
        documents, skipped = to_rag_documents(crawl_response, existing_hashes=existing_hashes)
        stats = crawl_response.get("stats", {})
        downloaded = int(stats.get("total_bytes_downloaded", 0))
        if not local:
            text_bytes = sum(len(doc["text"].encode("utf-8")) for doc in documents)
            downloaded = max(downloaded, text_bytes)
        if not 0 <= downloaded <= remaining_bytes:
            raise CrawlError("Scraper exceeded the rack size limit.")
        used_bytes += downloaded

        pages_skipped += len(skipped)
        w2_count += len(skipped)

        per_page_ms = total_fetch_ms / max(len(documents), 1)
        for doc in documents[:max_pages_safety]:
            extracted_md = doc["text"].replace("\x00", "").strip()
            if not extracted_md:
                pages_skipped += 1
                w2_count += 1
                continue

            meta = doc["metadata"]
            current_url = canonicalize_url(meta.get("source_url") or base_url)
            if len(extracted_md.encode("utf-8")) > max_file_bytes or not _in_scope(base_url, current_url):
                pages_skipped += 1
                continue
            title = meta.get("title") or current_url
            tier_used = meta.get("tier_used") or "T1_CURL_CFFI"
            dia_level = _map_tier_to_dia(tier_used)
            content_hash = meta.get("content_hash") or hashlib.sha256(extracted_md.encode("utf-8")).hexdigest()

            if content_hash in existing_hashes:
                pages_skipped += 1
                continue

            vec = await asyncio.to_thread(
                _persist_document_chunks,
                conn=conn,
                rack_id=rack_id,
                current_url=current_url,
                title=title,
                mime="text/markdown",
                dia_level=dia_level,
                extraction_path=tier_used,
                extracted_md=extracted_md,
                content_hash=content_hash,
                json_ld_data=meta.get("json_ld") or [],
                fetch_ms=per_page_ms,
                extra_meta={"tier_used": tier_used},
            )
            if vec is not None:
                all_page_vectors.append(vec)
                existing_hashes.add(content_hash)
                pages_indexed += 1
                if dia_level == "W1":
                    w1_count += 1
                else:
                    w0_count += 1

        if pages_indexed == 0 and skipped:
            reason = skipped[0].get("reason")
            if reason == "duplicate_content_hash":
                warning = "Content already indexed."
            elif local and reason != "empty_markdown":
                warning = reason
            else:
                warning = "No readable page content found."

    now = datetime.now(timezone.utc)
    micro_centroids = _compute_micro_centroids(all_page_vectors, max_k=3)

    with conn.cursor() as cur:
        cur.execute(
            '''
            UPDATE scraping_racks
            SET "usedBytes" = %s,
                "dataUsedMb" = %s,
                "pagesIndexed" = "pagesIndexed" + %s,
                "lastCrawledAt" = %s,
                "updatedAt" = %s
            WHERE id = %s;
            ''',
            (used_bytes, used_bytes / (1024 * 1024), pages_indexed, now, now, rack_id),
        )
        if micro_centroids:
            cur.execute('DELETE FROM rack_centroids WHERE "rackId" = %s;', (rack_id,))
            for c_vec, _c_count in micro_centroids:
                cur.execute(
                    '''
                    INSERT INTO rack_centroids
                    (id, "rackId", centroid, "createdAt", "updatedAt")
                    VALUES (%s, %s, %s::vector, %s, %s);
                    ''',
                    (str(uuid.uuid4()), rack_id, vec_to_pg(c_vec), now, now),
                )
        conn.commit()

    result = {
        "rack_id": rack_id,
        "pages_indexed": pages_indexed,
        "pages_skipped": pages_skipped,
        "used_mb": round(used_bytes / (1024 * 1024), 2),
        "web_dia_breakdown": {"W0": w0_count, "W1": w1_count, "W2": w2_count},
        "micro_centroids_stored": len(micro_centroids),
    }
    if warning or not pages_indexed:
        result["warning"] = warning or "No new readable content found."
    return result
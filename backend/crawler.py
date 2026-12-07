import asyncio
import hashlib
import ipaddress
import json
import logging
import math
import re
import socket
import time
import uuid
from collections import deque
from datetime import datetime, timezone
from typing import Dict, List, Optional, Set, Tuple
from urllib.parse import parse_qsl, urlencode, urljoin, urlparse, urlunparse

import httpx
import numpy as np
import trafilatura
from bs4 import BeautifulSoup
from psycopg2.extras import execute_values

from analyzer import QuarantineError
from ingestion import analyze_and_extract, chunk_text, generate_embeddings

logger = logging.getLogger("crawler")

# Tracking params stripped during canonicalization
STRIP_PARAMS = {"utm_source", "utm_medium", "utm_campaign", "utm_term", "utm_content", "ref", "fbclid", "gclid"}

# Extensions handed off directly to Phase 1 DIA -> UCEL
HOSTED_DOC_EXTENSIONS = {
    "pdf", "docx", "pptx", "xlsx", "xls", "csv", "tsv", "epub", "rtf",
    "zip", "png", "jpg", "jpeg", "webp", "heic", "bmp", "tiff"
}

# Binary media blocked from wasting rack MAX DATA budget
BLOCKED_MIME_PREFIXES = ("audio/", "video/", "font/", "application/octet-stream")

SPA_MARKERS = ('id="root"></div>', "id='root'></div>", 'id="__next"></div>', 'id="app"></div>')


def vec_to_pg(vec: List[float]) -> str:
    return "[" + ",".join(f"{x:.6f}" for x in vec) + "]"


def canonicalize_url(raw_url: str) -> str:
    parsed = urlparse(raw_url.strip())
    scheme = parsed.scheme.lower() or "https"
    netloc = parsed.netloc.lower()
    path = re.sub(r"/+", "/", parsed.path) or "/"
    if path != "/" and path.endswith("/"):
        path = path[:-1]
    clean_query = [(k, v) for k, v in parse_qsl(parsed.query) if k.lower() not in STRIP_PARAMS]
    return urlunparse((scheme, netloc, path, "", urlencode(clean_query), ""))


def is_safe_url(url: str) -> Tuple[bool, str]:
    """SSRF Guardrail: blocks localhost, loopback, link-local, and private RFC1918 IPs."""
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https"):
        return False, f"Blocked scheme: {parsed.scheme}"
    hostname = parsed.hostname
    if not hostname:
        return False, "Missing hostname"
    if hostname in ("localhost", "127.0.0.1", "0.0.0.0", "::1"):
        return False, "Blocked loopback host"
    try:
        ip_str = socket.gethostbyname(hostname)
        ip_obj = ipaddress.ip_address(ip_str)
        if ip_obj.is_private or ip_obj.is_loopback or ip_obj.is_link_local or ip_obj.is_reserved:
            return False, f"Blocked private/reserved IP: {ip_str}"
    except Exception as e:
        return False, f"DNS resolution failed: {e}"
    return True, "OK"


def extract_json_ld(html: str) -> List[dict]:
    soup = BeautifulSoup(html, "lxml")
    results = []
    for tag in soup.find_all("script", attrs={"type": "application/ld+json"}):
        try:
            data = json.loads(tag.string or "")
            results.append(data)
        except Exception:
            continue
    return results


def extract_links_and_title(html: str, base_url: str, allowed_domain: str) -> Tuple[str, List[str]]:
    soup = BeautifulSoup(html, "lxml")
    title = (soup.title.string.strip() if soup.title and soup.title.string else base_url)
    links: List[str] = []
    for a in soup.find_all("a", href=True):
        href = a["href"].strip()
        if href.startswith(("mailto:", "javascript:", "tel:", "#")):
            continue
        full_url = canonicalize_url(urljoin(base_url, href))
        if urlparse(full_url).netloc.lower() == allowed_domain:
            links.append(full_url)
    return title, links


def needs_js_rendering(raw_html: str, extracted_md: str) -> bool:
    """W0 -> W1 Trigger: post-trafilatura density < 200 chars OR empty SPA mount shell."""
    cleaned_len = len((extracted_md or "").strip())
    if cleaned_len < 200:
        return True
    lower_html = raw_html.lower()
    if any(marker in lower_html for marker in SPA_MARKERS) and cleaned_len < 400:
        return True
    return False


async def fetch_with_playwright(url: str, timeout_ms: int = 15000) -> str:
    """W1 Fallback: Headless Chromium render for JS/SPA pages."""
    from playwright.async_api import async_playwright
    async with async_playwright() as p:
        browser = await p.chromium.launch(headless=True)
        try:
            page = await browser.new_page()
            await page.goto(url, wait_until="networkidle", timeout=timeout_ms)
            html = await page.content()
            return html
        finally:
            await browser.close()


async def stream_fetch_url(
    client: httpx.AsyncClient,
    url: str,
    max_file_bytes: int,
    remaining_rack_bytes: int,
) -> Tuple[Optional[bytes], str, int, Optional[str]]:
    """
    Enforces MAX FILE SIZE and MAX DATA live during streaming so chunked HTTP
    responses cannot bypass rack budgets.
    Returns: (body_bytes, mime_type, status_code, error_reason)
    """
    byte_cap = min(max_file_bytes, remaining_rack_bytes)
    if byte_cap <= 0:
        return None, "", 0, "Rack MAX DATA budget exhausted"

    # 1. Optimistic HEAD fast-reject (ignored if server returns 405/403)
    try:
        head_resp = await client.head(url, follow_redirects=True, timeout=8.0)
        cl = head_resp.headers.get("content-length")
        if cl and cl.isdigit() and int(cl) > byte_cap:
            return None, head_resp.headers.get("content-type", ""), head_resp.status_code, (
                f"Skipped via HEAD: {int(cl)} bytes exceeds cap ({byte_cap} bytes)"
            )
    except Exception:
        pass

    # 2. Streaming GET with hard byte-counter abort
    try:
        async with client.stream("GET", url, follow_redirects=True, timeout=15.0) as resp:
            status = resp.status_code
            mime = (resp.headers.get("content-type") or "text/html").split(";")[0].strip().lower()

            if status in (403, 429):
                return None, mime, status, f"HTTP {status} (Bot/Rate-Limit Blocked)"
            if status >= 400:
                return None, mime, status, f"HTTP {status}"
            if mime.startswith(BLOCKED_MIME_PREFIXES):
                return None, mime, status, f"Blocked media MIME: {mime}"

            buf = bytearray()
            async for chunk in resp.aiter_bytes(chunk_size=16384):
                buf.extend(chunk)
                if len(buf) > byte_cap:
                    return None, mime, status, f"Aborted mid-stream: exceeded {byte_cap} bytes cap"

            return bytes(buf), mime, status, None
    except Exception as e:
        return None, "", 0, f"Fetch error: {str(e)}"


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


async def crawl_rack(conn, rack_id: str, max_pages_safety: int = 40) -> dict:
    """
    Executes a budget-enforced Web-DIA crawl for a single Scraping Rack.
    Stores Clean Markdown in document_chunks.content and provenance in JSONB metadata.
    """
    with conn.cursor() as cur:
        cur.execute('SELECT * FROM scraping_racks WHERE id = %s;', (rack_id,))
        rack = cur.fetchone()
        if not rack:
            raise ValueError("Scraping Rack not found.")

    base_url = canonicalize_url(rack["url"])
    safe, reason = is_safe_url(base_url)
    if not safe:
        raise ValueError(f"SSRF Block: {reason}")

    allowed_domain = urlparse(base_url).netloc.lower()
    max_data_bytes = int(float(rack["maxDataMb"]) * 1024 * 1024)
    max_file_bytes = int(float(rack["maxFileSizeMb"]) * 1024 * 1024)
    used_bytes = int(rack["usedBytes"] or 0)

    queue = deque([base_url])
    visited: Set[str] = set()
    pages_indexed = 0
    pages_skipped = 0
    w0_count = 0
    w1_count = 0
    w2_count = 0
    all_page_vectors: List[List[float]] = []

    headers = {"User-Agent": "MultiAlgoRAG-WebDIA/2.0 (+research-crawler)"}

    async with httpx.AsyncClient(headers=headers) as client:
        while queue and pages_indexed < max_pages_safety and used_bytes < max_data_bytes:
            current_url = queue.popleft()
            if current_url in visited:
                continue
            visited.add(current_url)

            safe_u, _ = is_safe_url(current_url)
            if not safe_u:
                continue

            t0 = time.perf_counter()
            remaining = max_data_bytes - used_bytes
            body, mime, status, err = await stream_fetch_url(client, current_url, max_file_bytes, remaining)

            if err or body is None:
                w2_count += 1
                pages_skipped += 1
                logger.info(f"[W2 SKIP] {current_url} -> {err}")
                continue

            used_bytes += len(body)
            ext = urlparse(current_url).path.lower().rsplit(".", 1)[-1] if "." in urlparse(current_url).path else ""
            dia_level = "W0"
            title = current_url
            json_ld_data: List[dict] = []
            extracted_md = ""

            # 1. Hosted Document Hand-off -> Phase 1 DIA + UCEL
            if ext in HOSTED_DOC_EXTENSIONS or mime in ("application/pdf", "application/zip"):
                try:
                    fname = urlparse(current_url).path.split("/")[-1] or f"download.{ext or 'pdf'}"
                    extracted_md, doc_profile = analyze_and_extract(body, fname)
                    dia_level = doc_profile.level
                    title = fname
                except QuarantineError as qe:
                    w2_count += 1
                    pages_skipped += 1
                    logger.info(f"[L4 QUARANTINE] {current_url} -> {qe.reason}")
                    continue

            # 2. Structured Data (JSON / XML / YAML / Plain Text / Markdown)
            elif mime in ("application/json", "application/xml", "text/xml", "text/plain", "text/markdown", "application/x-yaml", "text/yaml"):
                decoded = body.decode("utf-8", errors="ignore").replace("\x00", "")
                extracted_md = f"# {current_url}\n\n```text\n{decoded}\n```"
                w0_count += 1

            # 3. Standard Web Pages (HTML / XHTML) -> W0 + W1 Playwright Fallback
            else:
                raw_html = body.decode("utf-8", errors="ignore").replace("\x00", "")
                title, discovered_links = extract_links_and_title(raw_html, current_url, allowed_domain)
                for link in discovered_links:
                    if link not in visited:
                        queue.append(link)

                json_ld_data = extract_json_ld(raw_html)
                extracted_md = trafilatura.extract(
                    raw_html,
                    output_format="markdown",
                    include_tables=True,
                    include_links=False,
                ) or ""

                if needs_js_rendering(raw_html, extracted_md):
                    try:
                        rendered_html = await fetch_with_playwright(current_url)
                        extracted_md = trafilatura.extract(
                            rendered_html,
                            output_format="markdown",
                            include_tables=True,
                            include_links=False,
                        ) or extracted_md
                        dia_level = "W1"
                        w1_count += 1
                    except Exception as pe:
                        logger.warning(f"[W1 Fallback Failed] {current_url}: {pe}")
                        w0_count += 1
                else:
                    w0_count += 1

            extracted_md = extracted_md.replace("\x00", "").strip()
            if len(extracted_md) < 50:
                pages_skipped += 1
                continue

            # SHA-256 Deduplication per Rack
            content_hash = hashlib.sha256(extracted_md.encode("utf-8")).hexdigest()
            with conn.cursor() as cur:
                cur.execute(
                    'SELECT id FROM document_chunks WHERE "rackId" = %s AND "contentHash" = %s LIMIT 1;',
                    (rack_id, content_hash),
                )
                if cur.fetchone():
                    pages_skipped += 1
                    continue

            chunks = chunk_text(extracted_md, chunk_size=500, overlap=80)
            if not chunks:
                continue

            embeddings = generate_embeddings(chunks)
            all_page_vectors.append(embeddings[0])
            now = datetime.now(timezone.utc)
            fetch_ms = (time.perf_counter() - t0) * 1000.0

            base_meta = {
                "source_url": current_url,
                "title": title,
                "mime_type": mime,
                "dia_level": dia_level,
                "content_hash": content_hash,
                "scraped_at": now.isoformat(),
                "json_ld": json_ld_data[:2] if json_ld_data else [],
            }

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
                    (str(uuid.uuid4()), current_url[:240], dia_level, mime, round(fetch_ms, 2), len(chunks)),
                )
                conn.commit()

            pages_indexed += 1

    # Update Rack Stats & Micro-Centroids (k <= 3)
    now = datetime.now(timezone.utc)
    micro_centroids = _compute_micro_centroids(all_page_vectors, max_k=3)

    with conn.cursor() as cur:
        cur.execute(
            '''
            UPDATE scraping_racks
            SET "usedBytes" = %s,
                "pagesIndexed" = "pagesIndexed" + %s,
                "lastCrawledAt" = %s,
                "updatedAt" = %s
            WHERE id = %s;
            ''',
            (used_bytes, pages_indexed, now, now, rack_id),
        )
        if micro_centroids:
            cur.execute('DELETE FROM rack_centroids WHERE "rackId" = %s;', (rack_id,))
            for c_idx, (c_vec, c_count) in enumerate(micro_centroids):
                cur.execute(
                    '''
                    INSERT INTO telemetry_logs
                    (id, event_type, filename, dia_level, extraction_path, ocr_pages, dia_ms, extraction_ms, routing_ms, chunks_created)
                    VALUES (%s, 'WEB_CRAWL', %s, %s, %s, 0, 0.0, %s, 0.0, %s);
                    ''',
                    (str(uuid.uuid4()), current_url[:240], dia_level, mime, round(fetch_ms, 2), len(chunks)),
                )
        conn.commit()

    return {
        "rack_id": rack_id,
        "pages_indexed": pages_indexed,
        "pages_skipped": pages_skipped,
        "used_mb": round(used_bytes / (1024 * 1024), 2),
        "web_dia_breakdown": {"W0": w0_count, "W1": w1_count, "W2": w2_count},
        "micro_centroids_stored": len(micro_centroids),
    }
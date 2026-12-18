import hashlib
import ipaddress
import json
import logging
import os
import re
import socket
import time
import uuid
from datetime import datetime, timezone
from typing import Dict, List, Optional, Set, Tuple
from urllib.parse import parse_qsl, urlencode, urlparse, urlunparse

import httpx
import numpy as np
from psycopg2.extras import execute_values

from analyzer import QuarantineError
from ingestion import analyze_and_extract, chunk_text, generate_embeddings
from scraper_client import ScraperClient, ScraperServiceError, to_rag_documents

logger = logging.getLogger("crawler")

SCRAPER_API_URL = os.getenv("SCRAPER_API_URL", "http://127.0.0.1:8001")

# Standard browser headers used only for direct hosted-document downloads (PDF/DOCX/etc.)
BROWSER_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/131.0.0.0 Safari/537.36"
    ),
    "Accept": "*/*",
    "Accept-Language": "en-US,en;q=0.9",
}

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
BLOCKED_MIME_PREFIXES = ("audio/", "video/", "font/", "application/octet-stream")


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


def _map_tier_to_dia(tier_used: str) -> str:
    """Maps microservice tiers (T1_CURL_CFFI / T2_PLAYWRIGHT) to Web-DIA labels (W0 / W1)."""
    if tier_used == "T2_PLAYWRIGHT":
        return "W1"
    return "W0"


async def _stream_fetch_hosted_doc(
    url: str,
    max_file_bytes: int,
    remaining_rack_bytes: int,
) -> Tuple[Optional[bytes], str, int, Optional[str]]:
    """
    Budget-enforced streaming download for direct hosted documents (PDF, DOCX, ZIP, images)
    handed off to Phase 1 DIA -> UCEL.
    """
    byte_cap = min(max_file_bytes, remaining_rack_bytes)
    if byte_cap <= 0:
        return None, "", 0, "Rack MAX DATA budget exhausted"

    async with httpx.AsyncClient(headers=BROWSER_HEADERS) as client:
        try:
            head_resp = await client.head(url, follow_redirects=True, timeout=8.0)
            cl = head_resp.headers.get("content-length")
            if cl and cl.isdigit() and int(cl) > byte_cap:
                return None, head_resp.headers.get("content-type", ""), head_resp.status_code, (
                    f"Skipped via HEAD: {int(cl)} bytes exceeds cap ({byte_cap} bytes)"
                )
        except Exception:
            pass

        try:
            async with client.stream("GET", url, follow_redirects=True, timeout=20.0) as resp:
                status = resp.status_code
                mime = (resp.headers.get("content-type") or "application/octet-stream").split(";")[0].strip().lower()

                if status in (403, 429) or resp.headers.get("x-amzn-waf-action"):
                    return None, mime, status, f"FIREWALL_BLOCK: HTTP {status} (Bot/WAF Protected)"
                if status >= 400:
                    return None, mime, status, f"HTTP {status}"
                if mime.startswith(BLOCKED_MIME_PREFIXES) and mime != "application/octet-stream":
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
    chunks = chunk_text(extracted_md, chunk_size=500, overlap=80)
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
    """
    Executes a budget-enforced Web-DIA crawl for a single Scraping Rack:
      - Direct hosted documents (PDF/DOCX/XLSX/ZIP/images) -> Phase 1 DIA + UCEL.
      - Standard web pages & SPAs -> Delegated to standalone web-scraper-api (:8001).
    Stores Clean Markdown in document_chunks.content and micro-centroids in rack_centroids.
    """
    with conn.cursor() as cur:
        cur.execute('SELECT * FROM scraping_racks WHERE id = %s;', (rack_id,))
        rack = cur.fetchone()
        if not rack:
            raise ValueError("Scraping Rack not found.")

        cur.execute(
            'SELECT DISTINCT "contentHash" FROM document_chunks WHERE "rackId" = %s AND "contentHash" IS NOT NULL;',
            (rack_id,),
        )
        existing_hashes: Set[str] = {row["contentHash"] for row in cur.fetchall() if row.get("contentHash")}

    base_url = canonicalize_url(rack["url"])
    safe, reason = is_safe_url(base_url)
    if not safe:
        raise ValueError(f"SSRF Block: {reason}")

    max_data_mb = float(rack.get("maxDataMb") or rack.get("max_data_mb") or rack.get("maxdatamb") or 500)
    max_file_mb = float(rack.get("maxFileSizeMb") or rack.get("max_file_size_mb") or rack.get("maxfilesizemb") or 10)
    max_data_bytes = int(max_data_mb * 1024 * 1024)
    max_file_bytes = int(max_file_mb * 1024 * 1024)
    used_bytes = int(rack.get("usedBytes") or rack.get("used_bytes") or rack.get("usedbytes") or 0)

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
    firewall_warning: Optional[str] = None

    ext = urlparse(base_url).path.lower().rsplit(".", 1)[-1] if "." in urlparse(base_url).path else ""

    # ------------------------------------------------------------------
    # PATH A: Direct Hosted Document -> Phase 1 DIA + UCEL
    # ------------------------------------------------------------------
    if ext in HOSTED_DOC_EXTENSIONS:
        t0 = time.perf_counter()
        body, mime, _status, err = await _stream_fetch_hosted_doc(base_url, max_file_bytes, remaining_bytes)
        if err or body is None:
            w2_count += 1
            pages_skipped += 1
            logger.info("[W2 SKIP] %s -> %s", base_url, err)
            if err and err.startswith("FIREWALL_BLOCK"):
                firewall_warning = (
                    f"Target site blocked automated download ({err.replace('FIREWALL_BLOCK: ', '')})."
                )
        else:
            used_bytes += len(body)
            try:
                fname = urlparse(base_url).path.split("/")[-1] or f"download.{ext}"
                extracted_md, doc_profile = analyze_and_extract(body, fname)
                extracted_md = (extracted_md or "").replace("\x00", "").strip()
                if len(extracted_md) < 50:
                    pages_skipped += 1
                else:
                    content_hash = hashlib.sha256(extracted_md.encode("utf-8")).hexdigest()
                    if content_hash in existing_hashes:
                        pages_skipped += 1
                    else:
                        fetch_ms = (time.perf_counter() - t0) * 1000.0
                        vec = _persist_document_chunks(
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
            except QuarantineError as qe:
                w2_count += 1
                pages_skipped += 1
                logger.info("[L4 QUARANTINE] %s -> %s", base_url, qe.reason)
                firewall_warning = f"Document quarantined by Phase 1 DIA: {qe.reason}"

    # ------------------------------------------------------------------
    # PATH B: Standard Web Pages & SPAs -> web-scraper-api Microservice (:8001)
    # ------------------------------------------------------------------
    else:
        t0 = time.perf_counter()
        remaining_mb = max(0.0, remaining_bytes / (1024 * 1024))
        scraper_client = ScraperClient(base_url=SCRAPER_API_URL)

        try:
            crawl_response = await scraper_client.crawl(
                url=base_url,
                max_pages=max_pages_safety,
                max_data_mb=remaining_mb,
                max_file_size_mb=max_file_mb,
                allow_playwright_fallback=True,
            )
        except ScraperServiceError as exc:
            logger.error("Microservice crawl failed: %s", exc)
            raise RuntimeError(
                f"Could not reach web-scraper-api at {SCRAPER_API_URL}. "
                "Make sure port 8001 is running."
            ) from exc

        total_fetch_ms = (time.perf_counter() - t0) * 1000.0
        documents, skipped = to_rag_documents(crawl_response, existing_hashes=existing_hashes)
        stats = crawl_response.get("stats", {})
        used_bytes += int(stats.get("total_bytes_downloaded", 0))

        pages_skipped += len(skipped)
        w2_count += len(skipped)

        per_page_ms = total_fetch_ms / max(len(documents), 1)
        for doc in documents:
            extracted_md = doc["text"].replace("\x00", "").strip()
            if len(extracted_md) < 50:
                pages_skipped += 1
                w2_count += 1
                continue

            meta = doc["metadata"]
            current_url = canonicalize_url(meta.get("source_url") or base_url)
            title = meta.get("title") or current_url
            tier_used = meta.get("tier_used") or "T1_CURL_CFFI"
            dia_level = _map_tier_to_dia(tier_used)
            content_hash = meta.get("content_hash") or hashlib.sha256(extracted_md.encode("utf-8")).hexdigest()

            if content_hash in existing_hashes:
                pages_skipped += 1
                continue

            vec = _persist_document_chunks(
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
            firewall_warning = skipped[0].get("reason")

    # ------------------------------------------------------------------
    # Update Rack Stats & Micro-Centroids (k <= 3)
    # ------------------------------------------------------------------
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
    if firewall_warning:
        result["warning"] = firewall_warning
    return result
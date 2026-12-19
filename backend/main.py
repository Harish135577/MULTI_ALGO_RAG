import os
from dotenv import load_dotenv
load_dotenv(dotenv_path="../.env")

import asyncio
import csv
import io
import json
import time
import uuid
from contextlib import closing
from datetime import datetime, timezone
from typing import List, Optional

import numpy as np
import psycopg2
from psycopg2.extras import RealDictCursor, execute_values
from fastapi import FastAPI, Header, HTTPException, UploadFile, File, Form
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, ValidationError, field_validator

import llm_engine

from analyzer import QuarantineError
from chat_store import ChatStore, DEFAULT_TITLE, Exchange
from core.adapters import SearchSession, build_default_gas2_orchestrator
from core.compatibility import PipelineSelectionError
from core.contracts import CompatibilityLevel, ErrorCategory, PipelineConfig, PipelineState
from core.orchestrator import RunStatus
from crawler import CrawlError, crawl_rack
from cskg import (
    rebuild_shard_entities,
    register_shard_entities,
    update_cskg_edges_for_shard,
    get_full_cskg,
)
from evolution import maybe_split_shard, reconcile_shard, record_addition
from ingestion import analyze_and_extract, chunk_text, generate_embeddings
from retrieval import run_gas2_retrieval, synthesize_grounded_answer
from router import (
    HIGH_CONFIDENCE,
    MERGE_THRESHOLD,
    TAU_0,
    compute_file_hash,
    parse_pg_vector,
    canonical_document_vector,
    generate_shard_centroid_from_text,
    infer_topic_label,
    select_best_candidate_shard,
)
from sfe import compute_semantic_fingerprint

DATABASE_URL = os.getenv("DATABASE_URL")

app = FastAPI(title="S-MRAG Multi-Algo Engine")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:3000"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


def get_db_connection():
    try:
        return psycopg2.connect(DATABASE_URL, cursor_factory=RealDictCursor)
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Database connection failed: {str(e)}")


def vec_to_pg(vec: list[float]) -> str:
    return "[" + ",".join(map(str, vec)) + "]"


def log_telemetry(cur, event_type: str, filename: str, dia_level: str, path: str,
                  ocr_pages: int, dia_ms: float, ext_ms: float, route_ms: float, chunks: int):
    cur.execute(
        '''
        INSERT INTO telemetry_logs
        (id, event_type, filename, dia_level, extraction_path, ocr_pages, dia_ms, extraction_ms, routing_ms, chunks_created)
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s);
        ''',
        (str(uuid.uuid4()), event_type, filename, dia_level, path, ocr_pages,
         round(dia_ms, 2), round(ext_ms, 2), round(route_ms, 2), chunks)
    )


def log_quarantine(cur, filename: str, file_type: str, file_size: int, reason: str):
    cur.execute(
        '''
        INSERT INTO quarantine_queue (id, filename, "fileType", "fileSize", "diaLevel", reason)
        VALUES (%s, %s, %s, %s, 'L4', %s);
        ''',
        (str(uuid.uuid4()), filename, file_type, file_size, reason)
    )


class ShardCreate(BaseModel):
    title: str
    category: str
    isEncrypted: bool = False


class ShardUpdate(BaseModel):
    title: Optional[str] = None
    isEncrypted: Optional[bool] = None


class DocumentCopyRequest(BaseModel):
    target_shard_id: str


class CreateRackRequest(BaseModel):
    name: str
    url: str
    maxDataMb: float = 500.0
    maxFileSizeMb: float = 10.0
    outputFormat: str = "Markdown (.md)"


class ChatQueryRequest(BaseModel):
    query: str
    rack_ids: List[str] = []
    shard_ids: List[str] = []
    model: str = "llama3-8b"
    online: bool = False
    llm_provider: str | None = None
    llm_base_url: str | None = None
    top_k: int = 5


class ChatChanges(BaseModel):
    title: str | None = None
    shard_ids: list[str] | None = None
    rack_ids: list[str] | None = None

    @field_validator("title")
    @classmethod
    def clean_title(cls, value: str | None) -> str | None:
        if value is None:
            return None
        title = " ".join(value.split())
        if not title or len(title) > 120:
            raise ValueError("Chat titles must contain 1 to 120 characters.")
        return title


class ChatEndpointRequest(ChatQueryRequest):
    chat_id: str | None = None
    persist: bool | None = None
    include_pase_meta: bool = False
    pipeline_config: PipelineConfig | None = None

    @field_validator("pipeline_config", mode="before")
    @classmethod
    def validate_config(cls, value):
        if value is None:
            return None
        try:
            return PipelineConfig.model_validate(value)
        except ValidationError as exc:
            error = exc.errors()[0]
            field = ".".join(map(str, error["loc"]))
            raise HTTPException(400, detail=f"Invalid pipeline_config {field}: {error['msg']}") from exc


@app.get("/api/health")
def health_check():
    conn = get_db_connection()
    conn.close()
    return {"status": "ok", "database": "connected"}


@app.get("/api/shards")
def list_shards():
    conn = get_db_connection()
    try:
        with conn.cursor() as cur:
            cur.execute('''
                SELECT id, title, category, "docCount", "storageSize", "syncStatus", "isEncrypted", "createdAt", "updatedAt"
                FROM knowledge_shards
                ORDER BY "createdAt" DESC;
            ''')
            shards = cur.fetchall()
        return {"shards": shards}
    finally:
        conn.close()


@app.post("/api/shards")
def create_shard(payload: ShardCreate):
    shard_id = str(uuid.uuid4())
    now = datetime.now(timezone.utc)
    centroid_vec = generate_shard_centroid_from_text(f"{payload.title} - {payload.category}")
    centroid_str = vec_to_pg(centroid_vec)

    conn = get_db_connection()
    try:
        with conn.cursor() as cur:
            cur.execute(
                '''
                INSERT INTO knowledge_shards
                (id, title, category, "docCount", "storageSize", "syncStatus", "isEncrypted", centroid, "resultant", "createdAt", "updatedAt")
                VALUES (%s, %s, %s, 0, '0 MB', 'Synced', %s, %s::vector, %s::vector, %s, %s)
                RETURNING id, title, category, "docCount", "storageSize", "syncStatus", "isEncrypted", "createdAt", "updatedAt";
                ''',
                (shard_id, payload.title, payload.category, payload.isEncrypted, centroid_str, vec_to_pg(np.zeros(384)), now, now)
            )
            new_shard = cur.fetchone()
            conn.commit()
        return new_shard
    finally:
        conn.close()


@app.patch("/api/shards/{shard_id}")
def update_shard(shard_id: str, payload: ShardUpdate):
    now = datetime.now(timezone.utc)
    conn = get_db_connection()
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT * FROM knowledge_shards WHERE id = %s FOR UPDATE;", (shard_id,))
            existing = cur.fetchone()
            if not existing:
                raise HTTPException(status_code=404, detail="Shard not found.")

            new_title = payload.title.strip() if payload.title else existing["title"]
            new_encrypted = payload.isEncrypted if payload.isEncrypted is not None else existing["isEncrypted"]

            cur.execute(
                '''
                UPDATE knowledge_shards
                SET title = %s, "isEncrypted" = %s, "updatedAt" = %s
                WHERE id = %s
                RETURNING id, title, category, "docCount", "storageSize", "syncStatus", "isEncrypted", "createdAt", "updatedAt";
                ''',
                (new_title, new_encrypted, now, shard_id)
            )
            updated = cur.fetchone()
            if not existing["docCount"] and new_title != existing["title"]:
                reconcile_shard(cur, shard_id, now)
            conn.commit()
        return updated
    finally:
        conn.close()


@app.delete("/api/shards/{shard_id}")
def delete_shard(shard_id: str):
    conn = get_db_connection()
    try:
        with conn.cursor() as cur:
            cur.execute("DELETE FROM knowledge_shards WHERE id = %s RETURNING id;", (shard_id,))
            deleted = cur.fetchone()
            if not deleted:
                raise HTTPException(status_code=404, detail="Shard not found.")
            conn.commit()
        return {"status": "deleted", "id": shard_id}
    finally:
        conn.close()


@app.get("/api/quarantine")
def list_quarantine():
    conn = get_db_connection()
    try:
        with conn.cursor() as cur:
            cur.execute('SELECT * FROM quarantine_queue ORDER BY "createdAt" DESC;')
            items = cur.fetchall()
        return {"quarantined": items}
    finally:
        conn.close()


@app.delete("/api/quarantine/{item_id}")
def delete_quarantine_item(item_id: str):
    conn = get_db_connection()
    try:
        with conn.cursor() as cur:
            cur.execute("DELETE FROM quarantine_queue WHERE id = %s RETURNING id;", (item_id,))
            if not cur.fetchone():
                raise HTTPException(status_code=404, detail="Quarantine item not found.")
            conn.commit()
        return {"status": "deleted", "id": item_id}
    finally:
        conn.close()


def lock_shards(cur, shard_ids):
    # Copies and merges must acquire the same locks in the same order.
    cur.execute(
        '''SELECT id, title, "isEncrypted", xmin AS version, centroid::text AS c_text
           FROM knowledge_shards WHERE id = ANY(%s) ORDER BY id FOR UPDATE''',
        (sorted(set(shard_ids)),),
    )
    return {row["id"]: row for row in cur.fetchall()}


def check_manual_target(cur, shard_id, content_hash, *, lock=False):
    if lock:
        shard = lock_shards(cur, [shard_id]).get(shard_id)
    else:
        cur.execute('SELECT id, "isEncrypted" FROM knowledge_shards WHERE id = %s', (shard_id,))
        shard = cur.fetchone()
    if not shard:
        raise HTTPException(status_code=404, detail="Shard ID not found.")
    if shard["isEncrypted"]:
        raise HTTPException(status_code=403, detail="Unlock the shard before uploading documents.")

    cur.execute(
        'SELECT filename FROM documents WHERE "shardId" = %s AND "contentHash" = %s LIMIT 1',
        (shard_id, content_hash),
    )
    duplicate = cur.fetchone()
    if duplicate:
        raise HTTPException(
            status_code=409,
            detail=f'Duplicate skipped: "{duplicate["filename"]}" already exists in this shard.',
        )


def store_chunks(cur, doc_id, shard_id, chunks, embeddings, entities, now):
    rows = []
    for index, (content, vector) in enumerate(zip(chunks, embeddings, strict=True)):
        metadata = json.dumps({"entities": entities}) if index == 0 else "{}"
        rows.append((str(uuid.uuid4()), doc_id, shard_id, index, content, vec_to_pg(vector), metadata, now))
    execute_values(
        cur,
        '''INSERT INTO document_chunks
           (id, "documentId", "shardId", "chunkIndex", content, embedding, metadata, "createdAt")
           VALUES %s''',
        rows,
        template="(%s, %s, %s, %s, %s, %s::vector, %s::jsonb, %s)",
    )


@app.post("/api/ingest/upload")
async def upload_document(shard_id: str = Form(...), file: UploadFile = File(...)):
    file_bytes = await file.read()
    return await asyncio.to_thread(ingest_manual, shard_id, file.filename or "untitled.txt", file_bytes)


def ingest_manual(shard_id: str, filename: str, file_bytes: bytes):
    file_ext = filename.lower().split(".")[-1]
    file_size = len(file_bytes)
    content_hash = compute_file_hash(file_bytes)

    conn = get_db_connection()
    try:
        with conn.cursor() as cur:
            check_manual_target(cur, shard_id, content_hash)
        conn.commit()

        t0 = time.perf_counter()
        try:
            raw_text, profile = analyze_and_extract(file_bytes, filename)
        except QuarantineError as qe:
            with conn.cursor() as cur:
                log_quarantine(cur, filename, file_ext, file_size, qe.reason)
                conn.commit()
            raise HTTPException(status_code=422, detail=f"Quarantined (L4): {qe.reason}")

        ext_ms = (time.perf_counter() - t0) * 1000.0
        ocr_pages = profile.page_strategies.count("OCR") if profile.page_strategies else (1 if profile.recommended_path == "OCR" else 0)

        chunks = chunk_text(raw_text)
        if not chunks:
            raise HTTPException(status_code=400, detail="No readable text found in file.")

        fingerprint = compute_semantic_fingerprint(filename, file_ext, raw_text)
        doc_vector = canonical_document_vector(fingerprint["vector"])
        embeddings = generate_embeddings(chunks)
        doc_id = str(uuid.uuid4())
        now = datetime.now(timezone.utc)

        with conn.cursor() as cur:
            cur.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))", (content_hash,))
            check_manual_target(cur, shard_id, content_hash, lock=True)
            cur.execute(
                '''
                INSERT INTO documents
                (id, "shardId", filename, "fileType", "fileSize", "contentHash", "docVector", "routingConfidence", "routingStatus", "diaLevel", status, "createdAt")
                VALUES (%s, %s, %s, %s, %s, %s, %s::vector, 1.0, 'MANUAL', %s, 'SYNCED', %s);
                ''',
                (doc_id, shard_id, filename, file_ext, file_size, content_hash, vec_to_pg(doc_vector), profile.level, now)
            )

            store_chunks(cur, doc_id, shard_id, chunks, embeddings, fingerprint["entities"], now)
            record_addition(cur, shard_id, doc_vector, now)
            log_telemetry(cur, "INGEST", filename, profile.level, profile.recommended_path, ocr_pages, 0.0, ext_ms, 0.0, len(chunks))

            manual_entities = fingerprint["entities"]
            register_shard_entities(cur, shard_id, manual_entities)
            cskg_edges = update_cskg_edges_for_shard(cur, shard_id)
            conn.commit()

        return {
            "status": "success",
            "document_id": doc_id,
            "shard_id": shard_id,
            "filename": filename,
            "dia_level": profile.level,
            "chunks_stored": len(chunks),
            "warning": getattr(profile, "warning", None),
            "entities_detected": manual_entities[:8],
            "cskg_links_updated": len(cskg_edges),
        }
    finally:
        conn.close()


def repair_legacy_shards(cur, now):
    cur.execute(
        '''SELECT id FROM knowledge_shards WHERE "isEncrypted" = false
           AND ("resultant" IS NULL OR centroid IS NULL) ORDER BY id FOR UPDATE'''
    )
    for shard in cur.fetchall():
        reconcile_shard(cur, shard["id"], now)


@app.post("/api/ingest/auto-upload")
async def auto_upload_documents(files: List[UploadFile] = File(...), auto_create_shards: bool = Form(True)):
    results = []
    for file in files:
        file_bytes = await file.read()
        result = await asyncio.to_thread(
            ingest_auto, file.filename or "untitled.txt", file_bytes, auto_create_shards
        )
        results.append(result)
    return {"status": "completed", "processed": len(results), "results": results}


def auto_duplicate(cur, filename, content_hash):
    cur.execute(
        '''
        SELECT d.id, s.title AS shard_title, s.id AS shard_id
        FROM documents d JOIN knowledge_shards s ON d."shardId" = s.id
        WHERE d."contentHash" = %s LIMIT 1;
        ''',
        (content_hash,)
    )
    dup = cur.fetchone()
    if dup:
        return {
            "filename": filename,
            "action": "SKIPPED_DUPLICATE",
            "shard_id": dup["shard_id"],
            "shard_title": dup["shard_title"],
            "confidence": 1.0,
            "chunks_stored": 0
        }


def ingest_auto(filename: str, file_bytes: bytes, auto_create_shards: bool):
    file_ext = filename.lower().split(".")[-1]
    file_size = len(file_bytes)
    content_hash = compute_file_hash(file_bytes)
    conn = get_db_connection()

    try:
        with conn.cursor() as cur:
            duplicate = auto_duplicate(cur, filename, content_hash)
            if duplicate:
                return duplicate
            conn.commit()
            t_ext = time.perf_counter()
            try:
                raw_text, profile = analyze_and_extract(file_bytes, filename)
            except QuarantineError as qe:
                log_quarantine(cur, filename, file_ext, file_size, qe.reason)
                conn.commit()
                return {
                    "filename": filename,
                    "action": "QUARANTINED_L4",
                    "error": qe.reason,
                    "confidence": 0.0,
                    "chunks_stored": 0
                }
            ext_ms = (time.perf_counter() - t_ext) * 1000.0
            ocr_pages = profile.page_strategies.count("OCR") if profile.page_strategies else (1 if profile.recommended_path == "OCR" else 0)

            chunks = chunk_text(raw_text)
            if not chunks:
                return {
                    "filename": filename, "action": "FAILED", "error": "No readable text.",
                    "warning": getattr(profile, "warning", None), "confidence": 0.0, "chunks_stored": 0,
                }

            chunk_embeddings = generate_embeddings(chunks)
            t_route = time.perf_counter()
            fp_result = compute_semantic_fingerprint(filename, file_ext, raw_text)
            fingerprint_vec = canonical_document_vector(fp_result["vector"])
            fp_pg = vec_to_pg(fingerprint_vec)

            now = datetime.now(timezone.utc)
            repair_legacy_shards(cur, now)
            conn.commit()

            for _ in range(3):
                cur.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))", (content_hash,))
                duplicate = auto_duplicate(cur, filename, content_hash)
                if duplicate:
                    return duplicate

                cur.execute(
                    '''
                    SELECT id, title, xmin AS version, "simCount", "simMean", "simM2",
                           1 - (centroid <=> %s::vector) AS similarity
                    FROM knowledge_shards
                    WHERE "isEncrypted" = false AND centroid IS NOT NULL
                      AND vector_norm(centroid) > 0
                    ORDER BY centroid <=> %s::vector ASC, id
                    LIMIT 5;
                    ''',
                    (fp_pg, fp_pg)
                )
                candidates = cur.fetchall()
                best_match = select_best_candidate_shard(candidates, minimum=HIGH_CONFIDENCE)
                review = False
                if not best_match and not auto_create_shards and candidates and candidates[0]["similarity"] >= TAU_0:
                    best_match = candidates[0]
                    review = True
                if not best_match:
                    break
                target_shard_id = best_match["id"]
                locked = lock_shards(cur, [target_shard_id]).get(target_shard_id)
                if locked and not locked["isEncrypted"] and locked["version"] == best_match["version"]:
                    break
                # Release the old target before reranking against the committed prototype.
                conn.rollback()
            else:
                return {
                    "filename": filename,
                    "action": "FAILED",
                    "error": "Shard routing changed repeatedly. Retry this file.",
                    "confidence": 0.0,
                    "chunks_stored": 0,
                }
            route_ms = (time.perf_counter() - t_route) * 1000.0

            if best_match:
                target_shard_title = best_match["title"]
                confidence = round(float(best_match["similarity"]), 4)
                routing_status = "NEEDS_REVIEW" if review else "AUTO_ROUTED"

            elif auto_create_shards:
                new_title, new_category = infer_topic_label(filename, raw_text)
                target_shard_id = str(uuid.uuid4())
                target_shard_title = new_title
                confidence = 1.0
                routing_status = "AUTO_CREATED_SHARD"

                cur.execute(
                    '''
                    INSERT INTO knowledge_shards
                    (id, title, category, "docCount", "storageSize", "syncStatus", "isEncrypted", centroid, "resultant", "simCount", "simMean", "simM2", "createdAt", "updatedAt")
                    VALUES (%s, %s, %s, 0, '0 MB', 'Synced', false, %s::vector, %s::vector, 0, 0.0, 0.0, %s, %s);
                    ''',
                    (target_shard_id, new_title, new_category, fp_pg, vec_to_pg(np.zeros(384)), now, now)
                )
            else:
                return {
                    "filename": filename,
                    "action": "UNASSIGNED_LOW_CONFIDENCE",
                    "confidence": round(float(candidates[0]["similarity"]), 4) if candidates else 0.0,
                    "chunks_stored": 0
                }

            doc_id = str(uuid.uuid4())
            cur.execute(
                '''
                INSERT INTO documents
                (id, "shardId", filename, "fileType", "fileSize", "contentHash", "docVector", "routingConfidence", "routingStatus", "diaLevel", status, "createdAt")
                VALUES (%s, %s, %s, %s, %s, %s, %s::vector, %s, %s, %s, 'SYNCED', %s);
                ''',
                (doc_id, target_shard_id, filename, file_ext, file_size, content_hash, fp_pg, confidence, routing_status, profile.level, now)
            )

            store_chunks(cur, doc_id, target_shard_id, chunks, chunk_embeddings, fp_result["entities"], now)
            record_addition(cur, target_shard_id, fingerprint_vec, now, review=review)
            log_telemetry(cur, "INGEST", filename, profile.level, profile.recommended_path, ocr_pages, 0.0, ext_ms, route_ms, len(chunks))

            split_info = None if review else maybe_split_shard(cur, target_shard_id, now)
            other_shard_id = None
            if split_info:
                child_id = split_info["new_shard_id"]
                cur.execute('SELECT "shardId" FROM documents WHERE id = %s', (doc_id,))
                if cur.fetchone()["shardId"] == child_id:
                    other_shard_id = target_shard_id
                    target_shard_id = child_id
                    target_shard_title = split_info["new_shard_title"]
                else:
                    other_shard_id = child_id
                rebuild_shard_entities(cur, target_shard_id)
                rebuild_shard_entities(cur, other_shard_id)
            elif not review:
                register_shard_entities(cur, target_shard_id, fp_result["entities"])
            cskg_edges = [] if review else update_cskg_edges_for_shard(cur, target_shard_id)
            if other_shard_id:
                update_cskg_edges_for_shard(cur, other_shard_id)
            conn.commit()

            return {
                "filename": filename,
                "action": routing_status,
                "dia_level": profile.level,
                "shard_id": target_shard_id,
                "shard_title": target_shard_title,
                "confidence": confidence,
                "chunks_stored": len(chunks),
                "warning": getattr(profile, "warning", None),
                "entities_detected": fp_result["entities"][:8],
                "shard_evolved": split_info,
                "cskg_links_updated": len(cskg_edges),
            }
    finally:
        conn.close()


@app.post("/api/shards/rebalance")
def rebalance_shards():
    """
    Hysteresis Merge Maintenance:
    Merges unlocked shard pairs whose centroids exceed MERGE_THRESHOLD (0.88).
    """
    now = datetime.now(timezone.utc)
    merged_pairs = []
    conn = get_db_connection()
    try:
        with conn.cursor() as cur:
            repair_legacy_shards(cur, now)
            conn.commit()
            cur.execute(
                '''
                SELECT id, title, "docCount", centroid::text AS c_text
                FROM knowledge_shards
                WHERE "isEncrypted" = false AND centroid IS NOT NULL
                ORDER BY "docCount" DESC;
                '''
            )
            shards = cur.fetchall()
            removed = set()

            for i in range(len(shards)):
                if shards[i]["id"] in removed:
                    continue
                vi = parse_pg_vector(shards[i]["c_text"])
                for j in range(i + 1, len(shards)):
                    if shards[j]["id"] in removed:
                        continue
                    vj = parse_pg_vector(shards[j]["c_text"])
                    sim = float(np.dot(vi, vj) / max(np.linalg.norm(vi) * np.linalg.norm(vj), 1e-12))
                    if sim >= MERGE_THRESHOLD:
                        keep_id = shards[i]["id"]
                        drop_id = shards[j]["id"]
                        locked = lock_shards(cur, [keep_id, drop_id])
                        if len(locked) != 2 or any(row["isEncrypted"] or not row["c_text"] for row in locked.values()):
                            conn.commit()
                            continue
                        vi = parse_pg_vector(locked[keep_id]["c_text"])
                        vj = parse_pg_vector(locked[drop_id]["c_text"])
                        sim = float(np.dot(vi, vj) / max(np.linalg.norm(vi) * np.linalg.norm(vj), 1e-12))
                        if sim < MERGE_THRESHOLD:
                            conn.commit()
                            continue
                        # Preserve both documents when the shards share a dedup key.
                        cur.execute(
                            '''UPDATE documents d SET "contentHash" = NULL
                               WHERE d."shardId" = %s AND EXISTS (
                                   SELECT 1 FROM documents k WHERE k."shardId" = %s
                                   AND k."contentHash" = d."contentHash"
                               )''',
                            (drop_id, keep_id),
                        )
                        cur.execute('UPDATE documents SET "shardId" = %s WHERE "shardId" = %s;', (keep_id, drop_id))
                        cur.execute('UPDATE document_chunks SET "shardId" = %s WHERE "shardId" = %s;', (keep_id, drop_id))
                        cur.execute("DELETE FROM knowledge_shards WHERE id = %s;", (drop_id,))
                        vi = reconcile_shard(cur, keep_id, now)
                        rebuild_shard_entities(cur, keep_id)
                        update_cskg_edges_for_shard(cur, keep_id)
                        conn.commit()
                        removed.add(drop_id)
                        merged_pairs.append({"kept": shards[i]["title"], "merged": shards[j]["title"], "similarity": round(sim, 4)})
            conn.commit()
        return {"status": "rebalanced", "merged_count": len(merged_pairs), "merged_pairs": merged_pairs}
    finally:
        conn.close()


@app.get("/api/shards/{shard_id}/documents")
def list_shard_documents(shard_id: str):
    conn = get_db_connection()
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT id, title, category FROM knowledge_shards WHERE id = %s;", (shard_id,))
            shard = cur.fetchone()
            if not shard:
                raise HTTPException(status_code=404, detail="Shard not found.")

            cur.execute(
                '''
                SELECT id, "shardId", filename, "fileType", "fileSize", "routingStatus", "routingConfidence", "diaLevel", status, "createdAt"
                FROM documents
                WHERE "shardId" = %s
                ORDER BY "createdAt" DESC;
                ''',
                (shard_id,)
            )
            docs = cur.fetchall()
        return {"shard": shard, "documents": docs}
    finally:
        conn.close()


@app.delete("/api/documents/{document_id}")
def delete_document(document_id: str):
    now = datetime.now(timezone.utc)
    conn = get_db_connection()
    try:
        with conn.cursor() as cur:
            cur.execute('SELECT "shardId" FROM documents WHERE id = %s', (document_id,))
            document = cur.fetchone()
            if not document:
                raise HTTPException(status_code=404, detail="Document not found.")
            shard_id = document["shardId"]
            lock_shards(cur, [shard_id])
            cur.execute('DELETE FROM documents WHERE id = %s AND "shardId" = %s', (document_id, shard_id))
            if not cur.rowcount:
                raise HTTPException(status_code=409, detail="Document moved or was deleted. Retry.")
            reconcile_shard(cur, shard_id, now)
            rebuild_shard_entities(cur, shard_id)
            update_cskg_edges_for_shard(cur, shard_id)
            conn.commit()
        return {"status": "deleted", "document_id": document_id, "shard_id": shard_id}
    finally:
        conn.close()


@app.post("/api/documents/{document_id}/copy")
def copy_document(document_id: str, payload: DocumentCopyRequest):
    now = datetime.now(timezone.utc)
    target_shard_id = payload.target_shard_id
    conn = get_db_connection()
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT * FROM documents WHERE id = %s;", (document_id,))
            src_doc = cur.fetchone()
            if not src_doc:
                raise HTTPException(status_code=404, detail="Source document not found.")

            locked = lock_shards(cur, [src_doc["shardId"], target_shard_id])
            if target_shard_id not in locked:
                raise HTTPException(status_code=404, detail="Target shard not found.")
            cur.execute('SELECT id FROM documents WHERE id = %s AND "shardId" = %s',
                        (document_id, src_doc["shardId"]))
            if not cur.fetchone():
                raise HTTPException(status_code=409, detail="Document moved or was deleted. Retry.")

            new_filename = src_doc["filename"]
            if target_shard_id == src_doc["shardId"]:
                if "." in new_filename:
                    base, ext = new_filename.rsplit(".", 1)
                    new_filename = f"{base} (copy).{ext}"
                else:
                    new_filename = f"{new_filename} (copy)"

            new_doc_id = str(uuid.uuid4())
            cur.execute(
                '''
                INSERT INTO documents
                (id, "shardId", filename, "fileType", "fileSize", "contentHash", "docVector", "routingConfidence", "routingStatus", "diaLevel", status, "createdAt")
                VALUES (%s, %s, %s, %s, %s, NULL, %s::vector, 1.0, 'COPIED', %s, 'SYNCED', %s);
                ''',
                (new_doc_id, target_shard_id, new_filename, src_doc["fileType"], src_doc["fileSize"], src_doc["docVector"], src_doc.get("diaLevel", "L0"), now)
            )

            cur.execute(
                'SELECT "chunkIndex", content, embedding::text AS emb, metadata::text AS metadata FROM document_chunks WHERE "documentId" = %s ORDER BY "chunkIndex" ASC;',
                (document_id,)
            )
            src_chunks = cur.fetchall()
            if src_chunks:
                chunk_rows = [
                    (str(uuid.uuid4()), new_doc_id, target_shard_id, c["chunkIndex"], c["content"], c["emb"], c["metadata"], now)
                    for c in src_chunks
                ]
                execute_values(
                    cur,
                    'INSERT INTO document_chunks (id, "documentId", "shardId", "chunkIndex", content, embedding, metadata, "createdAt") VALUES %s;',
                    chunk_rows,
                    template="(%s, %s, %s, %s, %s, %s::vector, %s::jsonb, %s)"
                )

            vector = parse_pg_vector(src_doc["docVector"]) if src_doc["docVector"] else None
            record_addition(cur, target_shard_id, vector, now)
            rebuild_shard_entities(cur, target_shard_id)
            update_cskg_edges_for_shard(cur, target_shard_id)
            conn.commit()

        return {"status": "copied", "new_document_id": new_doc_id, "target_shard_id": target_shard_id, "filename": new_filename, "chunks_copied": len(src_chunks)}
    finally:
        conn.close()


@app.get("/api/racks")
def list_racks():
    conn = get_db_connection()
    try:
        with conn.cursor() as cur:
            cur.execute('SELECT * FROM scraping_racks ORDER BY "createdAt" DESC;')
            return cur.fetchall()
    finally:
        conn.close()


@app.post("/api/racks")
def create_rack(payload: CreateRackRequest):
    rack_id = f"rack-{uuid.uuid4().hex[:8]}"
    now = datetime.now(timezone.utc)
    conn = get_db_connection()
    try:
        with conn.cursor() as cur:
            cur.execute(
                '''
                INSERT INTO scraping_racks
                (id, name, url, status, "maxDataMb", "maxFileSizeMb", "outputFormat", "createdAt", "updatedAt")
                VALUES (%s, %s, %s, 'Active', %s, %s, %s, %s, %s)
                RETURNING *;
                ''',
                (rack_id, payload.name, payload.url, payload.maxDataMb, payload.maxFileSizeMb, payload.outputFormat, now, now),
            )
            rack = cur.fetchone()
            conn.commit()
            return rack
    finally:
        conn.close()


@app.patch("/api/racks/{rack_id}/status")
def toggle_rack_status(rack_id: str):
    conn = get_db_connection()
    try:
        with conn.cursor() as cur:
            cur.execute(
                '''
                UPDATE scraping_racks
                SET status = CASE WHEN status = 'Active' THEN 'Idle' ELSE 'Active' END,
                    "updatedAt" = NOW()
                WHERE id = %s
                RETURNING *;
                ''',
                (rack_id,),
            )
            rack = cur.fetchone()
            if not rack:
                raise HTTPException(status_code=404, detail="Rack not found")
            conn.commit()
            return rack
    finally:
        conn.close()


@app.delete("/api/racks/{rack_id}")
def delete_rack(rack_id: str):
    conn = get_db_connection()
    try:
        with conn.cursor() as cur:
            cur.execute('DELETE FROM scraping_racks WHERE id = %s RETURNING id;', (rack_id,))
            if not cur.fetchone():
                raise HTTPException(status_code=404, detail="Rack not found")
            conn.commit()
            return {"status": "deleted", "id": rack_id}
    finally:
        conn.close()


@app.post("/api/racks/{rack_id}/crawl")
async def trigger_rack_crawl(rack_id: str, max_pages: int = 20):
    conn = get_db_connection()
    try:
        return await crawl_rack(conn, rack_id, max_pages_safety=max_pages)
    except CrawlError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="Invalid rack or crawl settings.") from exc
    finally:
        conn.close()


@app.get("/api/racks/{rack_id}/export")
def export_rack_data(rack_id: str, format: str = "jsonl"):
    """Locked Output Standard #3: Dynamic on-demand CSV / JSONL export."""
    conn = get_db_connection()
    try:
        with conn.cursor() as cur:
            cur.execute(
                '''
                SELECT "chunkIndex", content, metadata, "createdAt"
                FROM document_chunks
                WHERE "rackId" = %s
                ORDER BY "createdAt" ASC, "chunkIndex" ASC;
                ''',
                (rack_id,),
            )
            rows = cur.fetchall()
    finally:
        conn.close()

    if format.lower() == "csv":
        buf = io.StringIO()
        writer = csv.writer(buf)
        writer.writerow(["source_url", "title", "dia_level", "chunk_index", "content", "scraped_at"])
        for r in rows:
            meta = r["metadata"] or {}
            writer.writerow([
                meta.get("source_url", ""),
                meta.get("title", ""),
                meta.get("dia_level", "W0"),
                r["chunkIndex"],
                r["content"],
                meta.get("scraped_at", ""),
            ])
        buf.seek(0)
        return StreamingResponse(
            iter([buf.getvalue()]),
            media_type="text/csv",
            headers={"Content-Disposition": f"attachment; filename={rack_id}.csv"},
        )

    def jsonl_stream():
        for r in rows:
            meta = r["metadata"] or {}
            yield json.dumps({
                "source_url": meta.get("source_url", ""),
                "title": meta.get("title", ""),
                "dia_level": meta.get("dia_level", "W0"),
                "chunk_index": r["chunkIndex"],
                "content": r["content"],
                "scraped_at": meta.get("scraped_at", ""),
            }) + "\n"

    return StreamingResponse(
        jsonl_stream(),
        media_type="application/x-ndjson",
        headers={"Content-Disposition": f"attachment; filename={rack_id}.jsonl"},
    )


@app.get("/api/cskg")
def inspect_cskg():
    """Returns all semantic shard nodes and Cross-Shard Knowledge Graph edges."""
    conn = get_db_connection()
    try:
        with conn.cursor() as cur:
            graph = get_full_cskg(cur)
            conn.commit()
        return graph
    finally:
        conn.close()


def _use_pase_orchestrator() -> bool:
    value = os.getenv("USE_PASE_ORCHESTRATOR", "false")
    return value.strip().lower() in {"1", "true", "yes", "on"}


class ProviderRequest(BaseModel):
    provider: str
    base_url: str | None = None


class ProviderProbe(ProviderRequest):
    model: str


@app.get("/api/llm/providers")
def llm_providers():
    return {"providers": llm_engine.provider_presets()}


@app.post("/api/llm/models")
def llm_models(
    payload: ProviderRequest,
    api_key: str | None = Header(default=None, alias="X-LLM-API-Key"),
):
    try:
        return llm_engine.list_provider_models(payload.provider, payload.base_url, api_key)
    except llm_engine.ProviderError as exc:
        reason = str(exc)
        status = 502
        if reason in {"invalid_provider", "invalid_base_url"}:
            status = 400
        elif reason in {"missing_api_key", "provider_auth_error"}:
            status = 401
        raise HTTPException(status, detail=reason) from None


@app.post("/api/llm/test")
def llm_test(
    payload: ProviderProbe,
    api_key: str | None = Header(default=None, alias="X-LLM-API-Key"),
):
    return llm_engine.test_provider_connection(
        payload.provider, payload.model, payload.base_url, api_key
    )


def query_workspace_chat(payload: ChatQueryRequest, api_key: str | None = None):
    if not payload.query.strip():
        raise HTTPException(status_code=400, detail="Query cannot be empty.")

    conn = get_db_connection()
    try:
        chunks, gas2_trace = run_gas2_retrieval(
            conn=conn,
            query=payload.query.strip(),
            rack_ids=payload.rack_ids if payload.rack_ids else None,
            shard_ids=payload.shard_ids if payload.shard_ids else None,
            top_k=payload.top_k,
        )
        if payload.online or payload.llm_provider == "ollama":
            answer = llm_engine.synthesize_grounded_answer_detailed(
                payload.query.strip(), chunks, model=payload.model, online=payload.online,
                provider=payload.llm_provider, base_url=payload.llm_base_url, api_key=api_key,
            )["answer"]
        else:
            answer = synthesize_grounded_answer(
                payload.query.strip(), chunks, model=payload.model, online=False,
            )
        return {
            "answer": answer,
            "chunks_used": len(chunks),
            "gas2_trace": gas2_trace,
            "sources": [
                {
                    "title_or_url": c["title_or_url"],
                    "source_type": "rack" if c.get("source_url") else "shard",
                    "score": c["calibrated_score"] if c.get("calibrated_score") is not None else c["score"],
                }
                for c in chunks
            ],
        }
    finally:
        conn.close()


chats = ChatStore(get_db_connection)


def history_secrets(api_key: str | None) -> tuple[str, ...]:
    values = [api_key, *(os.getenv(name) for name in (
        "OPENAI_API_KEY", "GEMINI_API_KEY", "GROQ_API_KEY", "OPENROUTER_API_KEY",
    ))]
    return tuple(sorted({value.strip() for value in values if value and value.strip()}, key=len, reverse=True))


def validate_chat_changes(payload: ChatChanges, api_key: str | None) -> None:
    fields = [payload.title or "", *(payload.shard_ids or []), *(payload.rack_ids or [])]
    for secret in history_secrets(api_key):
        if any(secret in field for field in fields):
            raise HTTPException(400, detail="Credentials cannot be saved in chat settings.")


def checked_id(value: str) -> str:
    try:
        return str(uuid.UUID(value))
    except ValueError:
        raise HTTPException(404, detail="Chat not found.") from None


def require_chat(session: dict | None) -> dict:
    if session is None:
        raise HTTPException(404, detail="Chat not found.")
    return session


@app.get("/api/chats")
def list_chats():
    return chats.recent()


@app.post("/api/chats", status_code=201)
def create_chat(
    payload: ChatChanges = ChatChanges(),
    api_key: str | None = Header(default=None, alias="X-LLM-API-Key"),
):
    validate_chat_changes(payload, api_key)
    return chats.create(payload.title or DEFAULT_TITLE, payload.shard_ids or [], payload.rack_ids or [])


@app.get("/api/chats/{chat_id}")
def get_chat(chat_id: str):
    return require_chat(chats.get(checked_id(chat_id), messages=True))


@app.patch("/api/chats/{chat_id}")
def update_chat(
    chat_id: str, payload: ChatChanges,
    api_key: str | None = Header(default=None, alias="X-LLM-API-Key"),
):
    validate_chat_changes(payload, api_key)
    return require_chat(chats.update(checked_id(chat_id), payload.title, payload.shard_ids, payload.rack_ids))


@app.delete("/api/chats/{chat_id}")
def delete_chat(chat_id: str):
    return require_chat(chats.delete(checked_id(chat_id)))


def saved_exchange(payload: ChatEndpointRequest, result: dict, api_key: str | None) -> Exchange:
    secrets = history_secrets(api_key)
    private_fields = {"apikey", "xllmapikey", "authorization", "llmbaseurl", "headers", "credentials"}

    def clean(value):
        if isinstance(value, str):
            for secret in secrets:
                value = value.replace(secret, "[redacted]")
        elif isinstance(value, dict):
            return {
                key: clean(item) for key, item in value.items()
                if key.lower().replace("-", "").replace("_", "") not in private_fields
                and not any(secret in key for secret in secrets)
            }
        elif isinstance(value, (list, tuple)):
            return [clean(item) for item in value]
        return value

    return Exchange(
        query=clean(payload.query.strip()), answer=clean(result["answer"]),
        shard_ids=clean(payload.shard_ids), rack_ids=clean(payload.rack_ids),
        model=clean(payload.model), provider=clean(payload.llm_provider), online=payload.online,
        sources=clean(result["sources"]), pase_meta=clean(result.get("pase_meta")),
        gas2_trace=clean(result.get("gas2_trace")), chunks_used=result["chunks_used"],
    )


@app.post("/api/chat/query", name="query_workspace_chat")
async def query_workspace_chat_endpoint(
    payload: ChatEndpointRequest,
    api_key: str | None = Header(default=None, alias="X-LLM-API-Key"),
):
    if not payload.query.strip():
        raise HTTPException(status_code=400, detail="Query cannot be empty.")

    chat_id = checked_id(payload.chat_id) if payload.chat_id is not None else None
    if chat_id:
        session = require_chat(await asyncio.to_thread(chats.get, chat_id))
        mounts = {field: session[field] for field in ("shard_ids", "rack_ids")
                  if field not in payload.model_fields_set}
        payload = payload.model_copy(update=mounts)

    result = await run_chat(payload, api_key)
    if payload.persist is True or (chat_id and payload.persist is not False):
        turn = saved_exchange(payload, result, api_key)
        saved = require_chat(await asyncio.to_thread(chats.append, chat_id, turn))
        return {**result, "chat_id": saved["id"], "chat_title": saved["title"]}
    return result


async def run_chat(payload: ChatEndpointRequest, api_key: str | None) -> dict:
    online_trace = payload.online and payload.include_pase_meta
    if payload.pipeline_config is None and not online_trace and not _use_pase_orchestrator():
        return await asyncio.to_thread(query_workspace_chat, payload, api_key)

    state = PipelineState.from_chat_request(payload.model_dump(exclude={"include_pase_meta", "chat_id", "persist"}))
    with closing(SearchSession(get_db_connection)) as session:
        factory = get_db_connection if state.mounted_shard_ids or state.mounted_rack_ids else session
        if payload.online or payload.llm_provider == "ollama":
            pipeline = build_default_gas2_orchestrator(
                factory, provider=payload.llm_provider, base_url=payload.llm_base_url, api_key=api_key,
            )
        else:
            pipeline = build_default_gas2_orchestrator(factory)
        try:
            run = await pipeline.run(state)
        except PipelineSelectionError as exc:
            raise HTTPException(400, detail=str(exc)) from exc
    if run.completion_status == RunStatus.FAILED:
        if run.state.compatibility.level == CompatibilityLevel.BLOCKED:
            raise HTTPException(status_code=400, detail="Invalid pipeline configuration.")
        for error in run.state.errors:
            if error.category == ErrorCategory.AUTHORIZATION:
                raise HTTPException(status_code=400, detail="Invalid source selection.")
        raise HTTPException(status_code=500, detail="Chat query failed.")

    return run.state.to_api_response(include_pase_meta=payload.include_pase_meta)

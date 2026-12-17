import os
from dotenv import load_dotenv
load_dotenv(dotenv_path="../.env")

import asyncio
import csv
import io
import json
import time
import uuid
from datetime import datetime, timezone
from typing import List, Optional

import numpy as np
import psycopg2
from psycopg2.extras import RealDictCursor, execute_values
from fastapi import FastAPI, HTTPException, UploadFile, File, Form
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import StreamingResponse
from pydantic import BaseModel

from analyzer import QuarantineError
from core.adapters import build_default_gas2_orchestrator
from core.contracts import CompatibilityLevel, ErrorCategory, PipelineState
from core.orchestrator import RunStatus
from crawler import crawl_rack
from cskg import (
    ensure_cskg_tables,
    register_shard_entities,
    update_cskg_edges_for_shard,
    get_full_cskg,
)
from evolution import maybe_split_shard
from ingestion import analyze_and_extract, chunk_text, generate_embeddings
from retrieval import run_gas2_retrieval, synthesize_grounded_answer
from router import (
    HIGH_CONFIDENCE,
    MERGE_THRESHOLD,
    compute_file_hash,
    format_storage_size,
    parse_pg_vector,
    build_semantic_fingerprint,
    generate_shard_centroid_from_text,
    infer_topic_label,
    compute_adaptive_threshold,
    update_welford,
    blend_centroid,
    spherical_two_means,
)
from sfe import compute_semantic_fingerprint, extract_entities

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
    top_k: int = 5


class ChatEndpointRequest(ChatQueryRequest):
    include_pase_meta: bool = False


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
                (id, title, category, "docCount", "storageSize", "syncStatus", "isEncrypted", centroid, "createdAt", "updatedAt")
                VALUES (%s, %s, %s, 0, '0 MB', 'Synced', %s, %s::vector, %s, %s)
                RETURNING id, title, category, "docCount", "storageSize", "syncStatus", "isEncrypted", "createdAt", "updatedAt";
                ''',
                (shard_id, payload.title, payload.category, payload.isEncrypted, centroid_str, now, now)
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
            cur.execute("SELECT * FROM knowledge_shards WHERE id = %s;", (shard_id,))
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


@app.post("/api/ingest/upload")
async def upload_document(shard_id: str = Form(...), file: UploadFile = File(...)):
    file_bytes = await file.read()
    filename = file.filename or "untitled.txt"
    file_ext = filename.lower().split(".")[-1]
    file_size = len(file_bytes)
    content_hash = compute_file_hash(file_bytes)

    conn = get_db_connection()
    try:
        # 1. Verify shard exists & block duplicate files before running DIA/UCEL
        with conn.cursor() as cur:
            cur.execute('SELECT id FROM knowledge_shards WHERE id = %s;', (shard_id,))
            if not cur.fetchone():
                raise HTTPException(status_code=404, detail="Shard ID not found.")

            cur.execute(
                '''
                SELECT filename FROM documents
                WHERE "shardId" = %s AND "contentHash" = %s
                LIMIT 1;
                ''',
                (shard_id, content_hash)
            )
            dup = cur.fetchone()
            if dup:
                raise HTTPException(
                    status_code=409,
                    detail=f'Duplicate skipped: "{dup["filename"]}" already exists in this shard.'
                )

        # 2. Run DIA + UCEL Extraction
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

        embeddings = generate_embeddings(chunks)
        doc_id = str(uuid.uuid4())
        now = datetime.now(timezone.utc)

        # 3. Store Document, Chunks, Telemetry & CSKG Links
        with conn.cursor() as cur:
            cur.execute(
                '''
                INSERT INTO documents
                (id, "shardId", filename, "fileType", "fileSize", "contentHash", "routingConfidence", "routingStatus", "diaLevel", status, "createdAt")
                VALUES (%s, %s, %s, %s, %s, %s, 1.0, 'MANUAL', %s, 'SYNCED', %s);
                ''',
                (doc_id, shard_id, filename, file_ext, file_size, content_hash, profile.level, now)
            )

            chunk_rows = [
                (str(uuid.uuid4()), doc_id, shard_id, idx, content, vec_to_pg(vector), now)
                for idx, (content, vector) in enumerate(zip(chunks, embeddings))
            ]
            execute_values(
                cur,
                'INSERT INTO document_chunks (id, "documentId", "shardId", "chunkIndex", content, embedding, "createdAt") VALUES %s;',
                chunk_rows,
                template="(%s, %s, %s, %s, %s, %s::vector, %s)"
            )

            cur.execute('SELECT COALESCE(SUM("fileSize"), 0) AS total_bytes FROM documents WHERE "shardId" = %s;', (shard_id,))
            total_bytes = cur.fetchone()["total_bytes"]

            cur.execute(
                '''
                UPDATE knowledge_shards
                SET "docCount" = "docCount" + 1, "storageSize" = %s, "syncStatus" = 'Synced', "updatedAt" = %s
                WHERE id = %s;
                ''',
                (format_storage_size(total_bytes), now, shard_id)
            )
            log_telemetry(cur, "INGEST", filename, profile.level, profile.recommended_path, ocr_pages, 0.0, ext_ms, 0.0, len(chunks))

            manual_entities = extract_entities(raw_text)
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
            "entities_detected": manual_entities[:8],
            "cskg_links_updated": len(cskg_edges),
        }
    finally:
        conn.close()


@app.post("/api/ingest/auto-upload")
async def auto_upload_documents(files: List[UploadFile] = File(...), auto_create_shards: bool = Form(True)):
    results = []
    conn = get_db_connection()
    try:
        for file in files:
            file_bytes = await file.read()
            filename = file.filename or "untitled.txt"
            file_ext = filename.lower().split(".")[-1]
            file_size = len(file_bytes)
            content_hash = compute_file_hash(file_bytes)
            now = datetime.now(timezone.utc)

            with conn.cursor() as cur:
                # 1. Deduplication Check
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
                    results.append({
                        "filename": filename,
                        "action": "SKIPPED_DUPLICATE",
                        "shard_id": dup["shard_id"],
                        "shard_title": dup["shard_title"],
                        "confidence": 1.0,
                        "chunks_stored": 0
                    })
                    continue

                # 2. DIA + UCEL Extraction (Zero-Crash L4 Quarantine)
                t_ext = time.perf_counter()
                try:
                    raw_text, profile = analyze_and_extract(file_bytes, filename)
                except QuarantineError as qe:
                    log_quarantine(cur, filename, file_ext, file_size, qe.reason)
                    conn.commit()
                    results.append({
                        "filename": filename,
                        "action": "QUARANTINED_L4",
                        "error": qe.reason,
                        "confidence": 0.0,
                        "chunks_stored": 0
                    })
                    continue
                ext_ms = (time.perf_counter() - t_ext) * 1000.0
                ocr_pages = profile.page_strategies.count("OCR") if profile.page_strategies else (1 if profile.recommended_path == "OCR" else 0)

                chunks = chunk_text(raw_text)
                if not chunks:
                    results.append({"filename": filename, "action": "FAILED", "error": "No readable text.", "confidence": 0.0, "chunks_stored": 0})
                    continue

                # 3. GAS²-RAG 4-Part Semantic Fingerprinting & Adaptive Welford Routing
                t_route = time.perf_counter()
                fp_result = compute_semantic_fingerprint(filename, file_ext, raw_text)
                fingerprint_vec = fp_result["vector"]
                fp_pg = vec_to_pg(fingerprint_vec)

                cur.execute('SELECT id, title, category FROM knowledge_shards WHERE centroid IS NULL;')
                for ns in cur.fetchall():
                    c_vec = generate_shard_centroid_from_text(f"{ns['title']} - {ns['category']}")
                    cur.execute('UPDATE knowledge_shards SET centroid = %s::vector WHERE id = %s;', (vec_to_pg(c_vec), ns["id"]))

                cur.execute(
                    '''
                    SELECT id, title, category, "docCount", "simCount", "simMean", "simM2", centroid::text AS centroid_text,
                           1 - (centroid <=> %s::vector) AS similarity
                    FROM knowledge_shards
                    WHERE "isEncrypted" = false AND centroid IS NOT NULL
                    ORDER BY centroid <=> %s::vector ASC
                    LIMIT 1;
                    ''',
                    (fp_pg, fp_pg)
                )
                best_match = cur.fetchone()
                route_ms = (time.perf_counter() - t_route) * 1000.0

                created_new = False
                adaptive_tau = (
                    compute_adaptive_threshold(best_match["simCount"] or 0, best_match["simMean"] or 0.0, best_match["simM2"] or 0.0)
                    if best_match else 0.42
                )

                if best_match and float(best_match["similarity"]) >= adaptive_tau:
                    target_shard_id = best_match["id"]
                    target_shard_title = best_match["title"]
                    confidence = round(float(best_match["similarity"]), 4)
                    routing_status = "AUTO_ROUTED" if confidence >= HIGH_CONFIDENCE else "NEEDS_REVIEW"

                    new_n, new_mean, new_m2 = update_welford(
                        best_match["simCount"] or 0, best_match["simMean"] or 0.0, best_match["simM2"] or 0.0, confidence
                    )
                    if confidence >= HIGH_CONFIDENCE:
                        updated_centroid = blend_centroid(best_match["centroid_text"], fingerprint_vec, best_match["docCount"])
                        cur.execute(
                            '''
                            UPDATE knowledge_shards
                            SET centroid = %s::vector, "simCount" = %s, "simMean" = %s, "simM2" = %s
                            WHERE id = %s;
                            ''',
                            (vec_to_pg(updated_centroid), new_n, new_mean, new_m2, target_shard_id)
                        )
                    else:
                        cur.execute(
                            'UPDATE knowledge_shards SET "simCount" = %s, "simMean" = %s, "simM2" = %s WHERE id = %s;',
                            (new_n, new_mean, new_m2, target_shard_id)
                        )
                elif auto_create_shards:
                    new_title, new_category = infer_topic_label(filename, raw_text)
                    target_shard_id = str(uuid.uuid4())
                    target_shard_title = new_title
                    confidence = 1.0
                    routing_status = "AUTO_CREATED_SHARD"
                    created_new = True

                    cur.execute(
                        '''
                        INSERT INTO knowledge_shards
                        (id, title, category, "docCount", "storageSize", "syncStatus", "isEncrypted", centroid, "simCount", "simMean", "simM2", "createdAt", "updatedAt")
                        VALUES (%s, %s, %s, 0, '0 MB', 'Synced', false, %s::vector, 1, 1.0, 0.0, %s, %s);
                        ''',
                        (target_shard_id, new_title, new_category, fp_pg, now, now)
                    )
                else:
                    results.append({
                        "filename": filename,
                        "action": "UNASSIGNED_LOW_CONFIDENCE",
                        "confidence": round(float(best_match["similarity"]), 4) if best_match else 0.0,
                        "chunks_stored": 0
                    })
                    continue

                chunk_embeddings = generate_embeddings(chunks)
                doc_id = str(uuid.uuid4())
                cur.execute(
                    '''
                    INSERT INTO documents
                    (id, "shardId", filename, "fileType", "fileSize", "contentHash", "routingConfidence", "routingStatus", "diaLevel", status, "createdAt")
                    VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, 'SYNCED', %s);
                    ''',
                    (doc_id, target_shard_id, filename, file_ext, file_size, content_hash, confidence, routing_status, profile.level, now)
                )

                chunk_rows = [
                    (str(uuid.uuid4()), doc_id, target_shard_id, idx, content, vec_to_pg(vector), now)
                    for idx, (content, vector) in enumerate(zip(chunks, chunk_embeddings))
                ]
                execute_values(
                    cur,
                    'INSERT INTO document_chunks (id, "documentId", "shardId", "chunkIndex", content, embedding, "createdAt") VALUES %s;',
                    chunk_rows,
                    template="(%s, %s, %s, %s, %s, %s::vector, %s)"
                )

                cur.execute('SELECT COALESCE(SUM("fileSize"), 0) AS total_bytes FROM documents WHERE "shardId" = %s;', (target_shard_id,))
                total_bytes = cur.fetchone()["total_bytes"]

                cur.execute(
                    '''
                    UPDATE knowledge_shards
                    SET "docCount" = "docCount" + 1, "storageSize" = %s, "syncStatus" = 'Synced', "updatedAt" = %s
                    WHERE id = %s;
                    ''',
                    (format_storage_size(total_bytes), now, target_shard_id)
                )
                log_telemetry(cur, "INGEST", filename, profile.level, profile.recommended_path, ocr_pages, 0.0, ext_ms, route_ms, len(chunks))

                # 4. Self-Evolving Shard Split & CSKG Edge Update
                split_info = maybe_split_shard(cur, target_shard_id, now)
                register_shard_entities(cur, target_shard_id, fp_result["entities"])
                cskg_edges = update_cskg_edges_for_shard(cur, target_shard_id)
                if split_info and split_info.get("new_shard_id"):
                    update_cskg_edges_for_shard(cur, split_info["new_shard_id"])
                conn.commit()

                results.append({
                    "filename": filename,
                    "action": "AUTO_CREATED_SHARD" if created_new else routing_status,
                    "dia_level": profile.level,
                    "shard_id": target_shard_id,
                    "shard_title": target_shard_title,
                    "confidence": confidence,
                    "chunks_stored": len(chunks),
                    "entities_detected": fp_result["entities"][:8],
                    "shard_evolved": split_info,
                    "cskg_links_updated": len(cskg_edges),
                })

        return {"status": "completed", "processed": len(results), "results": results}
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
                        cur.execute('UPDATE documents SET "shardId" = %s WHERE "shardId" = %s;', (keep_id, drop_id))
                        cur.execute('UPDATE document_chunks SET "shardId" = %s WHERE "shardId" = %s;', (keep_id, drop_id))
                        cur.execute("DELETE FROM knowledge_shards WHERE id = %s;", (drop_id,))
                        cur.execute('SELECT COUNT(*) AS cnt, COALESCE(SUM("fileSize"), 0) AS tb FROM documents WHERE "shardId" = %s;', (keep_id,))
                        st = cur.fetchone()
                        size_str = "0 MB" if st["tb"] == 0 else format_storage_size(st["tb"])
                        cur.execute(
                            'UPDATE knowledge_shards SET "docCount" = %s, "storageSize" = %s, "updatedAt" = %s WHERE id = %s;',
                            (st["cnt"], size_str, now, keep_id)
                        )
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
            cur.execute('DELETE FROM documents WHERE id = %s RETURNING "shardId";', (document_id,))
            deleted = cur.fetchone()
            if not deleted:
                raise HTTPException(status_code=404, detail="Document not found.")

            shard_id = deleted["shardId"]
            cur.execute('SELECT COUNT(*) AS cnt, COALESCE(SUM("fileSize"), 0) AS total_bytes FROM documents WHERE "shardId" = %s;', (shard_id,))
            stats = cur.fetchone()
            size_str = "0 MB" if stats["total_bytes"] == 0 else format_storage_size(stats["total_bytes"])

            cur.execute(
                'UPDATE knowledge_shards SET "docCount" = %s, "storageSize" = %s, "updatedAt" = %s WHERE id = %s;',
                (stats["cnt"], size_str, now, shard_id)
            )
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

            cur.execute("SELECT id FROM knowledge_shards WHERE id = %s;", (target_shard_id,))
            if not cur.fetchone():
                raise HTTPException(status_code=404, detail="Target shard not found.")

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
                (id, "shardId", filename, "fileType", "fileSize", "contentHash", "routingConfidence", "routingStatus", "diaLevel", status, "createdAt")
                VALUES (%s, %s, %s, %s, %s, NULL, 1.0, 'COPIED', %s, 'SYNCED', %s);
                ''',
                (new_doc_id, target_shard_id, new_filename, src_doc["fileType"], src_doc["fileSize"], src_doc.get("diaLevel", "L0"), now)
            )

            cur.execute(
                'SELECT "chunkIndex", content, embedding::text AS emb FROM document_chunks WHERE "documentId" = %s ORDER BY "chunkIndex" ASC;',
                (document_id,)
            )
            src_chunks = cur.fetchall()
            if src_chunks:
                chunk_rows = [
                    (str(uuid.uuid4()), new_doc_id, target_shard_id, c["chunkIndex"], c["content"], c["emb"], now)
                    for c in src_chunks
                ]
                execute_values(
                    cur,
                    'INSERT INTO document_chunks (id, "documentId", "shardId", "chunkIndex", content, embedding, "createdAt") VALUES %s;',
                    chunk_rows,
                    template="(%s, %s, %s, %s, %s, %s::vector, %s)"
                )

            cur.execute('SELECT COUNT(*) AS cnt, COALESCE(SUM("fileSize"), 0) AS total_bytes FROM documents WHERE "shardId" = %s;', (target_shard_id,))
            stats = cur.fetchone()
            size_str = "0 MB" if stats["total_bytes"] == 0 else format_storage_size(stats["total_bytes"])

            cur.execute(
                'UPDATE knowledge_shards SET "docCount" = %s, "storageSize" = %s, "updatedAt" = %s WHERE id = %s;',
                (stats["cnt"], size_str, now, target_shard_id)
            )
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
        result = await crawl_rack(conn, rack_id, max_pages_safety=max_pages)
        return result
    except ValueError as ve:
        raise HTTPException(status_code=400, detail=str(ve))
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


def query_workspace_chat(payload: ChatQueryRequest):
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
        answer = synthesize_grounded_answer(
            payload.query.strip(),
            chunks,
            model=payload.model,
            online=payload.online,
        )
        return {
            "answer": answer,
            "chunks_used": len(chunks),
            "gas2_trace": gas2_trace,
            "sources": [
                {
                    "title_or_url": c["title_or_url"],
                    "source_type": "rack" if c.get("source_url") else "shard",
                    "score": c["score"],
                }
                for c in chunks
            ],
        }
    finally:
        conn.close()


@app.post("/api/chat/query", name="query_workspace_chat")
async def query_workspace_chat_endpoint(payload: ChatEndpointRequest):
    if not payload.query.strip():
        raise HTTPException(status_code=400, detail="Query cannot be empty.")

    if not _use_pase_orchestrator():
        return await asyncio.to_thread(query_workspace_chat, payload)

    state = PipelineState.from_chat_request(payload.model_dump(exclude={"include_pase_meta"}))
    pipeline = build_default_gas2_orchestrator(get_db_connection)
    run = await pipeline.run(state)
    if run.completion_status == RunStatus.FAILED:
        if run.state.compatibility.level == CompatibilityLevel.BLOCKED:
            raise HTTPException(status_code=400, detail="Invalid pipeline configuration.")
        for error in run.state.errors:
            if error.category == ErrorCategory.AUTHORIZATION:
                raise HTTPException(status_code=400, detail="Invalid source selection.")
        raise HTTPException(status_code=500, detail="Chat query failed.")

    return run.state.to_api_response(include_pase_meta=payload.include_pase_meta)

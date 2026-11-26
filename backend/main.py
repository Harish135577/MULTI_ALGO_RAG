import os
import uuid
from datetime import datetime, timezone
from fastapi import FastAPI, HTTPException, UploadFile, File, Form
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel
import psycopg2
from psycopg2.extras import RealDictCursor
from dotenv import load_dotenv
from ingestion import extract_text, chunk_text, generate_embeddings

# Load DATABASE_URL from the root .env file
load_dotenv(dotenv_path="../.env")
DATABASE_URL = os.getenv("DATABASE_URL")

app = FastAPI(title="S-MRAG Multi-Algo Engine")

# Allow Next.js (localhost:3000) to call FastAPI (localhost:8000)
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

class ShardCreate(BaseModel):
    title: str
    category: str
    isEncrypted: bool = False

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
            cur.execute('SELECT * FROM knowledge_shards ORDER BY "createdAt" DESC;')
            shards = cur.fetchall()
        return {"shards": shards}
    finally:
        conn.close()

@app.post("/api/shards")
def create_shard(payload: ShardCreate):
    shard_id = str(uuid.uuid4())
    now = datetime.now(timezone.utc)
    conn = get_db_connection()
    try:
        with conn.cursor() as cur:
            cur.execute(
                '''
                INSERT INTO knowledge_shards 
                (id, title, category, "docCount", "storageSize", "syncStatus", "isEncrypted", "createdAt", "updatedAt")
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
                RETURNING *;
                ''',
                (shard_id, payload.title, payload.category, 0, "0 MB", "Synced", payload.isEncrypted, now, now)
            )
            new_shard = cur.fetchone()
            conn.commit()
        return new_shard
    finally:
        conn.close()

@app.post("/api/ingest/upload")
async def upload_document(
    shard_id: str = Form(...),
    file: UploadFile = File(...)
):
    file_bytes = await file.read()
    filename = file.filename or "untitled.txt"
    file_ext = filename.lower().split(".")[-1]
    file_size = len(file_bytes)

    # 1. Extract text & chunk
    try:
        raw_text = extract_text(file_bytes, filename)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))

    chunks = chunk_text(raw_text)
    if not chunks:
        raise HTTPException(status_code=400, detail="No readable text found in file.")

    # 2. Generate 384-dim embeddings locally
    embeddings = generate_embeddings(chunks)

    # 3. Store Document & Vector Chunks in Supabase
    doc_id = str(uuid.uuid4())
    now = datetime.now(timezone.utc)
    conn = get_db_connection()
    try:
        with conn.cursor() as cur:
            # Verify shard exists
            cur.execute("SELECT id FROM knowledge_shards WHERE id = %s;", (shard_id,))
            if not cur.fetchone():
                raise HTTPException(status_code=404, detail="Shard ID not found.")

            # Insert Document metadata
            cur.execute(
                '''
                INSERT INTO documents (id, "shardId", filename, "fileType", "fileSize", status, "createdAt")
                VALUES (%s, %s, %s, %s, %s, %s, %s);
                ''',
                (doc_id, shard_id, filename, file_ext, file_size, "SYNCED", now)
            )

            # Insert Vector Chunks
            for idx, (content, vector) in enumerate(zip(chunks, embeddings)):
                chunk_id = str(uuid.uuid4())
                vector_str = "[" + ",".join(map(str, vector)) + "]"
                cur.execute(
                    '''
                    INSERT INTO document_chunks (id, "documentId", "shardId", "chunkIndex", content, embedding, "createdAt")
                    VALUES (%s, %s, %s, %s, %s, %s::vector, %s);
                    ''',
                    (chunk_id, doc_id, shard_id, idx, content, vector_str, now)
                )

            # Update Shard document count
            cur.execute(
                '''
                UPDATE knowledge_shards
                SET "docCount" = "docCount" + 1, "updatedAt" = %s
                WHERE id = %s;
                ''',
                (now, shard_id)
            )
            conn.commit()

        return {
            "status": "success",
            "document_id": doc_id,
            "shard_id": shard_id,
            "filename": filename,
            "chunks_stored": len(chunks)
        }
    finally:
        conn.close()
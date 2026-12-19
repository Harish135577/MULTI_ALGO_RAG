CREATE EXTENSION IF NOT EXISTS vector;

CREATE TABLE IF NOT EXISTS knowledge_shards (
    id TEXT PRIMARY KEY,
    title TEXT NOT NULL,
    category TEXT NOT NULL,
    "docCount" INTEGER NOT NULL DEFAULT 0,
    "storageSize" TEXT NOT NULL DEFAULT '0 MB',
    "syncStatus" TEXT NOT NULL DEFAULT 'Synced',
    "isEncrypted" BOOLEAN NOT NULL DEFAULT false,
    centroid vector(384),
    "resultant" vector(384),
    "simCount" INTEGER NOT NULL DEFAULT 0,
    "simMean" DOUBLE PRECISION NOT NULL DEFAULT 0.0,
    "simM2" DOUBLE PRECISION NOT NULL DEFAULT 0.0,
    "createdAt" TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    "updatedAt" TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS documents (
    id TEXT PRIMARY KEY,
    "shardId" TEXT NOT NULL REFERENCES knowledge_shards(id) ON DELETE CASCADE,
    filename TEXT NOT NULL,
    "fileType" TEXT NOT NULL,
    "fileSize" BIGINT NOT NULL DEFAULT 0,
    "contentHash" TEXT,
    "docVector" vector(384),
    "routingConfidence" DOUBLE PRECISION NOT NULL DEFAULT 1.0,
    "routingStatus" TEXT NOT NULL DEFAULT 'MANUAL',
    "diaLevel" TEXT NOT NULL DEFAULT 'L0',
    status TEXT NOT NULL DEFAULT 'SYNCED',
    "createdAt" TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS scraping_racks (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    url TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'Active',
    "maxDataMb" DOUBLE PRECISION NOT NULL DEFAULT 500.0,
    "maxFileSizeMb" DOUBLE PRECISION NOT NULL DEFAULT 10.0,
    "outputFormat" TEXT NOT NULL DEFAULT 'Markdown (.md)',
    "pagesIndexed" INTEGER NOT NULL DEFAULT 0,
    "usedBytes" BIGINT NOT NULL DEFAULT 0,
    "dataUsedMb" DOUBLE PRECISION NOT NULL DEFAULT 0.0,
    "lastCrawledAt" TIMESTAMPTZ,
    "createdAt" TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    "updatedAt" TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS rack_centroids (
    id TEXT PRIMARY KEY,
    "rackId" TEXT NOT NULL REFERENCES scraping_racks(id) ON DELETE CASCADE,
    centroid vector(384) NOT NULL,
    "createdAt" TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    "updatedAt" TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS document_chunks (
    id TEXT PRIMARY KEY,
    "documentId" TEXT REFERENCES documents(id) ON DELETE CASCADE,
    "shardId" TEXT REFERENCES knowledge_shards(id) ON DELETE CASCADE,
    "rackId" TEXT REFERENCES scraping_racks(id) ON DELETE CASCADE,
    "chunkIndex" INTEGER NOT NULL DEFAULT 0,
    "contentHash" TEXT,
    content TEXT NOT NULL,
    embedding vector(384),
    metadata JSONB DEFAULT '{}'::jsonb,
    "createdAt" TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT document_chunks_owner CHECK (
        ("documentId" IS NOT NULL AND "shardId" IS NOT NULL AND "rackId" IS NULL)
        OR ("documentId" IS NULL AND "shardId" IS NULL AND "rackId" IS NOT NULL)
    )
);

CREATE TABLE IF NOT EXISTS telemetry_logs (
    id TEXT PRIMARY KEY,
    event_type TEXT NOT NULL,
    filename TEXT NOT NULL,
    dia_level TEXT NOT NULL,
    extraction_path TEXT NOT NULL,
    ocr_pages INTEGER NOT NULL DEFAULT 0,
    dia_ms DOUBLE PRECISION NOT NULL DEFAULT 0.0,
    extraction_ms DOUBLE PRECISION NOT NULL DEFAULT 0.0,
    routing_ms DOUBLE PRECISION NOT NULL DEFAULT 0.0,
    chunks_created INTEGER NOT NULL DEFAULT 0,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS quarantine_queue (
    id TEXT PRIMARY KEY,
    filename TEXT NOT NULL,
    "fileType" TEXT NOT NULL,
    "fileSize" BIGINT NOT NULL DEFAULT 0,
    "diaLevel" TEXT NOT NULL DEFAULT 'L4',
    reason TEXT NOT NULL,
    "createdAt" TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS shard_entities (
    "shardId" TEXT NOT NULL REFERENCES knowledge_shards(id) ON DELETE CASCADE,
    entity TEXT NOT NULL,
    frequency INTEGER NOT NULL DEFAULT 1,
    PRIMARY KEY ("shardId", entity)
);

CREATE TABLE IF NOT EXISTS shard_edges (
    "sourceShardId" TEXT NOT NULL REFERENCES knowledge_shards(id) ON DELETE CASCADE,
    "targetShardId" TEXT NOT NULL REFERENCES knowledge_shards(id) ON DELETE CASCADE,
    relation_type TEXT NOT NULL,
    weight DOUBLE PRECISION NOT NULL,
    shared_entities TEXT NOT NULL DEFAULT '',
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    PRIMARY KEY ("sourceShardId", "targetShardId")
);

CREATE INDEX IF NOT EXISTS idx_chunks_shard ON document_chunks ("shardId");
CREATE INDEX IF NOT EXISTS idx_chunks_rack ON document_chunks ("rackId");
CREATE INDEX IF NOT EXISTS idx_chunks_doc ON document_chunks ("documentId");
CREATE INDEX IF NOT EXISTS idx_chunks_fts ON document_chunks USING GIN (to_tsvector('english', content));

CREATE INDEX IF NOT EXISTS idx_documents_shard ON documents ("shardId");
CREATE INDEX IF NOT EXISTS idx_documents_hash ON documents ("contentHash");
CREATE UNIQUE INDEX IF NOT EXISTS idx_documents_shard_hash
    ON documents ("shardId", "contentHash") WHERE "contentHash" IS NOT NULL;
CREATE INDEX IF NOT EXISTS idx_chunks_hash ON document_chunks ("contentHash");
CREATE INDEX IF NOT EXISTS idx_edges_source_weight ON shard_edges ("sourceShardId", weight DESC);
CREATE INDEX IF NOT EXISTS idx_centroids_rack ON rack_centroids ("rackId");

CREATE INDEX IF NOT EXISTS idx_shards_centroid_hnsw
    ON knowledge_shards USING hnsw (centroid vector_cosine_ops);
CREATE INDEX IF NOT EXISTS idx_chunks_embedding_hnsw
    ON document_chunks USING hnsw (embedding vector_cosine_ops);

CREATE TABLE IF NOT EXISTS chat_sessions (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    title TEXT NOT NULL DEFAULT 'New chat',
    shard_ids TEXT[] NOT NULL DEFAULT '{}',
    rack_ids TEXT[] NOT NULL DEFAULT '{}',
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS chat_messages (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    chat_id UUID NOT NULL REFERENCES chat_sessions(id) ON DELETE CASCADE,
    role TEXT NOT NULL CHECK (role IN ('user', 'assistant')),
    content TEXT NOT NULL,
    sources JSONB NOT NULL DEFAULT '[]',
    pase_meta JSONB,
    gas2_trace JSONB,
    chunks_used INTEGER NOT NULL DEFAULT 0,
    model TEXT,
    provider TEXT,
    online BOOLEAN NOT NULL DEFAULT FALSE,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_chat_sessions_updated ON chat_sessions (updated_at DESC);
CREATE INDEX IF NOT EXISTS idx_chat_messages_created ON chat_messages (chat_id, created_at ASC);

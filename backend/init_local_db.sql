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
    "dataUsedMb" DOUBLE PRECISION NOT NULL DEFAULT 0.0,
    "lastCrawledAt" TIMESTAMPTZ,
    "createdAt" TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    "updatedAt" TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS document_chunks (
    id TEXT PRIMARY KEY,
    "documentId" TEXT REFERENCES documents(id) ON DELETE CASCADE,
    "shardId" TEXT REFERENCES knowledge_shards(id) ON DELETE CASCADE,
    "rackId" TEXT REFERENCES scraping_racks(id) ON DELETE CASCADE,
    "chunkIndex" INTEGER NOT NULL DEFAULT 0,
    content TEXT NOT NULL,
    embedding vector(384),
    metadata JSONB DEFAULT '{}'::jsonb,
    "createdAt" TIMESTAMPTZ NOT NULL DEFAULT NOW()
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
    shard_id TEXT NOT NULL,
    entity TEXT NOT NULL,
    frequency INTEGER NOT NULL DEFAULT 1,
    PRIMARY KEY (shard_id, entity)
);

CREATE TABLE IF NOT EXISTS shard_edges (
    source_shard_id TEXT NOT NULL,
    target_shard_id TEXT NOT NULL,
    relation_type TEXT NOT NULL,
    weight DOUBLE PRECISION NOT NULL,
    shared_entities TEXT NOT NULL DEFAULT '',
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    PRIMARY KEY (source_shard_id, target_shard_id)
);

CREATE INDEX IF NOT EXISTS idx_chunks_shard ON document_chunks ("shardId");
CREATE INDEX IF NOT EXISTS idx_chunks_rack ON document_chunks ("rackId");
CREATE INDEX IF NOT EXISTS idx_chunks_doc ON document_chunks ("documentId");
CREATE INDEX IF NOT EXISTS idx_chunks_fts ON document_chunks USING GIN (to_tsvector('english', content));
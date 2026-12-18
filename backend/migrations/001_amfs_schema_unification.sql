BEGIN;

-- Bootstrap missing tables on partially initialized installations.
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

ALTER TABLE knowledge_shards ADD COLUMN IF NOT EXISTS "resultant" vector(384);
ALTER TABLE documents ADD COLUMN IF NOT EXISTS "docVector" vector(384);
ALTER TABLE document_chunks ADD COLUMN IF NOT EXISTS "contentHash" TEXT;
ALTER TABLE scraping_racks
    ADD COLUMN IF NOT EXISTS "usedBytes" BIGINT NOT NULL DEFAULT 0,
    ADD COLUMN IF NOT EXISTS "dataUsedMb" DOUBLE PRECISION NOT NULL DEFAULT 0.0;

-- Older installations tracked MiB only. Prefer an existing byte count.
UPDATE scraping_racks SET "usedBytes" = round("dataUsedMb" * 1048576)::bigint
WHERE "usedBytes" = 0 AND "dataUsedMb" > 0;
UPDATE scraping_racks SET "dataUsedMb" = "usedBytes" / 1048576.0::double precision
WHERE "dataUsedMb" IS DISTINCT FROM "usedBytes" / 1048576.0::double precision;

-- Rename in place so existing composite primary keys follow the columns.
DO $$
BEGIN
    IF EXISTS (SELECT FROM pg_attribute WHERE attrelid = 'shard_entities'::regclass AND attname = 'shard_id' AND NOT attisdropped) THEN
        ALTER TABLE shard_entities RENAME COLUMN shard_id TO "shardId";
    END IF;
    IF EXISTS (SELECT FROM pg_attribute WHERE attrelid = 'shard_edges'::regclass AND attname = 'source_shard_id' AND NOT attisdropped) THEN
        ALTER TABLE shard_edges RENAME COLUMN source_shard_id TO "sourceShardId";
    END IF;
    IF EXISTS (SELECT FROM pg_attribute WHERE attrelid = 'shard_edges'::regclass AND attname = 'target_shard_id' AND NOT attisdropped) THEN
        ALTER TABLE shard_edges RENAME COLUMN target_shard_id TO "targetShardId";
    END IF;
END $$;

-- Keep every document and its chunks. Only the oldest copy retains the dedup key.
WITH ranked AS (
    SELECT id, row_number() OVER (
        PARTITION BY "shardId", "contentHash" ORDER BY "createdAt", id
    ) AS position
    FROM documents WHERE "contentHash" IS NOT NULL
)
UPDATE documents d SET "contentHash" = NULL
FROM ranked r WHERE d.id = r.id AND r.position > 1;

UPDATE document_chunks c SET "shardId" = d."shardId"
FROM documents d WHERE c."documentId" = d.id AND c."shardId" IS NULL AND c."rackId" IS NULL;

-- Enforce new writes immediately. Leave ambiguous legacy rows intact for repair.
DO $$
BEGIN
    IF NOT EXISTS (SELECT FROM pg_constraint WHERE conrelid = 'shard_entities'::regclass AND conname = 'shard_entities_shardId_fkey') THEN
        ALTER TABLE shard_entities ADD CONSTRAINT "shard_entities_shardId_fkey" FOREIGN KEY ("shardId") REFERENCES knowledge_shards(id) ON DELETE CASCADE NOT VALID;
    END IF;
    IF NOT EXISTS (SELECT FROM pg_constraint WHERE conrelid = 'shard_edges'::regclass AND conname = 'shard_edges_sourceShardId_fkey') THEN
        ALTER TABLE shard_edges ADD CONSTRAINT "shard_edges_sourceShardId_fkey" FOREIGN KEY ("sourceShardId") REFERENCES knowledge_shards(id) ON DELETE CASCADE NOT VALID;
    END IF;
    IF NOT EXISTS (SELECT FROM pg_constraint WHERE conrelid = 'shard_edges'::regclass AND conname = 'shard_edges_targetShardId_fkey') THEN
        ALTER TABLE shard_edges ADD CONSTRAINT "shard_edges_targetShardId_fkey" FOREIGN KEY ("targetShardId") REFERENCES knowledge_shards(id) ON DELETE CASCADE NOT VALID;
    END IF;
    IF NOT EXISTS (SELECT FROM pg_constraint WHERE conrelid = 'rack_centroids'::regclass AND conname = 'rack_centroids_rackId_fkey') THEN
        ALTER TABLE rack_centroids ADD CONSTRAINT "rack_centroids_rackId_fkey" FOREIGN KEY ("rackId") REFERENCES scraping_racks(id) ON DELETE CASCADE NOT VALID;
    END IF;
    IF NOT EXISTS (SELECT FROM pg_constraint WHERE conrelid = 'document_chunks'::regclass AND conname = 'document_chunks_owner') THEN
        ALTER TABLE document_chunks ADD CONSTRAINT document_chunks_owner CHECK (
        ("documentId" IS NOT NULL AND "shardId" IS NOT NULL AND "rackId" IS NULL)
        OR ("documentId" IS NULL AND "shardId" IS NULL AND "rackId" IS NOT NULL)
    ) NOT VALID;
    END IF;
END $$;

DO $$
DECLARE
    pending record;
BEGIN
    FOR pending IN
        SELECT conrelid::regclass AS tbl, conname
        FROM pg_constraint
        WHERE NOT convalidated AND (conrelid, conname) IN (
            ('shard_entities'::regclass, 'shard_entities_shardId_fkey'),
            ('shard_edges'::regclass, 'shard_edges_sourceShardId_fkey'),
            ('shard_edges'::regclass, 'shard_edges_targetShardId_fkey'),
            ('rack_centroids'::regclass, 'rack_centroids_rackId_fkey'),
            ('document_chunks'::regclass, 'document_chunks_owner')
        )
    LOOP
        BEGIN
            EXECUTE format('ALTER TABLE %s VALIDATE CONSTRAINT %I', pending.tbl, pending.conname);
        EXCEPTION WHEN foreign_key_violation OR check_violation THEN
            RAISE WARNING 'Repair legacy rows in % and rerun to validate %', pending.tbl, pending.conname;
        END;
    END LOOP;
END $$;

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

COMMIT;

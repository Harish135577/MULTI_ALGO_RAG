CREATE INDEX IF NOT EXISTS idx_shards_centroid_hnsw
    ON knowledge_shards USING hnsw (centroid vector_cosine_ops);
CREATE INDEX IF NOT EXISTS idx_chunks_embedding_hnsw
    ON document_chunks USING hnsw (embedding vector_cosine_ops);

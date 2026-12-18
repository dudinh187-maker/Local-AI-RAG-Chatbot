BEGIN;

CREATE EXTENSION IF NOT EXISTS vector;

ALTER TABLE public.rag_chunks
    ADD COLUMN IF NOT EXISTS embedding vector(1024);

UPDATE public.rag_chunks
SET embedding = embedding_json::text::vector(1024)
WHERE embedding IS NULL AND embedding_json IS NOT NULL;

CREATE INDEX IF NOT EXISTS idx_rag_chunks_embedding_hnsw
    ON public.rag_chunks USING hnsw (embedding vector_cosine_ops)
    WITH (m = 16, ef_construction = 64);

COMMIT;

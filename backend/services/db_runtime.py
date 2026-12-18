"""
Compatibility shim re-exporting RAG primitives from backend.rag.*
for scripts written against haidv's db_runtime interface (e.g., backend/test_rag.py).
Intentionally avoids importing get_connection or register_vector directly to satisfy
AST isolation guardrails (R2.1 & R2.6).
"""

from backend.rag.chunking import (
    extract_between,
    extract_uploaded_pages,
    split_by_headings,
    split_pages_into_chunks,
)
from backend.rag.embedding import (
    MODEL_NAME as EMBEDDING_MODEL,
    create_embedding,
    create_embeddings_batch,
)
from backend.rag.generator import (
    GENERATION_MODEL,
    generate_answer,
    generate_answer as generate_rag_answer,
)
from backend.rag.pipeline import (
    answer_question,
    answer_question as run_rag_pipeline,
)
from backend.rag.retriever import (
    MAX_SCORE_DROP,
    SIMILARITY_THRESHOLD,
    TOP_K,
    _cosine_similarity,
    retrieve,
)

__all__ = [
    "EMBEDDING_MODEL",
    "GENERATION_MODEL",
    "MAX_SCORE_DROP",
    "SIMILARITY_THRESHOLD",
    "TOP_K",
    "_cosine_similarity",
    "answer_question",
    "create_embedding",
    "create_embeddings_batch",
    "extract_between",
    "extract_uploaded_pages",
    "generate_answer",
    "generate_rag_answer",
    "retrieve",
    "run_rag_pipeline",
    "split_by_headings",
    "split_pages_into_chunks",
]

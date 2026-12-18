import json
import math
import os
from backend.core.fast_cache import RAG_RETRIEVAL_CACHE
from backend.database.connection import (
    detect_pgvector_column as _detect_pgvector_column,
    get_connection,
    register_pgvector,
)
from backend.rag.embedding import create_embedding

TOP_K = int(os.getenv("RAG_TOP_K", "3"))
SIMILARITY_THRESHOLD = float(os.getenv("RAG_SIMILARITY_THRESHOLD", "0.50"))
MAX_SCORE_DROP = float(os.getenv("RAG_MAX_SCORE_DROP", "0.14"))


def _cosine_similarity(vec_a: list[float], vec_b: list[float]) -> float:
    if not vec_a or not vec_b or len(vec_a) != len(vec_b):
        return 0.0
    dot = 0.0
    norm_a = 0.0
    norm_b = 0.0
    for a, b in zip(vec_a, vec_b):
        dot += a * b
        norm_a += a * a
        norm_b += b * b
    if norm_a == 0.0 or norm_b == 0.0:
        return 0.0
    return dot / (math.sqrt(norm_a) * math.sqrt(norm_b))


def retrieve(question: str, include_draft: bool = False, top_k: int | None = None) -> dict:
    """
    Tìm kiếm các chunks liên quan đến câu hỏi.
    Hỗ trợ tham số top_k (mặc định đọc từ RAG_TOP_K=3) và lọc MAX_SCORE_DROP từ haidv.
    - Nếu CSDL có cột `embedding` (pgvector Docker): dùng trực tiếp toán tử `<=>`.
    - Nếu CSDL cục bộ dùng `embedding_json` (JSONB): tính Cosine Similarity 1024 chiều bằng Python.
    """
    if not question or not question.strip():
        raise ValueError("Câu hỏi không được để trống.")

    effective_top_k = top_k if top_k and top_k > 0 else TOP_K
    rag_cache_key = (
        f"rag:{question.strip().lower()}|{int(include_draft)}|{effective_top_k}"
        f"|{id(get_connection)}|{id(create_embedding)}"
    )
    cached_rag = RAG_RETRIEVAL_CACHE.get(rag_cache_key)
    if cached_rag is not None:
        return dict(cached_rag)

    # 1. Kiểm tra kết nối DB trước khi gọi model embedding (tránh tốn thời gian swap VRAM nếu DB lỗi)
    with get_connection() as conn:
        has_pgvector = _detect_pgvector_column(conn)

    # 2. Tạo embedding 1024 chiều cho câu hỏi bằng BGE-M3
    question_embedding = create_embedding(question)
    if len(question_embedding) != 1024:
        raise ValueError("Embedding câu hỏi không có 1024 chiều.")

    results = []

    # 3. Tìm kiếm trong PostgreSQL
    with get_connection() as conn:
        if has_pgvector:
            from pgvector import Vector

            register_pgvector(conn)
            with conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT
                        rc.chunk_id,
                        rd.file_name,
                        rc.chunk_index,
                        rc.source_page,
                        rc.chunk_content,
                        1 - (rc.embedding <=> %s) AS similarity
                    FROM rag_chunks rc
                    JOIN rag_documents rd
                        ON rc.document_id = rd.document_id
                    WHERE
                        (%s OR rd.status = 'approved')
                        AND rc.embedding IS NOT NULL
                    ORDER BY rc.embedding <=> %s::vector
                    LIMIT %s;
                    """,
                    (
                        Vector(question_embedding),
                        include_draft,
                        Vector(question_embedding),
                        effective_top_k,
                    ),
                )
                rows = cur.fetchall()

            for row in rows:
                results.append(
                    {
                        "chunk_id": row[0],
                        "file_name": row[1],
                        "chunk_index": row[2],
                        "source_page": row[3],
                        "text": row[4],
                        "similarity": round(float(row[5]), 4),
                    }
                )
        else:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT
                        rc.chunk_id,
                        rd.file_name,
                        rc.chunk_index,
                        rc.source_page,
                        rc.chunk_content,
                        rc.embedding_json
                    FROM rag_chunks rc
                    JOIN rag_documents rd
                        ON rc.document_id = rd.document_id
                    WHERE
                        (%s OR rd.status = 'approved')
                        AND rc.embedding_json IS NOT NULL;
                    """,
                    (include_draft,),
                )
                rows = cur.fetchall()

            scored = []
            for row in rows:
                raw_emb = row[5]
                emb = json.loads(raw_emb) if isinstance(raw_emb, str) else raw_emb
                sim = (
                    _cosine_similarity(question_embedding, emb)
                    if isinstance(emb, list) and len(emb) == 1024
                    else 0.0
                )
                scored.append(
                    {
                        "chunk_id": row[0],
                        "file_name": row[1],
                        "chunk_index": row[2],
                        "source_page": row[3],
                        "text": row[4],
                        "similarity": round(float(sim), 4),
                    }
                )

            scored.sort(key=lambda item: item["similarity"], reverse=True)
            results = scored[:effective_top_k]

    # 4. Lọc theo ngưỡng cứng (SIMILARITY_THRESHOLD) và độ rơi tương đối (MAX_SCORE_DROP)
    top_score = results[0]["similarity"] if results else 0.0
    relevant_results = [
        item
        for item in results
        if item["similarity"] >= SIMILARITY_THRESHOLD
        and (top_score - item["similarity"]) <= MAX_SCORE_DROP
    ]

    if not relevant_results:
        out = {
            "status": "not_found",
            "answer": None,
            "sources": [],
        }
        RAG_RETRIEVAL_CACHE.set(rag_cache_key, out)
        return out

    out = {
        "status": "success",
        "answer": None,
        "sources": relevant_results,
    }
    RAG_RETRIEVAL_CACHE.set(rag_cache_key, out)
    return out

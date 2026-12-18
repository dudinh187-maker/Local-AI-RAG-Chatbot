import json
from backend.database.connection import get_connection, register_pgvector
from backend.rag.embedding import create_embeddings_batch
from backend.rag.retriever import _detect_pgvector_column


def sync_missing_embeddings() -> dict:
    """
    Tìm các dòng trong rag_chunks chưa có vector 1024 chiều và bổ sung bằng BGE-M3.
    Không ghi đè hay xóa bất kỳ dữ liệu hiện có nào.
    """
    with get_connection() as conn:
        has_pgvector = _detect_pgvector_column(conn)
        col_name = "embedding" if has_pgvector else "embedding_json"

        with conn.cursor() as cur:
            cur.execute(
                f"""
                SELECT chunk_id, chunk_content
                FROM rag_chunks
                WHERE {col_name} IS NULL
                ORDER BY chunk_id ASC;
                """
            )
            missing = cur.fetchall()

        if not missing:
            return {"synced": 0, "totalMissing": 0, "available": True}

        if has_pgvector:
            from pgvector import Vector

            register_pgvector(conn)

        synced = 0
        batch_size = 8
        for i in range(0, len(missing), batch_size):
            batch = missing[i : i + batch_size]
            vectors = create_embeddings_batch([row[1] for row in batch])
            with conn.cursor() as cur:
                for (chunk_id, _), vec in zip(batch, vectors):
                    if isinstance(vec, list) and len(vec) == 1024:
                        if has_pgvector:
                            cur.execute(
                                "UPDATE rag_chunks SET embedding = %s WHERE chunk_id = %s;",
                                (Vector(vec), chunk_id),
                            )
                        else:
                            cur.execute(
                                "UPDATE rag_chunks SET embedding_json = %s::jsonb WHERE chunk_id = %s;",
                                (json.dumps(vec), chunk_id),
                            )
                        synced += 1
            conn.commit()

        return {"synced": synced, "totalMissing": len(missing), "available": synced > 0}

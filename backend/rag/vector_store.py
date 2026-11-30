
import json
from pathlib import Path

from pgvector.psycopg import register_vector

from database.connection import get_connection


# Đường dẫn file embeddings
PROJECT_ROOT = Path(__file__).resolve().parents[2]
EMBEDDINGS_FILE = (
    PROJECT_ROOT / "02_Data" / "processed" / "embeddings.jsonl"
)

# ID tài liệu đã tạo trong rag_documents
DOCUMENT_ID = 1


def load_embeddings():
    """Đọc các chunks và embeddings từ JSONL."""

    records = []

    with open(EMBEDDINGS_FILE, "r", encoding="utf-8") as file:
        for line in file:
            if line.strip():
                records.append(json.loads(line))

    return records


def store_embeddings():
    """Lưu chunks và embeddings vào PostgreSQL."""

    records = load_embeddings()

    if not records:
        print("Không có dữ liệu embedding.")
        return

    with get_connection() as conn:
        register_vector(conn)

        with conn.cursor() as cur:
            for record in records:
                cur.execute(
                    """
                    INSERT INTO rag_chunks (
                        document_id,
                        chunk_index,
                        chunk_content,
                        source_page,
                        embedding
                    )
                    VALUES (%s, %s, %s, %s, %s)
                    ON CONFLICT (document_id, chunk_index)
                    DO UPDATE SET
                        chunk_content = EXCLUDED.chunk_content,
                        source_page = EXCLUDED.source_page,
                        embedding = EXCLUDED.embedding;
                    """,
                    (
                       (
    DOCUMENT_ID,
    record["chunk_index"],
    record["text"],
    record["page"],
    record["embedding"]
)
                    )
                )

        # Kiểm tra số chunks đã lưu
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT COUNT(*)
                FROM rag_chunks
                WHERE document_id = %s;
                """,
                (DOCUMENT_ID,)
            )

            total = cur.fetchone()[0]

    print(f"Đã xử lý {len(records)} chunks.")
    print(f"Tổng số chunks trong database: {total}")


if __name__ == "__main__":
    store_embeddings()

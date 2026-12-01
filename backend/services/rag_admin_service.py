import json
from datetime import datetime, timezone
from backend.services.db_runtime import (
    create_embeddings_batch,
    detect_pgvector_column,
    extract_uploaded_pages,
    get_connection,
    split_pages_into_chunks,
)


def ingest_rag_document(
    admin_username: str,
    file_name: str,
    status: str,
    raw_bytes: bytes | None = None,
    raw_text: str | None = None,
    document_id: int | None = None,
) -> dict:
    """
    Kết nối chuỗi hàm Python:
    extract_uploaded_pages() -> split_pages_into_chunks() -> create_embeddings_batch()
    để lưu tài liệu vào rag_documents & rag_chunks (US-07).
    """
    clean_name = (file_name or "").strip()
    if not clean_name or len(clean_name) > 255 or "\x00" in clean_name:
        raise ValueError("Tên tài liệu phải có từ 1 đến 255 ký tự.")

    doc_status = status if status in ("draft", "approved") else "approved"

    if raw_bytes is not None:
        pages = extract_uploaded_pages(clean_name, raw_bytes)
        file_path = ""
    else:
        content = (raw_text or "").strip()
        if len(content) < 15:
            raise ValueError("Vui lòng nhập nội dung từ 15 ký tự trở lên.")
        pages = [{"page": 1, "text": content}]
        file_path = f"custom/{clean_name}"

    chunks = split_pages_into_chunks(pages)
    total_chars = sum(len(c["text"]) for c in chunks)
    if total_chars < 15:
        hint = " Nếu đây là bản PDF scan ảnh, hãy nhận dạng văn bản (OCR) rồi tải lại." if clean_name.lower().endswith(".pdf") else ""
        raise ValueError(f"Tệp không có đủ văn bản để nạp.{hint}")

    vectors = create_embeddings_batch([c["text"] for c in chunks])
    vectors_created = sum(1 for v in vectors if isinstance(v, list) and len(v) == 1024)
    if vectors_created != len(chunks) and (document_id is not None or doc_status == "approved"):
        raise RuntimeError("BGE-M3 chưa tạo đủ vector. Vui lòng thử lại khi Ollama sẵn sàng.")
    uploaded_at = datetime.now(timezone.utc).isoformat()

    with get_connection() as conn:
        has_pgvector = detect_pgvector_column(conn)
        if has_pgvector:
            from pgvector import Vector
            from pgvector.psycopg import register_vector

            register_vector(conn)

        with conn.cursor() as cur:
            cur.execute("SELECT admin_id FROM admin_users WHERE username = %s;", (admin_username,))
            admin_row = cur.fetchone()
            uploaded_by = admin_row[0] if admin_row else None

            if document_id is None:
                cur.execute(
                    """
                    INSERT INTO rag_documents (uploaded_by, file_name, file_path, status, uploaded_at)
                    VALUES (%s, %s, %s, %s, %s)
                    RETURNING document_id;
                    """,
                    (uploaded_by, clean_name, file_path, doc_status, uploaded_at),
                )
                document_id = int(cur.fetchone()[0])
            else:
                cur.execute(
                    """
                    UPDATE rag_documents
                    SET uploaded_by = %s, file_name = %s, file_path = %s, status = %s, uploaded_at = %s
                    WHERE document_id = %s;
                    """,
                    (uploaded_by, clean_name, file_path, doc_status, uploaded_at, document_id),
                )
                if cur.rowcount == 0:
                    raise LookupError("Không tìm thấy tài liệu RAG.")
                cur.execute("DELETE FROM rag_chunks WHERE document_id = %s;", (document_id,))

            if has_pgvector:
                for idx, (chunk, vec) in enumerate(zip(chunks, vectors), start=1):
                    cur.execute(
                        """
                        INSERT INTO rag_chunks (document_id, chunk_index, chunk_content, source_page, embedding)
                        VALUES (%s, %s, %s, %s, %s);
                        """,
                        (
                            document_id,
                            idx,
                            chunk["text"],
                            chunk["page"],
                            Vector(vec) if isinstance(vec, list) else None,
                        ),
                    )
            else:
                for idx, (chunk, vec) in enumerate(zip(chunks, vectors), start=1):
                    cur.execute(
                        """
                        INSERT INTO rag_chunks (document_id, chunk_index, chunk_content, source_page, embedding_json)
                        VALUES (%s, %s, %s, %s, %s::jsonb);
                        """,
                        (
                            document_id,
                            idx,
                            chunk["text"],
                            chunk["page"],
                            json.dumps(vec) if isinstance(vec, list) else None,
                        ),
                    )

        conn.commit()

    return {
        "documentId": document_id,
        "chunksCreated": len(chunks),
        "vectorsCreated": vectors_created,
    }

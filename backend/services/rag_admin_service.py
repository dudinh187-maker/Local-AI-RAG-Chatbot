import json
from datetime import datetime, timezone
from pathlib import Path
from backend.core.fast_cache import invalidate_knowledge_caches
from backend.database.connection import get_connection, register_pgvector
from backend.nlp.text_normalizer import strip_vietnamese_tones
from backend.rag.chunking import split_pages_into_chunks
from backend.rag.document_loader import extract_uploaded_pages
from backend.rag.embedding import create_embeddings_batch
from backend.rag.retriever import _detect_pgvector_column

_PROJECT_ROOT = Path(__file__).resolve().parents[2]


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
        has_pgvector = _detect_pgvector_column(conn)
        if has_pgvector:
            from pgvector import Vector

            register_pgvector(conn)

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
                    norm_txt = strip_vietnamese_tones(chunk["text"]).lower()
                    try:
                        cur.execute(
                            """
                            INSERT INTO rag_chunks (document_id, chunk_index, chunk_content, search_text_norm, source_page, embedding)
                            VALUES (%s, %s, %s, %s, %s, %s);
                            """,
                            (
                                document_id,
                                idx,
                                chunk["text"],
                                norm_txt,
                                chunk["page"],
                                Vector(vec) if isinstance(vec, list) else None,
                            ),
                        )
                    except Exception:
                        conn.rollback()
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
                    norm_txt = strip_vietnamese_tones(chunk["text"]).lower()
                    try:
                        cur.execute(
                            """
                            INSERT INTO rag_chunks (document_id, chunk_index, chunk_content, search_text_norm, source_page, embedding_json)
                            VALUES (%s, %s, %s, %s, %s, %s::jsonb);
                            """,
                            (
                                document_id,
                                idx,
                                chunk["text"],
                                norm_txt,
                                chunk["page"],
                                json.dumps(vec) if isinstance(vec, list) else None,
                            ),
                        )
                    except Exception:
                        conn.rollback()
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

    invalidate_knowledge_caches()
    return {
        "documentId": document_id,
        "chunksCreated": len(chunks),
        "vectorsCreated": vectors_created,
    }


def ensure_rag_hnsw_index() -> dict:
    """Tạo index HNSW trên cột embedding của rag_chunks nếu PostgreSQL có pgvector."""
    with get_connection() as conn:
        has_pgvector = _detect_pgvector_column(conn)
        if not has_pgvector:
            return {"created": False, "hasPgvector": False}
        with conn.cursor() as cur:
            cur.execute(
                """
                CREATE INDEX IF NOT EXISTS idx_rag_chunks_embedding_hnsw
                    ON rag_chunks USING hnsw (embedding vector_cosine_ops)
                    WITH (m = 16, ef_construction = 64);
                """
            )
        conn.commit()
    return {"created": True, "hasPgvector": True}


def sync_raw_markdown_documents(
    raw_dir: Path | None = None,
    admin_username: str = "admin",
    force_replace: bool = False,
) -> dict:
    """Quét 02_Data/raw/*.md, nạp (hoặc thay thế khi force_replace=True) tài liệu và đảm bảo HNSW index."""
    target_dir = raw_dir or (_PROJECT_ROOT / "02_Data" / "raw")
    md_files = sorted(target_dir.glob("*.md")) if target_dir.exists() else []

    with get_connection() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT document_id, file_name FROM rag_documents;")
            existing_map = {str(r[1]): int(r[0]) for r in cur.fetchall() if r and r[1]}

    ingested: list[dict] = []
    replaced: list[dict] = []
    skipped: list[str] = []
    for fpath in md_files:
        existing_id = existing_map.get(fpath.name)
        if existing_id is not None and not force_replace:
            skipped.append(fpath.name)
            continue
        res = ingest_rag_document(
            admin_username=admin_username,
            file_name=fpath.name,
            status="approved",
            raw_bytes=fpath.read_bytes(),
            document_id=existing_id if (existing_id is not None and force_replace) else None,
        )
        if existing_id is not None and force_replace:
            replaced.append({"fileName": fpath.name, **res})
        else:
            ingested.append({"fileName": fpath.name, **res})
            existing_map[fpath.name] = int(res["documentId"])

    hnsw_info = ensure_rag_hnsw_index()
    if ingested or replaced:
        invalidate_knowledge_caches()
    return {
        "ingested": ingested,
        "replaced": replaced,
        "skipped": skipped,
        "hnswIndex": hnsw_info,
    }

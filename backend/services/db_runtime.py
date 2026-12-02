import csv
import io
import json
import math
import os
import re
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

import psycopg
import requests
from dotenv import load_dotenv
from pypdf import PdfReader

PROJECT_ROOT = Path(__file__).resolve().parents[2]
BACKEND_DIR = PROJECT_ROOT / "backend"

# Đảm bảo các file gốc trong backend/rag/ (dùng `from rag...`, `from database...`)
# hoạt động nguyên vẹn mà không cần sửa bất kỳ dòng nào của nhánh main.
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

PG_ENV_PATH = PROJECT_ROOT / ".postgresql" / "connection.env"
ROOT_ENV_PATH = PROJECT_ROOT / ".env"

if PG_ENV_PATH.exists():
    load_dotenv(PG_ENV_PATH, override=False)
if ROOT_ENV_PATH.exists():
    load_dotenv(ROOT_ENV_PATH, override=False)

# Thiết lập giá trị mặc định khớp với docker-compose.yml của nhóm trên main
os.environ.setdefault("DB_HOST", "127.0.0.1")
os.environ.setdefault("DB_PORT", "5433")
os.environ.setdefault("DB_NAME", "rag_chatbot")
os.environ.setdefault("DB_USER", "postgres")
os.environ.setdefault("DB_PASSWORD", "123456")

from database.connection import get_connection as _base_get_connection  # noqa: E402
from rag.embedding import MODEL_NAME as DEFAULT_EMBEDDING_MODEL  # noqa: E402
from rag.embedding import create_embedding as _main_create_embedding  # noqa: E402
from rag.generator import GENERATION_MODEL as DEFAULT_GENERATION_MODEL  # noqa: E402
from rag.generator import SYSTEM_PROMPT  # noqa: E402
from rag.pipeline import answer_question as _main_answer_question  # noqa: E402
from rag.retriever import SIMILARITY_THRESHOLD, TOP_K  # noqa: E402
from rag.retriever import retrieve as _main_retrieve  # noqa: E402

OLLAMA_BASE_URL = os.getenv("OLLAMA_URL", "http://127.0.0.1:11434").rstrip("/")
EMBEDDING_MODEL = os.getenv("EMBEDDING_MODEL", DEFAULT_EMBEDDING_MODEL)
GENERATION_MODEL = os.getenv("GENERATION_MODEL", DEFAULT_GENERATION_MODEL)

_HAS_PGVECTOR_COLUMN: bool | None = None


def get_db_config() -> dict:
    return {
        "host": os.getenv("DB_HOST", "127.0.0.1"),
        "port": int(os.getenv("DB_PORT", "5433")),
        "dbname": os.getenv("DB_NAME", "rag_chatbot"),
        "user": os.getenv("DB_USER", "postgres"),
        "password": os.getenv("DB_PASSWORD", "123456"),
    }


def get_connection():
    """Kết nối PostgreSQL qua cấu hình chung của dự án."""
    cfg = get_db_config()
    return psycopg.connect(
        host=cfg["host"],
        port=cfg["port"],
        dbname=cfg["dbname"],
        user=cfg["user"],
        password=cfg["password"],
        connect_timeout=4,
    )


def ensure_local_postgresql_started() -> bool:
    """Kiểm tra kết nối PostgreSQL; nếu có cụm .postgresql cục bộ đang tắt thì tự khởi chạy."""
    try:
        with get_connection() as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT 1;")
                return True
    except Exception:
        pass

    if os.getenv("DB_RUNTIME") == "docker":
        return False

    runtime_dir = PROJECT_ROOT / ".postgresql"
    cluster_dir = runtime_dir / "cluster"
    pg_ctl = runtime_dir / "pgsql" / "bin" / "pg_ctl.exe"
    log_file = runtime_dir / "postgresql.log"

    if not (cluster_dir / "PG_VERSION").exists() or not pg_ctl.exists():
        return False

    cfg = get_db_config()
    subprocess.run(
        [
            str(pg_ctl),
            "-D",
            str(cluster_dir),
            "-l",
            str(log_file),
            "-o",
            f"-p {cfg['port']} -h 127.0.0.1",
            "-w",
            "start",
        ],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        check=False,
    )

    try:
        with get_connection() as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT 1;")
                return True
    except Exception:
        return False


def detect_pgvector_column(conn, refresh: bool = False) -> bool:
    global _HAS_PGVECTOR_COLUMN
    if _HAS_PGVECTOR_COLUMN is not None and not refresh:
        return _HAS_PGVECTOR_COLUMN

    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT EXISTS (
                SELECT 1
                FROM information_schema.columns
                WHERE table_schema = 'public'
                  AND table_name = 'rag_chunks'
                  AND column_name = 'embedding'
            );
            """
        )
        _HAS_PGVECTOR_COLUMN = bool(cur.fetchone()[0])
    return _HAS_PGVECTOR_COLUMN


def ensure_schema_and_seed() -> None:
    """
    Tự động bổ sung bảng/cột còn thiếu so với 02_Data/schema.sql (an toàn, không xóa dữ liệu)
    và tự nạp 20 gói dịch vụ + 8 đoạn RAG mẫu từ 02_Data/processed/ nếu bảng đang trống (0 dòng).
    """
    with get_connection() as conn:
        has_vector_ext = False
        with conn.cursor() as cur:
            try:
                cur.execute("SAVEPOINT sp_vector_ext;")
                cur.execute("CREATE EXTENSION IF NOT EXISTS vector;")
                cur.execute("RELEASE SAVEPOINT sp_vector_ext;")
                has_vector_ext = True
            except Exception:
                cur.execute("ROLLBACK TO SAVEPOINT sp_vector_ext;")

            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS service_plans (
                    plan_code VARCHAR(30) PRIMARY KEY,
                    service_category VARCHAR(30) NOT NULL
                        CHECK (service_category IN ('CLOUD_SERVER', 'CLOUD_VPS', 'EMAIL_SERVER', 'COLOCATION')),
                    plan_name VARCHAR(100) NOT NULL UNIQUE,
                    price_vnd BIGINT NOT NULL CHECK (price_vnd > 0),
                    cpu_model VARCHAR(100),
                    vcpu INT,
                    ram_base_gb DECIMAL(5,2),
                    ram_bonus_gb DECIMAL(5,2) DEFAULT 0,
                    storage_gb INT,
                    service_details TEXT,
                    promotion TEXT,
                    source_page INT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS conversation_sessions (
                    session_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
                    session_token VARCHAR(64) NOT NULL,
                    created_at TIMESTAMPTZ DEFAULT CURRENT_TIMESTAMP,
                    last_activity TIMESTAMPTZ DEFAULT CURRENT_TIMESTAMP
                );

                CREATE TABLE IF NOT EXISTS chat_messages (
                    message_id SERIAL PRIMARY KEY,
                    session_id UUID NOT NULL REFERENCES conversation_sessions(session_id) ON DELETE CASCADE,
                    role VARCHAR(20) NOT NULL CHECK (role IN ('user', 'assistant')),
                    content TEXT NOT NULL,
                    intent_type VARCHAR(50),
                    cited_sources JSONB DEFAULT '[]'::jsonb,
                    latency_ms INT,
                    created_at TIMESTAMPTZ DEFAULT CURRENT_TIMESTAMP
                );

                CREATE TABLE IF NOT EXISTS admin_users (
                    admin_id SERIAL PRIMARY KEY,
                    username VARCHAR(50) UNIQUE NOT NULL,
                    password_hash VARCHAR(255) NOT NULL,
                    created_at TIMESTAMPTZ DEFAULT CURRENT_TIMESTAMP
                );

                CREATE TABLE IF NOT EXISTS rag_documents (
                    document_id SERIAL PRIMARY KEY,
                    uploaded_by INT REFERENCES admin_users(admin_id) ON DELETE SET NULL,
                    file_name VARCHAR(255) NOT NULL,
                    file_path VARCHAR(500) NOT NULL,
                    status VARCHAR(30) NOT NULL DEFAULT 'draft'
                        CHECK (status IN ('draft', 'approved', 'archived')),
                    uploaded_at TIMESTAMPTZ DEFAULT CURRENT_TIMESTAMP
                );
                """
            )

            if has_vector_ext:
                cur.execute(
                    """
                    CREATE TABLE IF NOT EXISTS rag_chunks (
                        chunk_id SERIAL PRIMARY KEY,
                        document_id INT NOT NULL REFERENCES rag_documents(document_id) ON DELETE CASCADE,
                        chunk_index INT NOT NULL,
                        chunk_content TEXT NOT NULL,
                        source_page INT,
                        embedding vector(1024),
                        UNIQUE (document_id, chunk_index)
                    );
                    """
                )
            else:
                cur.execute(
                    """
                    CREATE TABLE IF NOT EXISTS rag_chunks (
                        chunk_id SERIAL PRIMARY KEY,
                        document_id INT NOT NULL REFERENCES rag_documents(document_id) ON DELETE CASCADE,
                        chunk_index INT NOT NULL,
                        chunk_content TEXT NOT NULL,
                        source_page INT,
                        embedding_json JSONB,
                        UNIQUE (document_id, chunk_index)
                    );
                    """
                )

            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS contact_leads (
                    lead_id SERIAL PRIMARY KEY,
                    ticket_code VARCHAR(32) UNIQUE,
                    session_id UUID REFERENCES conversation_sessions(session_id) ON DELETE SET NULL,
                    full_name VARCHAR(150) NOT NULL,
                    phone VARCHAR(20) NOT NULL,
                    email VARCHAR(150),
                    service_interest VARCHAR(100),
                    note TEXT,
                    admin_note TEXT DEFAULT '',
                    status VARCHAR(30) DEFAULT 'new'
                        CHECK (status IN ('new', 'contacted', 'closed')),
                    created_at TIMESTAMPTZ DEFAULT CURRENT_TIMESTAMP,
                    updated_at TIMESTAMPTZ
                );

                CREATE TABLE IF NOT EXISTS newsletter_subscribers (
                    subscriber_id SERIAL PRIMARY KEY,
                    email VARCHAR(150) NOT NULL UNIQUE,
                    subscribed_at TIMESTAMPTZ DEFAULT CURRENT_TIMESTAMP
                );

                ALTER TABLE contact_leads ADD COLUMN IF NOT EXISTS ticket_code VARCHAR(32);
                ALTER TABLE contact_leads ADD COLUMN IF NOT EXISTS note TEXT;
                ALTER TABLE contact_leads ADD COLUMN IF NOT EXISTS admin_note TEXT DEFAULT '';
                ALTER TABLE contact_leads ADD COLUMN IF NOT EXISTS updated_at TIMESTAMPTZ;
                ALTER TABLE contact_leads ALTER COLUMN email DROP NOT NULL;

                UPDATE contact_leads
                SET ticket_code = '168W-' || LPAD(lead_id::text, 4, '0')
                WHERE ticket_code IS NULL;

                CREATE UNIQUE INDEX IF NOT EXISTS uq_conversation_sessions_token
                    ON conversation_sessions(session_token);
                CREATE UNIQUE INDEX IF NOT EXISTS uq_contact_leads_ticket_code
                    ON contact_leads(ticket_code);
                CREATE INDEX IF NOT EXISTS idx_chat_messages_session
                    ON chat_messages(session_id);
                CREATE INDEX IF NOT EXISTS idx_rag_chunks_document
                    ON rag_chunks(document_id);
                CREATE INDEX IF NOT EXISTS idx_contact_leads_session
                    ON contact_leads(session_id);
                """
            )
        conn.commit()

        has_pgvector = detect_pgvector_column(conn, refresh=True)
        _seed_if_empty(conn, has_pgvector)


def _seed_if_empty(conn, has_pgvector: bool) -> None:
    plans_csv = PROJECT_ROOT / "02_Data" / "processed" / "service_plans.csv"
    embeddings_jsonl = PROJECT_ROOT / "02_Data" / "processed" / "embeddings.jsonl"

    with conn.cursor() as cur:
        cur.execute("SELECT COUNT(*) FROM service_plans;")
        plan_count = int(cur.fetchone()[0])

        if plan_count == 0 and plans_csv.exists():
            with open(plans_csv, "r", encoding="utf-8-sig") as f:
                reader = csv.DictReader(f)
                for row in reader:
                    cur.execute(
                        """
                        INSERT INTO service_plans (
                            plan_code, service_category, plan_name, price_vnd,
                            cpu_model, vcpu, ram_base_gb, ram_bonus_gb,
                            storage_gb, service_details, promotion, source_page
                        ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                        ON CONFLICT (plan_code) DO NOTHING;
                        """,
                        (
                            row["plan_code"].strip(),
                            row["service_category"].strip(),
                            row["plan_name"].strip(),
                            int(row["price_vnd"]),
                            row.get("cpu_model") or None,
                            int(row["vcpu"]) if row.get("vcpu") else None,
                            float(row["ram_base_gb"]) if row.get("ram_base_gb") else None,
                            float(row["ram_bonus_gb"]) if row.get("ram_bonus_gb") else 0.0,
                            int(row["storage_gb"]) if row.get("storage_gb") else None,
                            row.get("service_details") or None,
                            row.get("promotion") or None,
                            int(row["source_page"]),
                        ),
                    )
            conn.commit()

        cur.execute("SELECT COUNT(*) FROM rag_documents;")
        doc_count = int(cur.fetchone()[0])

        if doc_count == 0 and embeddings_jsonl.exists():
            records = []
            with open(embeddings_jsonl, "r", encoding="utf-8") as f:
                for line in f:
                    if line.strip():
                        records.append(json.loads(line))

            if records:
                if has_pgvector:
                    from pgvector import Vector
                    from pgvector.psycopg import register_vector

                    register_vector(conn)

                cur.execute(
                    """
                    INSERT INTO rag_documents (uploaded_by, file_name, file_path, status, uploaded_at)
                    VALUES (NULL, %s, %s, 'approved', %s)
                    RETURNING document_id;
                    """,
                    (
                        "bang_gia_cloud_vps.pdf",
                        "02_Data/raw/bang_gia_cloud_vps.pdf",
                        datetime.now(timezone.utc).isoformat(),
                    ),
                )
                doc_id = int(cur.fetchone()[0])

                for rec in records:
                    vec = rec.get("embedding")
                    if has_pgvector:
                        cur.execute(
                            """
                            INSERT INTO rag_chunks (document_id, chunk_index, chunk_content, source_page, embedding)
                            VALUES (%s, %s, %s, %s, %s)
                            ON CONFLICT (document_id, chunk_index) DO NOTHING;
                            """,
                            (
                                doc_id,
                                int(rec["chunk_index"]),
                                rec["text"],
                                int(rec["page"]),
                                Vector(vec) if isinstance(vec, list) else None,
                            ),
                        )
                    else:
                        cur.execute(
                            """
                            INSERT INTO rag_chunks (document_id, chunk_index, chunk_content, source_page, embedding_json)
                            VALUES (%s, %s, %s, %s, %s::jsonb)
                            ON CONFLICT (document_id, chunk_index) DO NOTHING;
                            """,
                            (
                                doc_id,
                                int(rec["chunk_index"]),
                                rec["text"],
                                int(rec["page"]),
                                json.dumps(vec) if isinstance(vec, list) else None,
                            ),
                        )
                conn.commit()


def create_embedding(text: str) -> list[float]:
    cleaned = (text or "").strip()
    if not cleaned:
        raise ValueError("Nội dung cần tạo embedding không được để trống.")
    if OLLAMA_BASE_URL in ("http://127.0.0.1:11434", "http://localhost:11434") and EMBEDDING_MODEL == DEFAULT_EMBEDDING_MODEL:
        vec = _main_create_embedding(cleaned)
    else:
        resp = requests.post(
            f"{OLLAMA_BASE_URL}/api/embed",
            json={"model": EMBEDDING_MODEL, "input": cleaned, "keep_alive": "30m"},
            timeout=120,
        )
        resp.raise_for_status()
        vec = resp.json()["embeddings"][0]
    if len(vec) != 1024:
        raise ValueError(f"Vector không đúng 1024 chiều: {len(vec)}")
    return vec


def create_embeddings_batch(texts: list[str]) -> list[list[float] | None]:
    if not texts:
        return []
    try:
        resp = requests.post(
            f"{OLLAMA_BASE_URL}/api/embed",
            json={"model": EMBEDDING_MODEL, "input": texts, "keep_alive": "30m"},
            timeout=120,
        )
        resp.raise_for_status()
        embeddings = resp.json().get("embeddings") or []
        return [
            embeddings[i] if i < len(embeddings) and isinstance(embeddings[i], list) and len(embeddings[i]) == 1024 else None
            for i in range(len(texts))
        ]
    except Exception:
        return [None for _ in texts]


def _cosine_similarity(vec_a: list[float], vec_b: list[float]) -> float:
    if not vec_a or not vec_b or len(vec_a) != len(vec_b):
        return 0.0
    dot = sum(a * b for a, b in zip(vec_a, vec_b))
    norm_a = sum(a * a for a in vec_a)
    norm_b = sum(b * b for b in vec_b)
    if norm_a == 0.0 or norm_b == 0.0:
        return 0.0
    return dot / (math.sqrt(norm_a) * math.sqrt(norm_b))


def retrieve_chunks(question: str, include_draft: bool = False) -> dict:
    """
    Gọi trực tiếp `rag.retriever.retrieve` gốc của nhóm khi dùng pgvector;
    tự động chuyển sang JSONB Cosine Similarity nếu chạy PostgreSQL cục bộ không có extension vector.
    """
    with get_connection() as conn:
        has_pgvector = detect_pgvector_column(conn)

    if has_pgvector and OLLAMA_BASE_URL in ("http://127.0.0.1:11434", "http://localhost:11434"):
        return _main_retrieve(question, include_draft=include_draft)

    if not question or not question.strip():
        raise ValueError("Câu hỏi không được để trống.")

    question_embedding = create_embedding(question)
    results = []

    with get_connection() as conn:
        if has_pgvector:
            from pgvector import Vector
            from pgvector.psycopg import register_vector

            register_vector(conn)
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
                    JOIN rag_documents rd ON rc.document_id = rd.document_id
                    WHERE (%s OR rd.status = 'approved')
                      AND rc.embedding IS NOT NULL
                    ORDER BY rc.embedding <=> %s::vector
                    LIMIT %s;
                    """,
                    (Vector(question_embedding), include_draft, Vector(question_embedding), TOP_K),
                )
                for row in cur.fetchall():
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
                    JOIN rag_documents rd ON rc.document_id = rd.document_id
                    WHERE (%s OR rd.status = 'approved')
                      AND rc.embedding_json IS NOT NULL;
                    """,
                    (include_draft,),
                )
                scored = []
                for row in cur.fetchall():
                    raw_emb = row[5]
                    emb = json.loads(raw_emb) if isinstance(raw_emb, str) else raw_emb
                    sim = _cosine_similarity(question_embedding, emb) if isinstance(emb, list) and len(emb) == 1024 else 0.0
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
                results = scored[:TOP_K]

    relevant = [item for item in results if item["similarity"] >= SIMILARITY_THRESHOLD]
    if not relevant:
        return {"status": "not_found", "answer": None, "sources": []}
    return {"status": "success", "answer": None, "sources": relevant}


def generate_rag_answer(
    question: str,
    retrieval_result: dict,
    history: list[dict] | None = None,
) -> dict:
    """Sinh câu trả lời sử dụng nguyên bản SYSTEM_PROMPT từ rag.generator của nhóm, bổ sung ngữ cảnh hội thoại."""
    if not question or not question.strip():
        raise ValueError("Câu hỏi không được để trống.")
    if not isinstance(retrieval_result, dict):
        raise ValueError("retrieval_result phải là dictionary.")
    if retrieval_result.get("status") != "success" or not retrieval_result.get("sources"):
        return {"status": "not_found", "answer": None, "sources": []}

    context_parts = []
    for index, source in enumerate(retrieval_result["sources"], start=1):
        context_parts.append(
            f"\nNguồn {index}:\nTài liệu: {source['file_name']}\nTrang: {source.get('source_page')}\n\nNội dung:\n{source['text']}\n"
        )
    context = "\n".join(context_parts)
    user_prompt = f"\nNGỮ CẢNH:\n{context}\n\nCÂU HỎI KHÁCH HÀNG:\n{question}\n\nHãy trả lời câu hỏi theo đúng các quy tắc đã đưa ra.\n"

    messages = [{"role": "system", "content": SYSTEM_PROMPT}]
    if history:
        for turn in history[-4:]:
            role = "assistant" if turn.get("role") == "assistant" else "user"
            content = str(turn.get("content") or "")[:500]
            if content:
                messages.append({"role": role, "content": content})
    messages.append({"role": "user", "content": user_prompt})

    resp = requests.post(
        f"{OLLAMA_BASE_URL}/api/chat",
        json={
            "model": GENERATION_MODEL,
            "messages": messages,
            "stream": False,
            "keep_alive": "30m",
            "options": {"temperature": 0, "num_ctx": 2048, "num_predict": 420},
        },
        timeout=180,
    )
    resp.raise_for_status()
    answer = (resp.json().get("message", {}).get("content") or "").strip()
    return {"status": "success", "answer": answer, "sources": retrieval_result["sources"]}


def run_rag_pipeline(
    question: str,
    include_draft: bool = False,
    history: list[dict] | None = None,
) -> dict:
    """
    Điều phối RAG: nếu không có history và đang dùng pgvector chuẩn, gọi trực tiếp `rag.pipeline.answer_question`
    của nhánh main; nếu có history hoặc dùng JSONB cục bộ thì điều phối qua retrieve_chunks -> generate_rag_answer.
    """
    with get_connection() as conn:
        has_pgvector = detect_pgvector_column(conn)

    if (
        not history
        and has_pgvector
        and OLLAMA_BASE_URL in ("http://127.0.0.1:11434", "http://localhost:11434")
        and GENERATION_MODEL == DEFAULT_GENERATION_MODEL
    ):
        return _main_answer_question(question, include_draft=include_draft)

    retrieval_result = retrieve_chunks(question, include_draft=include_draft)
    if retrieval_result.get("status") != "success" or not retrieval_result.get("sources"):
        return {"status": "not_found", "answer": None, "sources": []}
    return generate_rag_answer(question, retrieval_result, history=history)


def extract_uploaded_pages(filename: str, raw_bytes: bytes) -> list[dict]:
    """Trích xuất trang văn bản từ PDF, DOCX, TXT, MD phục vụ tải tài liệu trên trang /admin."""
    lower = (filename or "").lower()

    if lower.endswith(".pdf"):
        reader = PdfReader(io.BytesIO(raw_bytes))
        pages = []
        for idx, page in enumerate(reader.pages, start=1):
            text = (page.extract_text() or "").strip()
            if text:
                pages.append({"page": idx, "text": text})
        return pages

    if lower.endswith(".docx"):
        from docx import Document

        doc = Document(io.BytesIO(raw_bytes))
        paragraphs = [p.text.strip() for p in doc.paragraphs if p.text and p.text.strip()]
        full_text = "\n\n".join(paragraphs).strip()
        return [{"page": 1, "text": full_text}] if full_text else []

    if lower.endswith((".txt", ".md")):
        text = raw_bytes.decode("utf-8", errors="replace").strip()
        return [{"page": 1, "text": text}] if text else []

    raise ValueError("Định dạng tệp chưa hỗ trợ. Hãy chọn PDF, DOCX, TXT hoặc Markdown (.md).")


def split_pages_into_chunks(
    pages: list[dict],
    max_chars: int = 900,
    overlap_chars: int = 120,
) -> list[dict]:
    """Tách danh sách trang thành các đoạn chunk sạch khi nạp tài liệu trên trang /admin."""
    chunks: list[dict] = []
    for item in pages:
        page_num = item.get("page")
        raw_text = (item.get("text") or "").replace("\r\n", "\n").strip()
        if not raw_text:
            continue

        blocks = [b.strip() for b in re.split(r"\n\s*\n+", raw_text) if b.strip()]
        buffer = ""

        for block in blocks:
            candidate = f"{buffer}\n\n{block}".strip() if buffer else block
            if len(candidate) <= max_chars:
                buffer = candidate
            else:
                if buffer:
                    chunks.append({"page": page_num, "text": buffer})
                if len(block) <= max_chars:
                    buffer = block
                else:
                    step = max(200, max_chars - overlap_chars)
                    for idx in range(0, len(block), step):
                        sub = block[idx : idx + max_chars].strip()
                        if len(sub) >= 15:
                            chunks.append({"page": page_num, "text": sub})
                    buffer = ""

        if buffer and len(buffer) >= 15:
            chunks.append({"page": page_num, "text": buffer})

    return chunks


def sync_missing_embeddings() -> dict:
    """Tìm các dòng trong rag_chunks chưa có vector 1024 chiều và bổ sung bằng BGE-M3."""
    with get_connection() as conn:
        has_pgvector = detect_pgvector_column(conn)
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
            from pgvector.psycopg import register_vector

            register_vector(conn)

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

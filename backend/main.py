import base64
import csv
import hashlib
import hmac
import io
import json
import os
import re
import secrets
import time
from contextlib import asynccontextmanager
from datetime import datetime
from pathlib import Path
from urllib.parse import quote, unquote

import psutil
import anyio
import requests
from fastapi import Depends, FastAPI, HTTPException, Request, Response
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from psycopg.rows import dict_row
from pydantic import BaseModel
from starlette.concurrency import run_in_threadpool

from backend.core.datacenter_info import DATACENTER_NODES, sync_datacenter_rag_document
from backend.core.fast_cache import CHAT_RESPONSE_CACHE, invalidate_knowledge_caches
from backend.core.response_generator import (
    ModelUnavailableError,
    _get_env_model_config,
    _model_in_tags,
    get_effective_generation_model,
)
from backend.database.connection import (
    ensure_local_postgresql_started,
    get_connection,
    get_db_config,
)
from backend.database.migrations import ensure_schema_extensions
from backend.rag.embedding import MODEL_NAME as EMBEDDING_MODEL_NAME
from backend.rag.retriever import _detect_pgvector_column, retrieve
from backend.rag.vector_store import sync_missing_embeddings
from backend.services.ai_observability_service import (
    get_ai_metrics,
    record_evaluation,
    record_feedback,
)
from backend.services.chat_service import (
    check_ollama_status,
    dedupe_citations,
    get_chat_history,
    get_rag_engine_status,
    now_iso,
    process_chat_message,
    process_chat_message_stream,
    summarize_chat_session,
)
from backend.services.rag_admin_service import (
    ensure_rag_hnsw_index,
    ingest_rag_document,
    sync_raw_markdown_documents,
)
from backend.services.sql_service import get_all_service_plans, strip_vietnamese_tones, try_query_service_plans_sql
from backend.services.unmet_note_service import list_unmet_service_notes

PROJECT_ROOT = Path(__file__).resolve().parents[1]
PUBLIC_DIR = PROJECT_ROOT / "public"
MAX_DOCUMENT_FILE_BYTES = 10 * 1024 * 1024
CHAT_SESSION_COOKIE = "customer_chat_session"
CHAT_SESSION_AGE = 7 * 24 * 60 * 60

ADMIN_USER = os.getenv("ADMIN_USER", "admin")
ADMIN_PASS = os.getenv("ADMIN_PASS")
ADMIN_SECRET = os.getenv("ADMIN_SECRET") or secrets.token_urlsafe(48)
OLLAMA_BASE_URL = os.getenv("OLLAMA_URL", "http://127.0.0.1:11434").rstrip("/")


def _to_iso(val) -> str | None:
    if val is None:
        return None
    if isinstance(val, datetime):
        return val.isoformat()
    return str(val)


def _b64url_encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _b64url_decode(data: str) -> bytes:
    pad = "=" * (-len(data) % 4)
    return base64.urlsafe_b64decode(data + pad)


def create_admin_token(username: str) -> str:
    exp_ms = int(time.time() * 1000) + 7 * 24 * 60 * 60 * 1000
    payload = _b64url_encode(json.dumps({"u": username, "exp": exp_ms}).encode("utf-8"))
    sig = _b64url_encode(
        hmac.new(ADMIN_SECRET.encode("utf-8"), payload.encode("utf-8"), hashlib.sha256).digest()
    )
    return f"{payload}.{sig}"


def verify_admin_token(token: str | None) -> dict | None:
    if not token or "." not in token:
        return None
    try:
        raw_tok = unquote(token)
        payload, sig = raw_tok.split(".", 1)
        expected = _b64url_encode(
            hmac.new(ADMIN_SECRET.encode("utf-8"), payload.encode("utf-8"), hashlib.sha256).digest()
        )
        if not hmac.compare_digest(sig, expected):
            return None
        data = json.loads(_b64url_decode(payload).decode("utf-8"))
        if data.get("u") != ADMIN_USER or not data.get("exp") or int(time.time() * 1000) > int(data["exp"]):
            return None
        return data
    except Exception:
        return None


def require_admin(request: Request) -> str:
    cookie_tok = request.cookies.get("admin_session")
    auth_hdr = request.headers.get("authorization") or ""
    bearer_tok = auth_hdr[7:].strip() if auth_hdr.startswith("Bearer ") else None
    session = verify_admin_token(cookie_tok or bearer_tok)
    if not session:
        raise HTTPException(
            status_code=401,
            detail="Phiên đăng nhập quản trị không hợp lệ hoặc đã hết hạn.",
        )
    return str(session["u"])


def get_db_diagnostics() -> dict:
    cfg = get_db_config()
    checked_at = now_iso()
    try:
        with get_connection() as conn:
            has_pgvector = _detect_pgvector_column(conn)
            vec_col = "embedding" if has_pgvector else "embedding_json"
            with conn.cursor(row_factory=dict_row) as cur:
                cur.execute(
                    f"""
                    SELECT
                        (SELECT COUNT(*) FROM service_plans) AS service_plans,
                        (SELECT COUNT(*) FROM rag_documents) AS rag_documents,
                        (SELECT COUNT(*) FROM rag_documents WHERE status = 'approved') AS approved_documents,
                        (SELECT COUNT(*) FROM rag_chunks) AS rag_chunks,
                        (SELECT COUNT(*) FROM rag_chunks rc JOIN rag_documents rd ON rd.document_id = rc.document_id
                           WHERE rd.status = 'approved') AS approved_chunks,
                        (SELECT COUNT(*) FROM rag_chunks WHERE {vec_col} IS NOT NULL) AS vector_chunks,
                        (SELECT COUNT(*) FROM conversation_sessions) AS conversation_sessions,
                        (SELECT COUNT(*) FROM chat_messages) AS chat_messages,
                        (SELECT COUNT(*) FROM contact_leads) AS contact_leads,
                        (SELECT COUNT(*) FROM newsletter_subscribers) AS newsletter_subscribers;
                    """
                )
                counts = {k: int(v) for k, v in cur.fetchone().items()}
                counts.setdefault("customer_contracts", 0)
                counts.setdefault("expiring_contracts", 0)
                try:
                    cur.execute("SELECT to_regclass('public.customer_contracts') IS NOT NULL AS exists_flag;")
                    has_contracts_tbl = bool((cur.fetchone() or {}).get("exists_flag"))
                except Exception:
                    has_contracts_tbl = False
                if has_contracts_tbl:
                    try:
                        cur.execute(
                            """
                            SELECT
                                (SELECT COUNT(*) FROM customer_contracts) AS customer_contracts,
                                (SELECT COUNT(*) FROM customer_contracts
                                   WHERE status = 'active' AND end_date <= CURRENT_DATE + INTERVAL '15 days') AS expiring_contracts;
                            """
                        )
                        extra = cur.fetchone() or {}
                        counts["customer_contracts"] = int(extra.get("customer_contracts") or 0)
                        counts["expiring_contracts"] = int(extra.get("expiring_contracts") or 0)
                    except Exception:
                        pass

        return {
            "activeDriver": f"PostgreSQL ({cfg['dbname']}) · Python psycopg",
            "postgresBridge": {
                "available": True,
                "host": cfg["host"],
                "port": cfg["port"],
                "database": cfg["dbname"],
                "lastCheckedAt": checked_at,
                "error": None,
            },
            "tableCounts": counts,
        }
    except Exception as exc:
        return {
            "activeDriver": "PostgreSQL (Mất kết nối)",
            "postgresBridge": {
                "available": False,
                "host": cfg["host"],
                "port": cfg["port"],
                "database": cfg["dbname"],
                "lastCheckedAt": checked_at,
                "error": str(exc),
            },
            "tableCounts": {},
        }


@asynccontextmanager
async def lifespan(_app: FastAPI):
    try:
        anyio.to_thread.current_default_thread_limiter().total_tokens = 160
    except Exception:
        pass
    ensure_local_postgresql_started()
    try:
        ensure_schema_extensions()
    except Exception as exc:
        print("Schema migration warning:", exc)
    ol = check_ollama_status(force=True)
    if ol.get("available") and ol.get("hasBgeM3"):
        try:
            sync_missing_embeddings()
        except Exception as exc:
            print("Vector sync warning:", exc)
        try:
            sync_datacenter_rag_document()
        except Exception as exc:
            print("Datacenter RAG sync warning:", exc)
    yield


app = FastAPI(
    title="168winwin Python RAG & CSKH Backend",
    version="2.0.0",
    lifespan=lifespan,
)


@app.exception_handler(HTTPException)
async def custom_http_exception_handler(_request: Request, exc: HTTPException):
    return JSONResponse(status_code=exc.status_code, content={"ok": False, "message": exc.detail})


# ==========================================================================
# 1. Public & Customer Endpoints
# ==========================================================================
@app.get("/api/health")
def api_health():
    diagnostics = get_db_diagnostics()
    return {
        "ok": True,
        "brand": "168winwin",
        "runtime": "python-fastapi",
        "ragConnected": diagnostics.get("tableCounts", {}).get("approved_chunks", 0) > 0,
        "ragEngine": get_rag_engine_status(),
        "modelConfig": {
            "baseModel": get_effective_generation_model(),
            "finetunedModel": (os.getenv("FINETUNED_GENERATION_MODEL") or "").strip(),
            "activeMode": (os.getenv("ACTIVE_MODEL_MODE") or "base").strip().lower() or "base",
        },
        "diagnostics": diagnostics,
        "timestamp": now_iso(),
    }


@app.get("/api/datacenter-status")
def api_datacenter_status():
    return {
        "updatedAt": now_iso(),
        "overallUptime": "99.9%",
        "nodes": DATACENTER_NODES,
    }


@app.get("/api/service-plans")
def api_service_plans():
    plans = get_all_service_plans()
    return {"ok": True, "total": len(plans), "plans": plans}


@app.post("/api/consultations", status_code=201)
async def api_create_consultation(request: Request):
    body = await request.json()
    full_name = str(body.get("fullName") or "").strip()
    phone = str(body.get("phone") or "").strip()
    email = str(body.get("email") or "").strip()
    service = str(body.get("service") or "Cloud Server").strip()
    note = str(body.get("note") or "").strip()

    if len(full_name) < 2:
        return JSONResponse(
            status_code=400,
            content={"ok": False, "field": "fullName", "message": "Vui lòng nhập họ và tên từ 2 ký tự trở lên."},
        )

    normalized_phone = re.sub(r"[\s.\-()]", "", phone)
    if not re.match(r"^(0|\+84)\d{8,10}$", normalized_phone):
        return JSONResponse(
            status_code=400,
            content={
                "ok": False,
                "field": "phone",
                "message": "Số điện thoại chưa đúng định dạng tại Việt Nam (ví dụ: 0961689989).",
            },
        )

    if email and not re.match(r"^[^\s@]+@[^\s@]+\.[^\s@]+$", email):
        return JSONResponse(
            status_code=400,
            content={
                "ok": False,
                "field": "email",
                "message": "Địa chỉ email chưa hợp lệ. Hãy kiểm tra lại ký tự @ và tên miền.",
            },
        )

    ticket_code = f"168W-{secrets.token_hex(2).upper()}"
    with get_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO contact_leads (
                    ticket_code, full_name, phone, email, service_interest, note, admin_note, status, created_at
                ) VALUES (%s, %s, %s, %s, %s, %s, '', 'new', %s);
                """,
                (ticket_code, full_name, normalized_phone, email, service, note or None, now_iso()),
            )
        conn.commit()

    return {
        "ok": True,
        "ticketCode": ticket_code,
        "message": f"Đã ghi nhận yêu cầu tư vấn vào CSDL (Mã: {ticket_code}). Kỹ sư 168winwin sẽ liên hệ qua số {phone} trong vòng 15 phút.",
    }


@app.post("/api/newsletter")
async def api_newsletter(request: Request):
    body = await request.json()
    email = str(body.get("email") or "").strip().lower()
    if not email or not re.match(r"^[^\s@]+@[^\s@]+\.[^\s@]+$", email):
        return JSONResponse(
            status_code=400,
            content={"ok": False, "message": "Vui lòng nhập địa chỉ email hợp lệ để nhận bản tin hạ tầng."},
        )

    with get_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO newsletter_subscribers (email, subscribed_at)
                VALUES (%s, %s)
                ON CONFLICT (email) DO NOTHING;
                """,
                (email, now_iso()),
            )
            inserted = cur.rowcount
        conn.commit()

    already = inserted == 0
    return {
        "ok": True,
        "alreadySubscribed": already,
        "message": (
            "Email này đã có trong danh sách nhận thông báo ưu đãi và bảo trì của 168winwin."
            if already
            else "Đăng ký nhận bản tin thành công. Bạn sẽ nhận được thông báo ưu đãi mới nhất từ 168winwin."
        ),
    }


def customer_chat_token(request: Request) -> str | None:
    token = request.cookies.get(CHAT_SESSION_COOKIE, "")
    return token if re.fullmatch(r"web-[0-9a-f]{48}", token) else None


class ChatRequest(BaseModel):
    message: str | None = None
    model: str | None = None
    modelMode: str | None = None


@app.get("/api/chat/history")
def api_chat_history(request: Request, response: Response):
    response.headers["Cache-Control"] = "no-store"
    token = customer_chat_token(request)
    if not token:
        return {"ok": True, "messages": []}

    return {
        "ok": True,
        "messages": get_chat_history(token),
    }


@app.post("/api/chat/reset")
def api_chat_reset(request: Request, response: Response):
    new_token = f"web-{secrets.token_hex(24)}"
    response.headers["Cache-Control"] = "no-store"
    response.set_cookie(
        CHAT_SESSION_COOKIE,
        new_token,
        max_age=CHAT_SESSION_AGE,
        path="/api/chat",
        httponly=True,
        samesite="lax",
        secure=request.url.scheme == "https",
    )
    return {
        "ok": True,
        "message": "Đã tạo cuộc hội thoại mới.",
    }


@app.post("/api/chat")
def api_chat(body: ChatRequest, request: Request, response: Response):
    message = str(body.message or "").strip()
    if not message:
        return JSONResponse(status_code=400, content={"ok": False, "message": "Vui lòng nhập nội dung tin nhắn."})

    session_token = customer_chat_token(request) or f"web-{secrets.token_hex(24)}"
    try:
        rag_response = process_chat_message(
            session_token,
            message,
            model=body.model,
            model_mode=body.modelMode,
        )
    except ValueError as exc:
        return JSONResponse(status_code=400, content={"ok": False, "message": str(exc)})
    except ModelUnavailableError as exc:
        res = exc.resolution
        return JSONResponse(
            status_code=503,
            content={
                "ok": False,
                "message": str(exc),
                "modelInfo": {
                    "requestedModel": res.requested_model,
                    "usedModel": res.used_model,
                    "modelMode": res.model_mode,
                    "fallbackUsed": res.fallback_used,
                    "warning": res.warning,
                    "errorCode": res.error_code,
                },
            },
        )

    response.headers["Cache-Control"] = "no-store"
    response.set_cookie(
        CHAT_SESSION_COOKIE,
        session_token,
        max_age=CHAT_SESSION_AGE,
        path="/api/chat",
        httponly=True,
        samesite="lax",
        secure=request.url.scheme == "https",
    )
    return {
        "ok": True,
        "reply": rag_response.get("reply") or rag_response.get("answer") or "",
        "intentType": rag_response.get("intentType"),
        "retrievalMode": rag_response.get("retrievalMode"),
        "sources": rag_response.get("sources") or [],
        "latencyMs": rag_response.get("latencyMs"),
        "timestamp": rag_response.get("timestamp") or now_iso(),
        "action": rag_response.get("action"),
        "actionStatus": rag_response.get("actionStatus"),
        "modelInfo": rag_response.get("modelInfo"),
        "validation": rag_response.get("validation"),
        "contextSummary": rag_response.get("contextSummary"),
    }


@app.post("/api/chat/stream")
def api_chat_stream(body: ChatRequest, request: Request):
    message = str(body.message or "").strip()
    if not message:
        return JSONResponse(status_code=400, content={"ok": False, "message": "Vui lòng nhập nội dung tin nhắn."})

    session_token = customer_chat_token(request) or f"web-{secrets.token_hex(24)}"

    def _sse_generator():
        for ev in process_chat_message_stream(
            session_token,
            message,
            model=body.model,
            model_mode=body.modelMode,
        ):
            ev_name = ev.get("event", "message")
            ev_data = json.dumps(ev.get("data") or {}, ensure_ascii=False)
            yield f"event: {ev_name}\ndata: {ev_data}\n\n"

    stream_resp = StreamingResponse(
        _sse_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-store",
            "X-Accel-Buffering": "no",
        },
    )
    stream_resp.set_cookie(
        CHAT_SESSION_COOKIE,
        session_token,
        max_age=CHAT_SESSION_AGE,
        path="/api/chat",
        httponly=True,
        samesite="lax",
        secure=request.url.scheme == "https",
    )
    return stream_resp


# ==========================================================================
# 2. Admin Auth & Dashboard Endpoints
# ==========================================================================
@app.get("/admin")
def serve_admin_page():
    return FileResponse(PUBLIC_DIR / "admin.html")


@app.get("/api/admin/session")
def api_admin_session(request: Request):
    session = verify_admin_token(request.cookies.get("admin_session"))
    if not session:
        return {"authenticated": False}
    return {"authenticated": True, "username": session["u"]}


@app.post("/api/admin/login")
async def api_admin_login(request: Request, response: Response):
    body = await request.json()
    username = str(body.get("username") or "").strip()
    password = str(body.get("password") or "")

    if not ADMIN_PASS:
        raise HTTPException(status_code=503, detail="Mật khẩu quản trị chưa được cấu hình.")
    if username != ADMIN_USER or not secrets.compare_digest(password.encode("utf-8"), ADMIN_PASS.encode("utf-8")):
        return JSONResponse(
            status_code=401,
            content={"ok": False, "message": "Tên đăng nhập hoặc mật khẩu chưa chính xác."},
        )

    token = create_admin_token(username)
    response.set_cookie(
        key="admin_session",
        value=quote(token),
        httponly=True,
        path="/",
        max_age=604800,
        samesite="lax",
        secure=request.url.scheme == "https",
    )
    return {"ok": True, "username": username}


@app.post("/api/admin/logout")
def api_admin_logout(response: Response):
    response.delete_cookie(key="admin_session", path="/")
    return {"ok": True}


@app.get("/api/admin/runtime")
def api_admin_runtime(response: Response, _admin: str = Depends(require_admin)):
    response.headers["Cache-Control"] = "no-store"
    memory = psutil.virtual_memory()
    cpu_percent = psutil.cpu_percent(interval=0.15)
    models = None
    try:
        ollama = requests.get(f"{OLLAMA_BASE_URL}/api/ps", timeout=2)
        ollama.raise_for_status()
        models = [
            {"name": model["name"], "vramBytes": model.get("size_vram", 0)}
            for model in ollama.json().get("models", [])
        ]
    except (requests.RequestException, ValueError, KeyError, TypeError):
        pass

    return {
        "cpuPercent": cpu_percent,
        "memoryUsedBytes": memory.total - memory.available,
        "memoryTotalBytes": memory.total,
        "loadedModels": models,
    }


@app.get("/api/admin/overview")
def api_admin_overview(_admin: str = Depends(require_admin)):
    check_ollama_status()
    diagnostics = get_db_diagnostics()

    with get_connection() as conn:
        has_pgvector = _detect_pgvector_column(conn)
        vec_col = "embedding" if has_pgvector else "embedding_json"

        with conn.cursor(row_factory=dict_row) as cur:
            cur.execute("SELECT * FROM contact_leads ORDER BY created_at DESC, lead_id DESC;")
            leads_rows = cur.fetchall()

            consultations = [
                {
                    "ticketCode": r["ticket_code"],
                    "fullName": r["full_name"],
                    "phone": r["phone"],
                    "email": r.get("email") or "",
                    "service": r.get("service_interest") or "Cloud Server",
                    "note": r.get("note") or "",
                    "adminNote": r.get("admin_note") or "",
                    "status": r.get("status") or "new",
                    "createdAt": _to_iso(r.get("created_at")),
                }
                for r in leads_rows
            ]

            cur.execute(
                """
                SELECT
                    cm.message_id,
                    cs.session_token AS session_id,
                    cm.content AS agent_reply,
                    cm.intent_type,
                    cm.cited_sources,
                    cm.latency_ms,
                    cm.created_at,
                    (
                        SELECT u.content
                        FROM chat_messages u
                        WHERE u.session_id = cm.session_id
                          AND u.role = 'user'
                          AND u.message_id < cm.message_id
                        ORDER BY u.message_id DESC
                        LIMIT 1
                    ) AS user_message
                FROM chat_messages cm
                JOIN conversation_sessions cs ON cs.session_id = cm.session_id
                WHERE cm.role = 'assistant'
                ORDER BY cm.message_id DESC
                LIMIT 200;
                """
            )
            assistant_msgs = cur.fetchall()
            chats = [
                {
                    "id": f"MSG-{m['message_id']}",
                    "sessionId": m["session_id"],
                    "userMessage": m.get("user_message") or "",
                    "agentReply": m["agent_reply"],
                    "intentType": m.get("intent_type") or "RAG",
                    "citedSources": dedupe_citations(
                        json.loads(m["cited_sources"])
                        if isinstance(m.get("cited_sources"), str)
                        else (m.get("cited_sources") or [])
                    ),
                    "latencyMs": m.get("latency_ms"),
                    "createdAt": _to_iso(m.get("created_at")),
                }
                for m in assistant_msgs
            ]

            cur.execute(
                """
                SELECT
                    cs.session_id AS internal_session_id,
                    cs.session_token,
                    cs.created_at AS session_created_at,
                    cs.last_activity,
                    cm.message_id,
                    cm.role,
                    cm.content,
                    cm.intent_type,
                    cm.cited_sources,
                    cm.latency_ms,
                    cm.created_at
                FROM conversation_sessions cs
                JOIN chat_messages cm ON cm.session_id = cs.session_id
                ORDER BY cs.last_activity DESC, cm.message_id ASC
                LIMIT 2000;
                """
            )
            raw_session_msgs = cur.fetchall()

            lead_by_session = {}
            for l_row in leads_rows:
                sid = l_row.get("session_id")
                if sid and str(sid) not in lead_by_session:
                    lead_by_session[str(sid)] = {
                        "ticketCode": l_row["ticket_code"],
                        "fullName": l_row["full_name"],
                        "phone": l_row["phone"],
                        "email": l_row.get("email") or "",
                        "status": l_row.get("status") or "new",
                    }

            sessions_map: dict[str, dict] = {}
            for row in raw_session_msgs:
                tok = row["session_token"]
                if tok not in sessions_map:
                    sessions_map[tok] = {
                        "sessionId": tok,
                        "createdAt": _to_iso(row.get("session_created_at")),
                        "lastActivity": _to_iso(row.get("last_activity")),
                        "lead": lead_by_session.get(str(row["internal_session_id"])),
                        "messages": [],
                    }
                cs_raw = row.get("cited_sources")
                sessions_map[tok]["messages"].append(
                    {
                        "id": row["message_id"],
                        "role": row["role"],
                        "content": row["content"],
                        "intentType": row.get("intent_type"),
                        "citedSources": dedupe_citations(
                            json.loads(cs_raw) if isinstance(cs_raw, str) else (cs_raw or [])
                        ),
                        "latencyMs": row.get("latency_ms"),
                        "createdAt": _to_iso(row.get("created_at")),
                    }
                )

            chat_sessions = list(sessions_map.values())[:50]
            for cs_item in chat_sessions:
                if len(cs_item["messages"]) > 40:
                    cs_item["messages"] = cs_item["messages"][-40:]

            cur.execute("SELECT email, subscribed_at FROM newsletter_subscribers ORDER BY subscriber_id DESC;")
            subscribers = [
                {"email": s["email"], "subscribedAt": _to_iso(s.get("subscribed_at"))}
                for s in cur.fetchall()
            ]

            cur.execute("SELECT * FROM service_plans ORDER BY service_category, price_vnd ASC;")
            service_plans = []
            for p in cur.fetchall():
                p["price_vnd"] = int(p["price_vnd"]) if p.get("price_vnd") is not None else None
                service_plans.append(p)

            cur.execute(
                f"""
                SELECT
                    rd.document_id,
                    rd.file_name,
                    rd.file_path,
                    rd.status,
                    rd.uploaded_at,
                    COUNT(rc.chunk_id) AS chunk_count,
                    COALESCE(SUM(CASE WHEN rc.{vec_col} IS NOT NULL THEN 1 ELSE 0 END), 0) AS vector_count
                FROM rag_documents rd
                LEFT JOIN rag_chunks rc ON rc.document_id = rd.document_id
                GROUP BY rd.document_id
                ORDER BY rd.document_id DESC;
                """
            )
            rag_documents = [
                {
                    "document_id": int(d["document_id"]),
                    "file_name": d["file_name"],
                    "file_path": d.get("file_path") or "",
                    "status": d["status"],
                    "uploaded_at": _to_iso(d.get("uploaded_at")),
                    "chunk_count": int(d["chunk_count"]),
                    "vector_count": int(d["vector_count"]),
                }
                for d in cur.fetchall()
            ]

            cur.execute(
                f"""
                SELECT
                    rc.chunk_id,
                    rc.document_id,
                    rd.file_name,
                    rd.status AS doc_status,
                    rc.chunk_index,
                    rc.source_page,
                    rc.chunk_content,
                    CASE WHEN rc.{vec_col} IS NOT NULL THEN 1024 ELSE 0 END AS vector_dim
                FROM rag_chunks rc
                JOIN rag_documents rd ON rd.document_id = rc.document_id
                ORDER BY rc.document_id DESC, rc.chunk_index ASC;
                """
            )
            rag_chunks = cur.fetchall()

    stats = {
        "totalConsultations": len(consultations),
        "newConsultations": sum(1 for c in consultations if c["status"] == "new"),
        "inProgressConsultations": sum(1 for c in consultations if c["status"] == "contacted"),
        "closedConsultations": sum(1 for c in consultations if c["status"] == "closed"),
        "totalChats": len(chats),
        "totalChatSessions": len(chat_sessions),
        "totalSubscribers": len(subscribers),
        "totalPlans": len(service_plans),
        "totalRagChunks": len(rag_chunks),
    }

    return {
        "ok": True,
        "stats": stats,
        "diagnostics": diagnostics,
        "ragEngine": get_rag_engine_status(),
        "consultations": consultations,
        "chats": chats,
        "chatSessions": chat_sessions,
        "subscribers": subscribers,
        "servicePlans": service_plans,
        "ragDocuments": rag_documents,
        "ragChunks": rag_chunks,
    }


@app.get("/api/admin/unmet-notes")
def api_admin_unmet_notes(limit: int = 100, _admin: str = Depends(require_admin)):
    notes = list_unmet_service_notes(limit=limit)
    return {"ok": True, "count": len(notes), "notes": notes}


@app.post("/api/admin/chats/{session_token}/summarize")
def api_summarize_chat(session_token: str, force: bool = False, _admin: str = Depends(require_admin)):
    summary = summarize_chat_session(session_token, force=force)
    if not summary:
        raise HTTPException(status_code=404, detail="Không tìm thấy dữ liệu tin nhắn của phiên này.")
    return {"ok": True, **summary}


@app.patch("/api/admin/consultations/{ticket_code}")
async def api_update_consultation(
    ticket_code: str,
    request: Request,
    _admin: str = Depends(require_admin),
):
    body = await request.json()
    next_status = body.get("status") if body.get("status") in ("new", "contacted", "closed") else None
    next_note = str(body["adminNote"]).strip()[:500] if isinstance(body.get("adminNote"), str) else None

    with get_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                UPDATE contact_leads
                SET status = COALESCE(%s, status),
                    admin_note = COALESCE(%s, admin_note),
                    updated_at = %s
                WHERE ticket_code = %s;
                """,
                (next_status, next_note, now_iso(), ticket_code.strip()),
            )
            changed = cur.rowcount
        conn.commit()

    if changed == 0:
        raise HTTPException(status_code=404, detail="Không tìm thấy phiếu yêu cầu tư vấn này.")
    return {"ok": True}


@app.delete("/api/admin/consultations/{ticket_code}")
def api_delete_consultation(ticket_code: str, _admin: str = Depends(require_admin)):
    with get_connection() as conn:
        with conn.cursor() as cur:
            cur.execute("DELETE FROM contact_leads WHERE ticket_code = %s;", (ticket_code.strip(),))
            changed = cur.rowcount
        conn.commit()

    if changed == 0:
        raise HTTPException(status_code=404, detail="Không tìm thấy phiếu tư vấn cần xóa.")
    return {"ok": True}


@app.get("/api/admin/export/consultations.csv")
def api_export_consultations_csv(_admin: str = Depends(require_admin)):
    with get_connection() as conn:
        with conn.cursor(row_factory=dict_row) as cur:
            cur.execute("SELECT * FROM contact_leads ORDER BY created_at DESC;")
            leads = cur.fetchall()

    status_map = {"new": "Mới tiếp nhận", "contacted": "Đang tư vấn", "closed": "Đã hoàn tất"}
    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerow(
        [
            "Mã phiếu",
            "Họ và tên",
            "Số điện thoại",
            "Email",
            "Gói dịch vụ",
            "Nhu cầu khách hàng",
            "Trạng thái",
            "Ghi chú nội bộ",
            "Thời gian gửi",
        ]
    )
    for row in leads:
        writer.writerow(
            [
                row.get("ticket_code") or "",
                row.get("full_name") or "",
                row.get("phone") or "",
                row.get("email") or "",
                row.get("service_interest") or "",
                row.get("note") or "",
                status_map.get(row.get("status") or "new", "Mới tiếp nhận"),
                row.get("admin_note") or "",
                _to_iso(row.get("created_at")) or "",
            ]
        )

    csv_bytes = ("\ufeff" + output.getvalue()).encode("utf-8")
    return Response(
        content=csv_bytes,
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": 'attachment; filename="168winwin-khach-hang.csv"'},
    )


@app.patch("/api/admin/rag-documents/{doc_id}")
async def api_update_rag_doc_status(
    doc_id: int,
    request: Request,
    _admin: str = Depends(require_admin),
):
    body = await request.json()
    status = str(body.get("status") or "").strip()
    if status not in ("draft", "approved", "archived"):
        raise HTTPException(status_code=400, detail="Trạng thái tài liệu không hợp lệ.")

    with get_connection() as conn:
        with conn.cursor() as cur:
            cur.execute("UPDATE rag_documents SET status = %s WHERE document_id = %s;", (status, doc_id))
            changed = cur.rowcount
        conn.commit()

    if changed == 0:
        raise HTTPException(status_code=404, detail="Không tìm thấy tài liệu RAG.")
    invalidate_knowledge_caches()
    return {"ok": True}


async def save_rag_document(request: Request, admin_user: str, document_id: int | None = None):
    try:
        if "multipart/form-data" in request.headers.get("content-type", "").lower():
            async with request.form(max_files=1, max_fields=2) as form:
                upload = form.get("file")
                if upload is None or not hasattr(upload, "read"):
                    raise HTTPException(status_code=400, detail="Hãy chọn tệp tài liệu từ máy.")
                raw_bytes = await upload.read(MAX_DOCUMENT_FILE_BYTES + 1)
                if len(raw_bytes) > MAX_DOCUMENT_FILE_BYTES:
                    raise HTTPException(status_code=413, detail="Tệp vượt quá dung lượng tối đa 10 MB.")
                data = {
                    "file_name": upload.filename or "",
                    "status": str(form.get("status") or "approved").strip(),
                    "raw_bytes": raw_bytes,
                }
        else:
            body = await request.json()
            if not isinstance(body, dict):
                raise HTTPException(status_code=400, detail="Nội dung yêu cầu không hợp lệ.")
            data = {
                "file_name": str(body.get("fileName") or ""),
                "status": str(body.get("status") or "approved"),
                "raw_text": str(body.get("content") or ""),
            }

        result = await run_in_threadpool(
            ingest_rag_document, admin_username=admin_user, document_id=document_id, **data
        )
        return {"ok": True, **result}
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


@app.post("/api/admin/rag-documents", status_code=201)
async def api_upload_rag_document(request: Request, admin_user: str = Depends(require_admin)):
    return await save_rag_document(request, admin_user)


@app.put("/api/admin/rag-documents/{doc_id}")
async def api_replace_rag_document(doc_id: int, request: Request, admin_user: str = Depends(require_admin)):
    return await save_rag_document(request, admin_user, document_id=doc_id)


@app.delete("/api/admin/rag-documents/{doc_id}")
def api_delete_rag_document(doc_id: int, _admin: str = Depends(require_admin)):
    with get_connection() as conn:
        with conn.cursor() as cur:
            cur.execute("DELETE FROM rag_documents WHERE document_id = %s;", (doc_id,))
            changed = cur.rowcount
        conn.commit()

    if changed == 0:
        raise HTTPException(status_code=404, detail="Không tìm thấy tài liệu cần xóa.")
    invalidate_knowledge_caches()
    return {"ok": True}


@app.post("/api/admin/rag-sync-vectors")
def api_sync_vectors(_admin: str = Depends(require_admin)):
    result = sync_missing_embeddings()
    invalidate_knowledge_caches()
    return {"ok": True, **result}


@app.get("/api/admin/contracts")
def api_list_contracts(
    status: str | None = None,
    expiring_days: int | None = None,
    search: str | None = None,
    _admin: str = Depends(require_admin),
):
    conditions = []
    params = []

    if status and status in ("active", "expiring_soon", "expired", "cancelled"):
        conditions.append("c.status = %s")
        params.append(status)

    if expiring_days is not None and expiring_days > 0:
        conditions.append("c.status = 'active' AND c.end_date <= CURRENT_DATE + (%s * INTERVAL '1 day')")
        params.append(expiring_days)

    if search and search.strip():
        kw = f"%{search.strip()}%"
        conditions.append("(c.contract_code ILIKE %s OR c.customer_name ILIKE %s OR c.customer_phone ILIKE %s)")
        params.extend([kw, kw, kw])

    where_clause = f"WHERE {' AND '.join(conditions)}" if conditions else ""

    with get_connection() as conn:
        with conn.cursor(row_factory=dict_row) as cur:
            cur.execute(
                f"""
                SELECT
                    c.*,
                    sp.plan_name,
                    (c.end_date - CURRENT_DATE) AS days_remaining
                FROM customer_contracts c
                LEFT JOIN service_plans sp ON sp.plan_code = c.plan_code
                {where_clause}
                ORDER BY c.end_date ASC, c.contract_id DESC;
                """,
                params,
            )
            rows = cur.fetchall()

    contracts = []
    for r in rows:
        r["total_amount"] = round(float(r["total_amount"]), 2)
        r["days_remaining"] = int(r["days_remaining"])
        r["start_date"] = _to_iso(r["start_date"])
        r["end_date"] = _to_iso(r["end_date"])
        r["created_at"] = _to_iso(r["created_at"])
        r["updated_at"] = _to_iso(r.get("updated_at"))
        contracts.append(r)

    return {"ok": True, "total": len(contracts), "contracts": contracts}


@app.post("/api/admin/contracts", status_code=201)
async def api_create_contract(request: Request, _admin: str = Depends(require_admin)):
    body = await request.json()
    contract_code = str(body.get("contract_code") or "").strip().upper()
    customer_name = str(body.get("customer_name") or "").strip()
    customer_phone = re.sub(r"[\s.\-()]", "", str(body.get("customer_phone") or "").strip())
    customer_email = str(body.get("customer_email") or "").strip() or None
    plan_code = str(body.get("plan_code") or "").strip() or None
    service_summary = str(body.get("service_summary") or "").strip() or None
    start_date = str(body.get("start_date") or "").strip()
    end_date = str(body.get("end_date") or "").strip()
    billing_cycle = str(body.get("billing_cycle") or "monthly").strip()
    total_amount = round(float(body.get("total_amount") or 0), 2)
    status = str(body.get("status") or "active").strip()
    notes = str(body.get("notes") or "").strip() or None

    if len(contract_code) < 2 or len(customer_name) < 2 or not customer_phone or not start_date or not end_date:
        raise HTTPException(status_code=400, detail="Vui lòng nhập đầy đủ mã HĐ, tên khách, SĐT, ngày bắt đầu và ngày kết thúc.")
    if end_date < start_date:
        raise HTTPException(status_code=400, detail="Ngày kết thúc không được nhỏ hơn ngày bắt đầu.")

    try:
        with get_connection() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    INSERT INTO customer_contracts (
                        contract_code, customer_name, customer_phone, customer_email,
                        plan_code, service_summary, start_date, end_date,
                        billing_cycle, total_amount, status, notes, created_at
                    ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                    RETURNING contract_id, contract_code;
                    """,
                    (
                        contract_code, customer_name, customer_phone, customer_email,
                        plan_code, service_summary, start_date, end_date,
                        billing_cycle, total_amount, status, notes, now_iso(),
                    ),
                )
                created = cur.fetchone()
            conn.commit()
    except Exception as exc:
        err_msg = str(exc)
        if "unique" in err_msg.lower():
            raise HTTPException(status_code=409, detail=f"Mã hợp đồng '{contract_code}' đã tồn tại.") from exc
        if "foreign key" in err_msg.lower():
            raise HTTPException(status_code=400, detail=f"Mã gói '{plan_code}' không tồn tại trong service_plans.") from exc
        raise HTTPException(status_code=400, detail=f"Lỗi lưu hợp đồng: {err_msg}") from exc

    return {"ok": True, "contractId": created[0], "contractCode": created[1]}


@app.patch("/api/admin/contracts/{contract_id}")
async def api_update_contract(contract_id: int, request: Request, _admin: str = Depends(require_admin)):
    body = await request.json()
    allowed = {
        "customer_name", "customer_phone", "customer_email", "plan_code",
        "service_summary", "start_date", "end_date", "billing_cycle",
        "total_amount", "status", "notes",
    }
    updates = {k: v for k, v in body.items() if k in allowed}
    if not updates:
        raise HTTPException(status_code=400, detail="Không có trường dữ liệu hợp lệ để cập nhật.")

    updates["updated_at"] = now_iso()
    set_clauses = [f"{col} = %s" for col in updates.keys()]
    params = list(updates.values()) + [contract_id]

    with get_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                f"UPDATE customer_contracts SET {', '.join(set_clauses)} WHERE contract_id = %s;",
                params,
            )
            changed = cur.rowcount
        conn.commit()

    if changed == 0:
        raise HTTPException(status_code=404, detail="Không tìm thấy hợp đồng cần cập nhật.")
    return {"ok": True}


@app.delete("/api/admin/contracts/{contract_id}")
def api_delete_contract(contract_id: int, _admin: str = Depends(require_admin)):
    with get_connection() as conn:
        with conn.cursor() as cur:
            cur.execute("DELETE FROM customer_contracts WHERE contract_id = %s;", (contract_id,))
            changed = cur.rowcount
        conn.commit()

    if changed == 0:
        raise HTTPException(status_code=404, detail="Không tìm thấy hợp đồng cần xóa.")
    return {"ok": True}


# ==========================================================================
# 2b. Standardized 10 Backend APIs (Mục 12 Checklist)
# ==========================================================================
_MODEL_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:/-]{0,127}$")


class KnowledgeSearchRequest(BaseModel):
    q: str | None = None
    query: str | None = None
    top_k: int = 5
    include_draft: bool = False


class FeedbackRequest(BaseModel):
    rating: int
    isHelpful: bool | None = None
    comment: str | None = None
    messageId: int | None = None
    sessionId: str | None = None
    modelName: str | None = None


class SupportTicketRequest(BaseModel):
    customerName: str | None = None
    phone: str | None = None
    email: str | None = None
    serviceInterest: str | None = None
    issueSummary: str | None = None
    priority: str = "normal"


class EvaluateRequest(BaseModel):
    tag: str = "api_eval"
    cases: list[dict] | None = None
    limit: int = 5
    mode: str = "chat"


class ModelSwitchRequest(BaseModel):
    model: str | None = None
    mode: str | None = None


def _run_knowledge_search(query: str, top_k: int = 5, include_draft: bool = False) -> dict:
    clean_q = (query or "").strip()
    if not clean_q:
        raise HTTPException(status_code=400, detail="Tham số tìm kiếm 'q' không được để trống.")
    k = max(1, min(int(top_k or 5), 20))
    try:
        res = retrieve(clean_q, include_draft=bool(include_draft), top_k=k)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=503, detail=f"Lỗi truy xuất tri thức RAG: {exc}") from exc
    sources = res.get("sources") or []
    return {
        "ok": True,
        "query": clean_q,
        "status": res.get("status", "not_found"),
        "total": len(sources),
        "results": sources,
    }


@app.get("/api/services")
def api_services_list(
    category: str | None = None,
    max_price: int | None = None,
    search: str | None = None,
):
    plans = get_all_service_plans()
    filtered = plans
    if category and category.strip():
        cat_upper = category.strip().upper()
        filtered = [p for p in filtered if str(p.get("service_category") or "").upper() == cat_upper]
    if max_price is not None and max_price > 0:
        filtered = [
            p for p in filtered if p.get("price_vnd") is not None and int(p["price_vnd"]) <= int(max_price)
        ]
    if search and search.strip():
        kw = strip_vietnamese_tones(search.strip())
        filtered = [
            p
            for p in filtered
            if kw
            in strip_vietnamese_tones(
                " ".join(
                    str(p.get(f) or "")
                    for f in ("plan_code", "plan_name", "service_category", "cpu_model", "service_details", "promotion")
                )
            )
        ]
    return {"ok": True, "total": len(filtered), "services": filtered}


@app.get("/api/services/{service_id}")
def api_service_detail(service_id: str):
    key = (service_id or "").strip()
    plans = get_all_service_plans()
    for p in plans:
        if key.isdigit() and p.get("plan_id") is not None and str(p["plan_id"]) == key:
            return {"ok": True, "service": p}
        if str(p.get("plan_code") or "").strip().lower() == key.lower():
            return {"ok": True, "service": p}
    raise HTTPException(status_code=404, detail=f"Không tìm thấy dịch vụ '{key}'.")


@app.get("/api/knowledge/search")
def api_knowledge_search_get(q: str = "", top_k: int = 5, include_draft: bool = False):
    return _run_knowledge_search(q, top_k=top_k, include_draft=include_draft)


@app.post("/api/knowledge/search")
def api_knowledge_search_post(body: KnowledgeSearchRequest):
    return _run_knowledge_search(
        body.q or body.query or "",
        top_k=body.top_k,
        include_draft=body.include_draft,
    )


@app.post("/api/feedback", status_code=201)
def api_submit_feedback(body: FeedbackRequest, request: Request):
    resolved_session_id: str | None = None
    candidate = (body.sessionId or "").strip() or (customer_chat_token(request) or "")
    if candidate:
        try:
            with get_connection() as conn:
                with conn.cursor() as cur:
                    cur.execute(
                        "SELECT session_id FROM conversation_sessions WHERE session_id = %s OR session_token = %s LIMIT 1;",
                        (candidate, candidate),
                    )
                    row = cur.fetchone()
                    if row:
                        resolved_session_id = str(row[0])
        except Exception:
            resolved_session_id = None

    try:
        res = record_feedback(
            rating=body.rating,
            session_id=resolved_session_id,
            message_id=body.messageId,
            is_helpful=body.isHelpful,
            comment=body.comment,
            model_name=body.modelName,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"ok": True, **res}


@app.post("/api/support/ticket", status_code=201)
def api_create_support_ticket(body: SupportTicketRequest, request: Request):
    issue_summary = str(body.issueSummary or "").strip()
    if len(issue_summary) < 5:
        raise HTTPException(status_code=400, detail="Vui lòng mô tả vấn đề hỗ trợ từ 5 ký tự trở lên.")

    priority = str(body.priority or "normal").strip().lower()
    if priority not in ("low", "normal", "high", "urgent"):
        raise HTTPException(status_code=400, detail="Mức ưu tiên không hợp lệ (chọn: low, normal, high, urgent).")

    phone = re.sub(r"[\s.\-()]", "", str(body.phone or "").strip()) or None
    if phone and not re.match(r"^(0|\+84)\d{8,10}$", phone):
        raise HTTPException(status_code=400, detail="Số điện thoại chưa đúng định dạng tại Việt Nam.")

    email = str(body.email or "").strip() or None
    if email and not re.match(r"^[^\s@]+@[^\s@]+\.[^\s@]+$", email):
        raise HTTPException(status_code=400, detail="Địa chỉ email chưa hợp lệ.")

    customer_name = str(body.customerName or "").strip() or "Khách hàng từ API"
    service_interest = str(body.serviceInterest or "").strip() or None
    session_token = customer_chat_token(request)
    session_id = None
    if session_token:
        try:
            with get_connection() as conn:
                with conn.cursor() as cur:
                    cur.execute(
                        "SELECT session_id FROM conversation_sessions WHERE session_token = %s LIMIT 1;",
                        (session_token,),
                    )
                    s_row = cur.fetchone()
                    if s_row:
                        session_id = str(s_row[0])
        except Exception:
            session_id = None

    ticket_code = f"TKT-{secrets.token_hex(3).upper()}"
    ts = now_iso()
    with get_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO support_tickets (
                    ticket_code, session_id, profile_id, ticket_type, dialogue_action,
                    priority, status, customer_name, phone, email, service_interest,
                    issue_summary, context_snapshot, assigned_team, created_at, updated_at
                )
                VALUES (%s, %s, %s, 'support_ticket', 'create_support_ticket', %s, 'open', %s, %s, %s, %s, %s, '{}'::jsonb, 'CSKH', %s, %s)
                RETURNING ticket_id, ticket_code;
                """,
                (
                    ticket_code,
                    session_id,
                    None,
                    priority,
                    customer_name,
                    phone,
                    email,
                    service_interest,
                    issue_summary[:1000],
                    ts,
                    ts,
                ),
            )
            created = cur.fetchone()
        conn.commit()

    return {
        "ok": True,
        "ticketId": int(created[0]) if created else None,
        "ticketCode": str(created[1]) if created else ticket_code,
        "status": "open",
        "priority": priority,
        "createdAt": ts,
    }


@app.post("/api/ai/evaluate")
def api_ai_evaluate(body: EvaluateRequest, _admin: str = Depends(require_admin)):
    eval_cases = body.cases
    if not eval_cases:
        eval_file = PROJECT_ROOT / "backend" / "eval_set.json"
        if not eval_file.exists():
            raise HTTPException(status_code=404, detail="Không tìm thấy file eval_set.json mặc định.")
        eval_cases = json.loads(eval_file.read_text(encoding="utf-8"))

    max_cases = max(1, min(int(body.limit or 5), 25))
    selected = list(eval_cases)[:max_cases]
    mode = (body.mode or "chat").strip().lower()
    base_model, ft_model, active_mode, _ = _get_env_model_config()
    active_model = ft_model if (active_mode == "finetuned" and ft_model) else base_model

    results: list[dict] = []
    passed = 0
    latencies: list[int] = []
    for idx, case in enumerate(selected, start=1):
        q = str(case.get("question") or "").strip()
        if not q:
            continue
        t0 = time.perf_counter()
        if mode == "offline":
            sql_res = try_query_service_plans_sql(q)
            ans = str(sql_res.get("answer") or "")
            route = "sql" if sql_res.get("matched") else "offline_no_match"
            lat_ms = int(round((time.perf_counter() - t0) * 1000))
        else:
            chat_res = process_chat_message(f"eval-{secrets.token_hex(12)}", q)
            ans = str(chat_res.get("reply") or chat_res.get("answer") or "")
            route = str(chat_res.get("retrievalMode") or chat_res.get("intentType") or "unknown")
            lat_ms = int(chat_res.get("latencyMs") or round((time.perf_counter() - t0) * 1000))

        expected_kws = [str(k).lower() for k in (case.get("expected_keywords") or [])]
        forbidden_kws = [str(k).lower() for k in (case.get("forbidden_keywords") or [])]
        low_ans = ans.lower()
        kw_ok = True if not expected_kws else any(k in low_ans for k in expected_kws)
        no_bleed = True if not forbidden_kws else all(k not in low_ans for k in forbidden_kws)
        case_pass = bool(ans) and kw_ok and no_bleed
        if case_pass:
            passed += 1
        latencies.append(lat_ms)
        results.append(
            {
                "id": case.get("id") or f"case_{idx}",
                "route": route,
                "kwOk": kw_ok,
                "noBleed": no_bleed,
                "passed": case_pass,
                "latencyMs": lat_ms,
            }
        )

    total_ran = len(results)
    accuracy = round((passed / total_ran) * 100, 2) if total_ran else 0.0
    avg_lat = round(sum(latencies) / total_ran, 2) if total_ran else 0.0
    saved = record_evaluation(
        tag=body.tag,
        model_name=active_model,
        total_cases=total_ran,
        passed_cases=passed,
        keyword_accuracy=accuracy,
        avg_latency_ms=avg_lat,
        details=results,
    )
    return {
        "ok": True,
        **saved,
        "summary": {
            "totalCases": total_ran,
            "passedCases": passed,
            "keywordAccuracy": accuracy,
            "avgLatencyMs": avg_lat,
        },
        "results": results,
    }


@app.get("/api/ai/status")
def api_ai_status():
    ol = check_ollama_status()
    base_model, ft_model, active_mode, allow_fallback = _get_env_model_config()
    active_model = ft_model if (active_mode == "finetuned" and ft_model) else base_model
    diag = get_db_diagnostics()
    return {
        "ok": True,
        "provider": "ollama",
        "ollama": ol,
        "modelConfig": {
            "baseModel": base_model,
            "finetunedModel": ft_model,
            "activeMode": active_mode,
            "allowFallback": allow_fallback,
        },
        "activeModel": active_model,
        "embeddingModel": EMBEDDING_MODEL_NAME,
        "ragConnected": diag.get("tableCounts", {}).get("approved_chunks", 0) > 0,
        "timestamp": now_iso(),
    }


@app.get("/api/ai/models")
def api_ai_models():
    ol = check_ollama_status()
    base_model, ft_model, active_mode, allow_fallback = _get_env_model_config()
    active_model = ft_model if (active_mode == "finetuned" and ft_model) else base_model
    return {
        "ok": True,
        "available": ol.get("available", False),
        "models": ol.get("models") or [],
        "baseModel": base_model,
        "finetunedModel": ft_model,
        "activeMode": active_mode,
        "activeModel": active_model,
        "allowFallback": allow_fallback,
    }


@app.post("/api/ai/models/switch")
def api_ai_models_switch(body: ModelSwitchRequest, _admin: str = Depends(require_admin)):
    req_model = (body.model or "").strip()
    req_mode = (body.mode or "").strip().lower()

    if req_mode and req_mode not in ("base", "finetuned"):
        raise HTTPException(status_code=400, detail="Chế độ model không hợp lệ (chỉ hỗ trợ 'base' hoặc 'finetuned').")
    if req_model and not _MODEL_NAME_RE.fullmatch(req_model):
        raise HTTPException(status_code=400, detail="Tên model chứa ký tự không hợp lệ.")
    if not req_model and not req_mode:
        raise HTTPException(status_code=400, detail="Vui lòng cung cấp 'model' hoặc 'mode' cần chuyển.")

    base_model, ft_model, current_mode, _ = _get_env_model_config()
    target_mode = req_mode or current_mode
    target_model = req_model or (ft_model if target_mode == "finetuned" else base_model)
    if not target_model:
        raise HTTPException(status_code=400, detail="Chưa cấu hình FINETUNED_GENERATION_MODEL để chuyển sang chế độ finetuned.")

    ol = check_ollama_status(force=True)
    tags = ol.get("models") or []
    if not ol.get("available") or not _model_in_tags(target_model, tags):
        raise HTTPException(
            status_code=503,
            detail=f"Model '{target_model}' hiện không khả dụng trên Ollama ({OLLAMA_BASE_URL}).",
        )

    os.environ["ACTIVE_MODEL_MODE"] = target_mode
    if req_model:
        if target_mode == "finetuned":
            os.environ["FINETUNED_GENERATION_MODEL"] = target_model
        else:
            os.environ["GENERATION_MODEL"] = target_model

    CHAT_RESPONSE_CACHE.clear()
    check_ollama_status(force=True)
    new_base, new_ft, new_mode, _ = _get_env_model_config()
    active_model = new_ft if (new_mode == "finetuned" and new_ft) else new_base
    return {
        "ok": True,
        "activeMode": new_mode,
        "activeModel": active_model,
        "baseModel": new_base,
        "finetunedModel": new_ft,
    }


@app.get("/api/ai/metrics")
def api_ai_metrics(hours: int = 24, _admin: str = Depends(require_admin)):
    window_hours = max(1, min(int(hours or 24), 720))
    return {
        "ok": True,
        "windowHours": window_hours,
        "metrics": get_ai_metrics(hours=window_hours),
    }


@app.post("/api/admin/rag-sync-raw")
def api_admin_rag_sync_raw(_admin: str = Depends(require_admin)):
    return {"ok": True, **sync_raw_markdown_documents()}


@app.post("/api/admin/rag-hnsw-index")
def api_admin_rag_hnsw_index(_admin: str = Depends(require_admin)):
    return {"ok": True, **ensure_rag_hnsw_index()}


# ==========================================================================
# 3. Static Frontend Assets & SPA Fallback
# ==========================================================================
app.mount("/", StaticFiles(directory=str(PUBLIC_DIR), html=True), name="public")

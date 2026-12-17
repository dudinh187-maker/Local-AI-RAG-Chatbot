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
import requests
from fastapi import Depends, FastAPI, HTTPException, Request, Response
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from psycopg.rows import dict_row
from starlette.concurrency import run_in_threadpool

from backend.services.db_runtime import (
    OLLAMA_BASE_URL,
    detect_pgvector_column,
    ensure_local_postgresql_started,
    ensure_schema_and_seed,
    get_connection,
    get_db_config,
    sync_missing_embeddings,
)
from backend.services.chat_service import (
    check_ollama_status,
    get_rag_engine_status,
    now_iso,
    process_chat_message,
    summarize_chat_session,
)
from backend.services.rag_admin_service import ingest_rag_document
from backend.services.sql_service import get_all_service_plans

PROJECT_ROOT = Path(__file__).resolve().parents[1]
PUBLIC_DIR = PROJECT_ROOT / "public"
MAX_DOCUMENT_FILE_BYTES = 10 * 1024 * 1024
CHAT_SESSION_COOKIE = "customer_chat_session"
CHAT_SESSION_AGE = 7 * 24 * 60 * 60

ADMIN_USER = os.getenv("ADMIN_USER", "admin")
ADMIN_PASS = os.getenv("ADMIN_PASS")
ADMIN_SECRET = os.getenv("ADMIN_SECRET") or secrets.token_urlsafe(48)

DATACENTER_NODES = [
    {
        "id": "vnpt-nam-thang-long",
        "code": "HAN-DC01",
        "operator": "Data VNPT",
        "city": "Hà Nội",
        "address": "Khu CN Nam Thăng Long, Bắc Từ Liêm, Hà Nội",
        "standard": "Tier 3 Uptime",
        "power": "Dự phòng N+1",
        "climate": "22±1°C · 50±10%",
        "fireSystem": "Khí Nitơ (N2)",
        "latencyMs": 4,
        "uptime": "99.98%",
        "status": "operational",
    },
    {
        "id": "vnpt-tan-thuan",
        "code": "SGN-DC02",
        "operator": "Data VNPT",
        "city": "TP. Hồ Chí Minh",
        "address": "Khu chế xuất Tân Thuận, Quận 7, TP. Hồ Chí Minh",
        "standard": "Tier 3 Uptime",
        "power": "Dự phòng N+1",
        "climate": "22±1°C · 50±10%",
        "fireSystem": "Khí Nitơ (N2)",
        "latencyMs": 5,
        "uptime": "99.97%",
        "status": "operational",
    },
    {
        "id": "viettel-phap-van",
        "code": "HAN-DC03",
        "operator": "Data Viettel",
        "city": "Hà Nội",
        "address": "Km1 Pháp Vân – Cầu Giẽ, Hoàng Mai, Hà Nội",
        "standard": "Tier 3 Uptime",
        "power": "Dự phòng 2N",
        "climate": "22±1°C · 50±10%",
        "fireSystem": "Khí Nitơ (N2)",
        "latencyMs": 3,
        "uptime": "99.99%",
        "status": "operational",
    },
    {
        "id": "viettel-song-than",
        "code": "SGN-DC04",
        "operator": "Data Viettel",
        "city": "Bình Dương – TP.HCM",
        "address": "Khu Công nghiệp Sóng Thần, Dĩ An, Bình Dương",
        "standard": "Tier 3 Uptime",
        "power": "Dự phòng N+1",
        "climate": "22±1°C · 50±10%",
        "fireSystem": "Khí Nitơ (N2)",
        "latencyMs": 6,
        "uptime": "99.98%",
        "status": "operational",
    },
]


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
            has_pgvector = detect_pgvector_column(conn)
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
                        (SELECT COUNT(*) FROM newsletter_subscribers) AS newsletter_subscribers,
                        (SELECT COUNT(*) FROM customer_contracts) AS customer_contracts,
                        (SELECT COUNT(*) FROM customer_contracts WHERE status = 'active' AND end_date <= CURRENT_DATE + INTERVAL '15 days') AS expiring_contracts;
                    """
                )
                counts = {k: int(v) for k, v in cur.fetchone().items()}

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
    ensure_local_postgresql_started()
    try:
        ensure_schema_and_seed()
    except Exception as exc:
        print("Database schema/seed warning:", exc)

    ol = check_ollama_status(force=True)
    if ol.get("available") and ol.get("hasBgeM3"):
        try:
            sync_missing_embeddings()
        except Exception as exc:
            print("Vector sync warning:", exc)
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


@app.get("/api/chat/history")
def api_chat_history(request: Request, response: Response):
    response.headers["Cache-Control"] = "no-store"
    token = customer_chat_token(request)
    if not token:
        return {"ok": True, "messages": []}

    with get_connection() as conn:
        with conn.cursor(row_factory=dict_row) as cur:
            cur.execute(
                """
                SELECT cm.role, cm.content, cm.cited_sources, cm.latency_ms, cm.created_at
                FROM chat_messages cm
                JOIN conversation_sessions cs ON cs.session_id = cm.session_id
                WHERE cs.session_token = %s
                ORDER BY cm.message_id DESC
                LIMIT 60;
                """,
                (token,),
            )
            rows = cur.fetchall()

    return {
        "ok": True,
        "messages": [
            {
                "role": row["role"],
                "content": row["content"],
                "sources": (
                    json.loads(row["cited_sources"])
                    if isinstance(row["cited_sources"], str)
                    else row["cited_sources"] or []
                ),
                "latencyMs": row["latency_ms"],
                "timestamp": _to_iso(row["created_at"]),
            }
            for row in reversed(rows)
        ],
    }


# @app.post("/api/chat")
# def api_chat(body: dict, request: Request, response: Response):
#     message = str(body.get("message") or "").strip()
#     if not message:
#         return JSONResponse(status_code=400, content={"ok": False, "message": "Vui lòng nhập nội dung tin nhắn."})

#     session_token = customer_chat_token(request) or f"web-{secrets.token_hex(24)}"
#     rag_response = process_chat_message(session_token, message)
#     response.headers["Cache-Control"] = "no-store"
#     response.set_cookie(
#         CHAT_SESSION_COOKIE,
#         session_token,
#         max_age=CHAT_SESSION_AGE,
#         path="/api/chat",
#         httponly=True,
#         samesite="lax",
#         secure=request.url.scheme == "https",
#     )
#     return {
#         "ok": True,
#         "reply": rag_response["answer"],
#         "intentType": rag_response.get("intentType"),
#         "retrievalMode": rag_response.get("retrievalMode"),
#         "sources": rag_response.get("sources") or [],
#         "latencyMs": rag_response.get("latencyMs"),
#         "timestamp": now_iso(),
#     }

@app.post("/api/chat")
def api_chat(body: dict, request: Request, response: Response):
    message = str(body.get("message") or "").strip()
    if not message:
        return JSONResponse(status_code=400, content={"ok": False, "message": "Vui lòng nhập nội dung tin nhắn."})

    session_token = customer_chat_token(request) or f"web-{secrets.token_hex(24)}"
    rag_response = process_chat_message(session_token, message) or {}
    reply_text = (
        rag_response.get("answer")
        or "Xin lỗi, hệ thống AI đang quá tải tạm thời. Bạn vui lòng thử gửi lại tin nhắn sau ít giây."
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
        "reply": reply_text,
        "intentType": rag_response.get("intentType") or "FALLBACK",
        "retrievalMode": rag_response.get("retrievalMode") or "none",
        "sources": rag_response.get("sources") or [],
        "latencyMs": rag_response.get("latencyMs") or 0,
        "timestamp": now_iso(),
    }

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
        raise HTTPException(status_code=503, detail="Mật khẩu quản trị chưa được cấu hình trong tệp .env (ADMIN_PASS).")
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
        has_pgvector = detect_pgvector_column(conn)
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
                    "citedSources": json.loads(m["cited_sources"])
                    if isinstance(m.get("cited_sources"), str)
                    else (m.get("cited_sources") or []),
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
                ORDER BY cs.last_activity DESC, cm.message_id ASC;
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
                        "citedSources": json.loads(cs_raw) if isinstance(cs_raw, str) else (cs_raw or []),
                        "latencyMs": row.get("latency_ms"),
                        "createdAt": _to_iso(row.get("created_at")),
                    }
                )

            chat_sessions = list(sessions_map.values())

            cur.execute("SELECT email, subscribed_at FROM newsletter_subscribers ORDER BY subscriber_id DESC;")
            subscribers = [
                {"email": s["email"], "subscribedAt": _to_iso(s.get("subscribed_at"))}
                for s in cur.fetchall()
            ]

            cur.execute("SELECT * FROM service_plans ORDER BY service_category, price_vnd ASC;")
            service_plans = []
            for p in cur.fetchall():
                p["price_vnd"] = int(p["price_vnd"])if p.get("price_vnd") is not None else 0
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
        r["total_amount"] = int(r["total_amount"])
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
    total_amount = int(body.get("total_amount") or 0)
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
@app.post("/api/admin/chats/{session_token}/summarize")
def api_summarize_chat(session_token: str, _admin: str = Depends(require_admin)):
    summary = summarize_chat_session(session_token)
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
    return {"ok": True}


@app.post("/api/admin/rag-sync-vectors")
def api_sync_vectors(_admin: str = Depends(require_admin)):
    result = sync_missing_embeddings()
    return {"ok": True, **result}


# ==========================================================================
# 3. Static Frontend Assets & SPA Fallback
# ==========================================================================
app.mount("/", StaticFiles(directory=str(PUBLIC_DIR), html=True), name="public")

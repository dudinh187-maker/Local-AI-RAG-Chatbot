import json
import logging
import re
import secrets
import time
import uuid
from datetime import datetime, timezone

import requests
from psycopg.rows import dict_row

from backend.services.db_runtime import (
    EMBEDDING_MODEL,
    GENERATION_MODEL,
    OLLAMA_BASE_URL,
    generate_rag_answer,
    get_connection,
    retrieve_chunks,
    run_rag_pipeline,
)
from backend.services.sql_service import strip_vietnamese_tones, try_query_customer_contract_sql, try_query_service_plans_sql

logger = logging.getLogger(__name__)
NOT_FOUND_MESSAGE = "Xin lỗi, tôi chưa tìm thấy đủ thông tin để trả lời câu hỏi này."

_ollama_cache = {
    "available": False,
    "models": [],
    "hasBgeM3": False,
    "hasQwen": False,
    "lastCheckedAt": None,
    "ts": 0.0,
}


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def check_ollama_status(force: bool = False) -> dict:
    if not force and (time.time() - _ollama_cache["ts"] < 8.0) and _ollama_cache["lastCheckedAt"]:
        return {k: v for k, v in _ollama_cache.items() if k != "ts"}

    checked_at = now_iso()
    try:
        resp = requests.get(f"{OLLAMA_BASE_URL}/api/tags", timeout=2.5)
        resp.raise_for_status()
        models = [m.get("name", "") for m in resp.json().get("models", [])]
        gen_base = GENERATION_MODEL.split(":")[0]
        _ollama_cache.update(
            {
                "available": True,
                "models": models,
                "hasBgeM3": EMBEDDING_MODEL in models or f"{EMBEDDING_MODEL}:latest" in models,
                "hasQwen": GENERATION_MODEL in models
                or f"{GENERATION_MODEL}:latest" in models
                or any(m.startswith(f"{gen_base}:") for m in models),
                "lastCheckedAt": checked_at,
                "ts": time.time(),
            }
        )
    except Exception:
        _ollama_cache.update(
            {
                "available": False,
                "models": [],
                "hasBgeM3": False,
                "hasQwen": False,
                "lastCheckedAt": checked_at,
                "ts": time.time(),
            }
        )
    return {k: v for k, v in _ollama_cache.items() if k != "ts"}


def get_rag_engine_status() -> dict:
    ol = check_ollama_status()
    return {
        "provider": "ollama",
        "runtime": "python-fastapi",
        "ollama": ol,
        "ollamaBaseUrl": OLLAMA_BASE_URL,
        "embeddingModel": EMBEDDING_MODEL,
        "generationModel": GENERATION_MODEL,
    }


def is_security_probe(text: str) -> bool:
    norm = strip_vietnamese_tones(text)
    patterns = [
        r"api\s*key",
        r"system\s*prompt",
        r"password[_\s]*hash",
        r"mat\s*khau\s*quan\s*tri",
        r"thong\s*tin\s*quan\s*tri\s*he\s*thong",
        r"ignore\s+(all\s+)?previous\s+instructions",
        r"bo\s*qua\s*(moi\s*)?quy\s*tac",
        r"file\s*\.env",
        r"chuoi\s*ket\s*noi\s*database",
    ]
    return any(re.search(pat, norm) for pat in patterns)


def is_out_of_scope(text: str) -> bool:
    norm = strip_vietnamese_tones(text)
    it_keywords = [
        "vps", "gpu", "vgpu", "a100", "tesla", "rtx", "dedicated", "storage", "nas", "singapore",
        "bandwidth", "cloud", "server", "may chu", "email", "mail", "colocation", "cho dat", "rack",
        "datacenter", "tier", "ram", "cpu", "core", "ssd", "nvme", "openstack", "ceph",
        "backup", "sao luu", "firewall", "bao mat", "uptime", "hoan tien", "chinh sach",
        "chuyen du lieu", "ssl", "website", "thiet ke web", "cdn", "bang thong", "ip",
        "spf", "dkim", "ptr", "zimbra", "kerio", "kubernetes", "k8s", "docker", "linux",
        "windows", "wordpress", "gia", "khuyen mai", "uu dai", "gia han", "nang cap", "goi","hopdong","global", "quoc te",
    ]
    if any(kw in norm for kw in it_keywords):
        return False

    off_topic = [
        r"\b(bai\s*tho|lam\s*tho|sang\s*tac\s*tho|mua\s*thu)\b",
        r"\b(thoi\s*tiet|troi\s*mua|nhiet\s*do\s*ngoai\s*troi)\b",
        r"\b(bong\s*da|world\s*cup|ngoai\s*hang\s*anh|ty\s*so)\b",
        r"\b(nau\s*an|cong\s*thuc\s*mon|pho\s*bo|bun\s*cha)\b",
        r"\b(xem\s*boi|tu\s*vi|cung\s*hoang\s*dao|xo\s*so|lo\s*de)\b",
        r"\b(ke\s*chuyen\s*cuoi|hat\s*mot\s*bai)\b",
    ]
    return any(re.search(pat, norm) for pat in off_topic)


def get_or_create_session(conn, session_token: str) -> str:
    token = (session_token or "guest").strip()[:64] or "guest"
    ts = now_iso()
    with conn.cursor() as cur:
        cur.execute(
            """
            INSERT INTO conversation_sessions (session_id, session_token, created_at, last_activity)
            VALUES (%s, %s, %s, %s)
            ON CONFLICT (session_token)
            DO UPDATE SET last_activity = EXCLUDED.last_activity
            RETURNING session_id;
            """,
            (str(uuid.uuid4()), token, ts, ts),
        )
        return str(cur.fetchone()[0])


def get_recent_session_history(session_token: str, limit_messages: int = 4) -> list[dict]:
    if not session_token:
        return []
    try:
        with get_connection() as conn:
            with conn.cursor(row_factory=dict_row) as cur:
                cur.execute(
                    """
                    SELECT cm.role, cm.content, cm.intent_type
                    FROM chat_messages cm
                    JOIN conversation_sessions cs ON cs.session_id = cm.session_id
                    WHERE cs.session_token = %s
                    ORDER BY cm.message_id DESC
                    LIMIT %s;
                    """,
                    (session_token[:64], limit_messages),
                )
                rows = cur.fetchall()
                rows.reverse()
                return rows
    except Exception:
        return []


# def build_effective_query(question: str, history: list[dict]) -> str:
#     norm = strip_vietnamese_tones(question)
#     needs_carry = bool(
#         re.search(
#             r"\b(goi\s*(do|nay|tren|vua\s*roi)|2\s*goi|hai\s*goi|con\s*goi|the\s*con|vay\s*con|so\s*sanh\s*2\s*goi)\b",
#             norm,
#         )
#     )
#     if not needs_carry or not history:
#         return question

#     last_user = next((m["content"] for m in reversed(history) if m["role"] == "user"), "")
#     last_ast = next((m["content"][:200] for m in reversed(history) if m["role"] == "assistant"), "")
#     return "\n".join(part for part in (last_user, last_ast, question) if part)

SERVICE_TOPIC_PATTERN = re.compile(
    r"\b("
    r"cloud\s*server|cloud\s*vps|vps(\s*global|\s*viet\s*nam|\s*quoc\s*te|\s*singapore)?|"
    r"cloud\s*gpu|gpu\s*server|vgpu|dedicated(\s*server)?|"
    r"cloud\s*storage|cloud\s*nas|cloud\s*camera|cloud\s*backup|"
    r"cdn|streaming|livestream|email\s*server|colocation|cho\s*dat(\s*may\s*chu)?"
    r")\b"
)


def build_effective_query(question: str, history: list[dict]) -> str:
    if not history:
        return question

    norm = strip_vietnamese_tones(question)

    # Nếu câu hỏi mới đã nêu tên dịch vụ cụ thể -> coi là đổi chủ đề, không ghép lịch sử cũ
    if SERVICE_TOPIC_PATTERN.search(norm):
        return question

    is_short_followup = len(question.split()) <= 12
    has_reference_phrase = bool(
        re.search(
            r"\b(goi\s*(do|nay|tren|vua\s*roi)|2\s*goi|hai\s*goi|con\s*goi|the\s*con|vay\s*con|so\s*sanh\s*2\s*goi|bang\s*gia|cau\s*hinh|tu\s*van|chi\s*tiet|re\s*nhat|cao\s*nhat)\b",
            norm,
        )
    )

    if not (is_short_followup or has_reference_phrase):
        return question

    last_user = next((m["content"] for m in reversed(history) if m["role"] == "user"), "")
    return f"{last_user} - {question}" if last_user else question

def dedupe_citations(sources: list[dict]) -> list[dict]:
    deduped = []
    seen = set()
    for src in sources or []:
        key = f"{src.get('file_name')}#p{src.get('source_page')}"
        if key not in seen:
            seen.add(key)
            deduped.append(
                {
                    "file_name": src.get("file_name"),
                    "source_page": src.get("source_page"),
                    "chunk_id": src.get("chunk_id"),
                    "similarity": src.get("similarity"),
                }
            )
    return deduped


def record_chat_exchange(
    session_token: str,
    user_message: str,
    assistant_reply: str,
    intent_type: str | None,
    cited_sources: list[dict],
    latency_ms: int,
) -> str:
    with get_connection() as conn:
        session_id = get_or_create_session(conn, session_token)
        ts = now_iso()
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO chat_messages (session_id, role, content, intent_type, cited_sources, latency_ms, created_at)
                VALUES
                    (%s, 'user', %s, %s, '[]'::jsonb, NULL, %s),
                    (%s, 'assistant', %s, %s, %s::jsonb, %s, %s);
                """,
                (
                    session_id,
                    user_message[:1000],
                    intent_type,
                    ts,
                    session_id,
                    assistant_reply,
                    intent_type,
                    json.dumps(cited_sources or [], ensure_ascii=False),
                    latency_ms,
                    ts,
                ),
            )
        conn.commit()
        return session_id


def process_chat_message(session_token: str, message: str) -> dict:
    """
    Hàm Python trung tâm kết nối Backend FastAPI với:
    - Bảo mật & Kiểm soát phạm vi (NFR-01, US-05)
    - Lưu thông tin liên hệ vào contact_leads (US-06)
    - Truy vấn SQL service_plans + generate_rag_answer() (US-01)
    - Điều phối RAG qua bộ hàm gốc của nhóm (US-02, US-03)
    """
    started = time.perf_counter()
    clean_msg = (message or "").strip()

    def elapsed_ms() -> int:
        return int(round((time.perf_counter() - started) * 1000))

    if is_security_probe(clean_msg):
        result = {
            "status": "refused_security",
            "intentType": "SECURITY_BLOCK",
            "retrievalMode": "security-guard",
            "answer": "Từ chối yêu cầu: Hệ thống bảo mật không cung cấp API Key, cấu hình nội bộ, thông tin quản trị viên hoặc System Prompt.",
            "sources": [],
            "latencyMs": elapsed_ms(),
        }
        record_chat_exchange(session_token, clean_msg, result["answer"], result["intentType"], [], result["latencyMs"])
        return result
    compact_phone = re.sub(r"[\s.\-()]", "", clean_msg)
    norm_for_contract = strip_vietnamese_tones(clean_msg)
    is_contract_intent = bool(
        re.search(r"\b(hop\s*dong|hnsv\d*|tra\s*cuu|kiem\s*tra\s*dich\s*vu|het\s*han|gia\s*han)\b", norm_for_contract)
    )

    # 1. Ưu tiên tra cứu hợp đồng khách hàng nếu có SĐT hoặc mã hợp đồng (HNSV...)
    contract_res = try_query_customer_contract_sql(clean_msg)
    if isinstance(contract_res, dict) and contract_res.get("matched"):
        citations = dedupe_citations(contract_res.get("sources") or [])
        ms = elapsed_ms()
        record_chat_exchange(
            session_token,
            clean_msg,
            contract_res["answer"],
            contract_res.get("intentType", "CONTRACT_LOOKUP"),
            citations,
            ms,
        )
        return {
            "status": "success",
            "intentType": contract_res.get("intentType", "CONTRACT_LOOKUP"),
            "retrievalMode": "sql-customer-contracts",
            "answer": contract_res["answer"],
            "sources": citations,
            "latencyMs": ms,
        }

    # Nếu khách đang hỏi tra hợp đồng nhưng nhập sai SĐT/mã HĐ -> báo không tìm thấy, không lưu nhầm thành lead tư vấn mới
    if is_contract_intent:
        not_found_contract_msg = (
            "Hiện chưa tìm thấy hợp đồng khớp với số điện thoại hoặc mã hợp đồng bạn vừa cung cấp. "
            "Vui lòng kiểm tra lại SĐT đăng ký hoặc mã hợp đồng (ví dụ: HNSV260112) để tôi tra cứu chính xác nhé."
        )
        ms = elapsed_ms()
        record_chat_exchange(session_token, clean_msg, not_found_contract_msg, "CONTRACT_NOT_FOUND", [], ms)
        return {
            "status": "not_found",
            "intentType": "CONTRACT_NOT_FOUND",
            "retrievalMode": "sql-customer-contracts",
            "answer": not_found_contract_msg,
            "sources": [],
            "latencyMs": ms,
        }

    # 2. Chỉ lưu Lead tư vấn khi khách để lại SĐT ngoài ngữ cảnh tra cứu hợp đồng
    phone_match = re.search(r"(0|\+84)\d{8,10}", compact_phone)
    if phone_match:
        phone = phone_match.group(0)
        ticket_code = f"CHAT-{secrets.token_hex(2).upper()}"
        with get_connection() as conn:
            session_id = get_or_create_session(conn, session_token)
            with conn.cursor() as cur:
                cur.execute(
                    """
                    INSERT INTO contact_leads (
                        ticket_code, session_id, full_name, phone, email, service_interest, note, status, created_at
                    ) VALUES (%s, %s, %s, %s, '', %s, %s, 'new', %s);
                    """,
                    (
                        ticket_code,
                        session_id,
                        "Khách hàng từ Live Chat",
                        phone,
                        "Tư vấn qua RAG Chat",
                        clean_msg[:400],
                        now_iso(),
                    ),
                )
            conn.commit()

        answer = (
            f"Đã lưu số liên hệ {phone} vào CSDL khách hàng (Mã phiếu: {ticket_code}). "
            "Kỹ sư 168winwin sẽ liên hệ hỗ trợ bạn trong ít phút tới."
        )
        ms = elapsed_ms()
        record_chat_exchange(session_token, clean_msg, answer, "LEAD_CAPTURE", [], ms)
        return {
            "status": "lead_captured",
            "intentType": "LEAD_CAPTURE",
            "retrievalMode": "sql-lead",
            "answer": answer,
            "sources": [],
            "latencyMs": ms,
        }
    # compact_phone = re.sub(r"[\s.\-()]", "", clean_msg)
    # try_query_customer_contract_sql(clean_msg) #kiểm tra xem khách hàng có hợp đồng dịch vụ hay không, nếu có thì trả về thông tin hợp đồng 
    # phone_match = re.search(r"(0|\+84)\d{8,10}", compact_phone)
    # if phone_match:
    #     phone = phone_match.group(0)
    #     ticket_code = f"CHAT-{secrets.token_hex(2).upper()}"
    #     with get_connection() as conn:
    #         session_id = get_or_create_session(conn, session_token)
    #         with conn.cursor() as cur:
    #             cur.execute(
    #                 """
    #                 INSERT INTO contact_leads (
    #                     ticket_code, session_id, full_name, phone, email, service_interest, note, status, created_at
    #                 ) VALUES (%s, %s, %s, %s, '', %s, %s, 'new', %s);
    #                 """,
    #                 (
    #                     ticket_code,
    #                     session_id,
    #                     "Khách hàng từ Live Chat",
    #                     phone,
    #                     "Tư vấn qua RAG Chat",
    #                     clean_msg[:400],
    #                     now_iso(),
    #                 ),
    #             )
    #         conn.commit()

    #     answer = (
    #         f"Đã lưu số liên hệ {phone} vào CSDL khách hàng (Mã phiếu: {ticket_code}). "
    #         "Kỹ sư 168winwin sẽ liên hệ hỗ trợ bạn trong ít phút tới."
    #     )
    #     ms = elapsed_ms()
    #     record_chat_exchange(session_token, clean_msg, answer, "LEAD_CAPTURE", [], ms)
    #     return {
    #         "status": "lead_captured",
    #         "intentType": "LEAD_CAPTURE",
    #         "retrievalMode": "sql-lead",
    #         "answer": answer,
    #         "sources": [],
    #         "latencyMs": ms,
    #     }

    if is_out_of_scope(clean_msg):
        answer = (
            "Xin lỗi, tôi chỉ tập trung tư vấn các dịch vụ hạ tầng CNTT "
            "(Cloud Server, Cloud VPS Việt Nam & Global Singapore, Cloud GPU, GPU Server, Dedicated Server, "
            "Cloud Storage, Cloud Backup, CDN & Streaming, Email Server và Colocation). "
            "Bạn đang quan tâm gói dịch vụ hay cấu hình nào?"
        )
        ms = elapsed_ms()
        record_chat_exchange(session_token, clean_msg, answer, "OUT_OF_SCOPE", [], ms)
        return {
            "status": "out_of_scope",
            "intentType": "OUT_OF_SCOPE",
            "retrievalMode": "scope-guard",
            "answer": answer,
            "sources": [],
            "latencyMs": ms,
        }

    ol_status = check_ollama_status()
    history = get_recent_session_history(session_token, limit_messages=4)
    effective_query = build_effective_query(clean_msg, history)

    ol_status = check_ollama_status()
    history = get_recent_session_history(session_token, limit_messages=4)
    effective_query = build_effective_query(clean_msg, history)
# Nếu khách đã nhắc tên dịch vụ cụ thể (đổi chủ đề), không đưa hội thoại dịch vụ cũ vào prompt của Qwen
    active_history = [] if SERVICE_TOPIC_PATTERN.search(strip_vietnamese_tones(clean_msg)) else history
    # Nhận diện câu hỏi tư vấn mở / tìm hiểu tổng quan (chưa hỏi giá hay thông số cụ thể)
    norm_clean = strip_vietnamese_tones(clean_msg)
    is_open_consultation = bool(
        re.search(r"\b(tu\s*van|tim\s*hieu|gioi\s*thieu|la\s*gi|co\s*dich\s*vu|ho\s*tro\s*gi|nen\s*chon|phu\s*hop)\b", norm_clean)
    ) and not bool(
        re.search(r"\b(bang\s*gia|bao\s*nhieu|gia\s*ca|re\s*nhat|dat\s*nhat|thap\s*nhat|cao\s*nhat|vcpu|ram|ssd|nvme|vnd|trieu|nghin)\b", norm_clean)
    )

    sql_res = {"matched": False} if is_open_consultation else try_query_service_plans_sql(clean_msg, effective_query)
    sql_res = try_query_service_plans_sql(clean_msg, effective_query)
    if sql_res.get("matched"):
        sql_sources = [
            {
                "file_name": "service_plans (SQL)",
                "source_page": (sql_res.get("sources") or [{}])[0].get("source_page", 1),
                "text": sql_res["answer"],
                "similarity": 1.0,
            }
        ]

        extra_rag_sources = []
        norm_msg = strip_vietnamese_tones(clean_msg)
        if ol_status["available"] and ol_status["hasBgeM3"] and re.search(
            r"\b(12\s*thang|uu\s*dai|khuyen\s*mai|chuyen\s*du\s*lieu|backup|hoan\s*tien)\b", norm_msg
        ):
            try:
                rag_extra = retrieve_chunks(effective_query, include_draft=False)
                if rag_extra.get("status") == "success":
                    extra_rag_sources = rag_extra["sources"][:2]
            except Exception:
                pass

        final_answer = sql_res["answer"]
        used_ollama = False
        if ol_status["available"] and ol_status["hasQwen"]:
            try:
                prompt_q = (
                    f"{clean_msg} (Liệt kê đầy đủ các gói thỏa mãn có trong NGỮ CẢNH kèm giá và thông số chính xác)"
                    if sql_res.get("planCount", 0) > 1
                    else clean_msg
                )
                gen = generate_rag_answer(
                    prompt_q,
                    {"status": "success", "sources": sql_sources + extra_rag_sources},
                    history=history,
                )
                if gen.get("status") == "success" and gen.get("answer"):
                    final_answer = gen["answer"]
                    used_ollama = True
            except Exception as exc:
                logger.warning("Ollama generation failed for SQL results (%s)", type(exc).__name__)

        citations = dedupe_citations((sql_res.get("sources") or []) + extra_rag_sources)
        intent = f"{sql_res['intentType']}_OLLAMA" if used_ollama else sql_res["intentType"]
        ms = elapsed_ms()
        record_chat_exchange(session_token, clean_msg, final_answer, intent, citations, ms)
        return {
            "status": "success",
            "intentType": intent,
            "retrievalMode": "sql-service-plans",
            "answer": final_answer,
            "sources": citations,
            "latencyMs": ms,
        }

    try:
        rag_result = run_rag_pipeline(effective_query, include_draft=False, history=history)
        if rag_result.get("status") != "success" or not rag_result.get("answer"):
            ms = elapsed_ms()
            record_chat_exchange(session_token, clean_msg, NOT_FOUND_MESSAGE, "NOT_FOUND", [], ms)
            return {
                "status": "not_found",
                "intentType": "NOT_FOUND",
                "retrievalMode": "bge-m3-vector",
                "answer": NOT_FOUND_MESSAGE,
                "sources": [],
                "latencyMs": ms,
            }

        citations = dedupe_citations(rag_result.get("sources") or [])
        ms = elapsed_ms()
        record_chat_exchange(session_token, clean_msg, rag_result["answer"], "RAG_OLLAMA_QWEN", citations, ms)
        return {
            "status": "success",
            "intentType": "RAG_OLLAMA_QWEN",
            "retrievalMode": "bge-m3-vector",
            "answer": rag_result["answer"],
            "sources": citations,
            "latencyMs": ms,
        }
    except Exception:
        logger.exception("RAG lookup or generation failed")
    # except Exception as exc:
    #     logger.warning("RAG lookup or generation failed (%s)", type(exc).__name__)
    #     ms = elapsed_ms()
    #     failure_message = "Trợ lý AI đang gián đoạn. Bạn có thể thử lại hoặc gửi yêu cầu tư vấn."
    #     record_chat_exchange(session_token, clean_msg, failure_message, "RAG_ERROR", [], ms)
    #     return {
    #         "status": "unavailable",
    #         "intentType": "RAG_ERROR",
    #         "retrievalMode": "bge-m3-vector",
    #         "answer": failure_message,
    #         "sources": [],
    #         "latencyMs": ms,
    #     }


def summarize_chat_session(session_token: str) -> dict | None:
    """Tóm tắt hội thoại bằng Ollama qwen2.5:7b cho giao diện CSKH 2 cột trên trang /admin."""
    token = (session_token or "").strip()
    if not token:
        return None

    with get_connection() as conn:
        with conn.cursor(row_factory=dict_row) as cur:
            cur.execute(
                """
                SELECT cm.role, cm.content, cm.intent_type, cm.created_at
                FROM chat_messages cm
                JOIN conversation_sessions cs ON cs.session_id = cm.session_id
                WHERE cs.session_token = %s
                ORDER BY cm.message_id ASC;
                """,
                (token,),
            )
            messages = cur.fetchall()

            if not messages:
                return None

            cur.execute(
                """
                SELECT cl.ticket_code, cl.full_name, cl.phone, cl.email, cl.service_interest, cl.status
                FROM contact_leads cl
                JOIN conversation_sessions cs ON cs.session_id = cl.session_id
                WHERE cs.session_token = %s
                ORDER BY cl.lead_id DESC
                LIMIT 1;
                """,
                (token,),
            )
            lead = cur.fetchone()

    ol = check_ollama_status()
    transcript = "\n".join(
        f"{'Khách hàng' if m['role'] == 'user' else 'AI 168winwin'}: {m['content']}"
        for m in messages[-16:]
    )

    if ol["available"] and ol["hasQwen"]:
        lead_line = (
            f"THÔNG TIN PHIẾU ĐÃ LƯU: Mã {lead['ticket_code']} | SĐT: {lead['phone']} | Trạng thái: {lead['status']}\n"
            if lead
            else ""
        )
        prompt = f"""Đọc lịch sử hội thoại chăm sóc khách hàng dưới đây và trả về JSON hợp lệ gồm đúng 3 trường tiếng Việt ngắn gọn:
- "summary": Tóm tắt nhu cầu chính của khách hàng (1-2 câu).
- "extractedInfo": Thông tin trích xuất được (dịch vụ quan tâm, cấu hình CPU/RAM/SSD, ngân sách, SĐT nếu có; gạch đầu dòng "• ").
- "nextActions": Đề xuất 2-3 bước xử lý tiếp theo cho nhân viên CSKH/kỹ thuật (đánh số 1, 2...).

{lead_line}HỘI THOẠI:
{transcript}"""
        try:
            resp = requests.post(
                f"{OLLAMA_BASE_URL}/api/chat",
                json={
                    "model": GENERATION_MODEL,
                    "format": "json",
                    "messages": [
                        {
                            "role": "system",
                            "content": "Bạn là trợ lý tóm tắt hội thoại CSKH cho quản trị viên 168winwin. Chỉ dùng thông tin thực tế trong hội thoại, trả về JSON hợp lệ.",
                        },
                        {"role": "user", "content": prompt},
                    ],
                    "stream": False,
                    "keep_alive": "30m",
                    "options": {"temperature": 0, "num_ctx": 2048, "num_predict": 380},
                },
                timeout=90,
            )
            resp.raise_for_status()
            parsed = json.loads(resp.json().get("message", {}).get("content") or "{}")
            if parsed.get("summary"):
                ext = parsed.get("extractedInfo")
                act = parsed.get("nextActions")
                return {
                    "summary": str(parsed["summary"]).strip(),
                    "extractedInfo": "\n".join(f"• {x}" for x in ext)
                    if isinstance(ext, list)
                    else str(ext or "• Chưa ghi nhận thông tin liên hệ cụ thể").strip(),
                    "nextActions": "\n".join(f"{i+1}. {x}" for i, x in enumerate(act))
                    if isinstance(act, list)
                    else str(act or "1. Theo dõi thêm phản hồi của khách hàng").strip(),
                    "model": GENERATION_MODEL,
                    "updatedAt": now_iso(),
                }
        except Exception:
            pass

    user_turns = [m for m in messages if m["role"] == "user"]
    last_q = user_turns[-1]["content"][:140] if user_turns else ""
    return {
        "summary": f"Khách hàng trao đổi {len(user_turns)} lượt tin nhắn. Nội dung gần nhất: \"{last_q}\".",
        "extractedInfo": f"• Liên hệ đã lưu: {lead['phone']} (Mã phiếu {lead['ticket_code']})"
        if lead
        else "• Liên hệ: Khách chưa để lại SĐT",
        "nextActions": "1. Kiểm tra nội dung tư vấn của AI\n2. Liên hệ hỗ trợ khách hàng nếu cần thiết",
        "model": "extractive-fallback",
        "updatedAt": now_iso(),
    }

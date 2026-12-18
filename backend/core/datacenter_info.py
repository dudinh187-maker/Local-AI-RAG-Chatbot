from __future__ import annotations

import json
import logging
import re
from datetime import datetime, timezone

from backend.database.connection import detect_pgvector_column, get_connection, register_pgvector
from backend.nlp.text_normalizer import strip_vietnamese_tones

logger = logging.getLogger(__name__)

DATACENTER_DOC_FILENAME = "datacenter_nodes_168winwin.txt"

DATACENTER_NODES: list[dict] = [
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

_DOMESTIC_LOCATION_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"\b(ha\s*noi|hn|mien\s*bac|bac\s*tu\s*liem|hoang\s*mai|nam\s*thang\s*long|phap\s*van)\b"), "Hà Nội"),
    (re.compile(r"\b(tp\.?\s*hcm|tphcm|ho\s*chi\s*minh|sai\s*gon|tan\s*thuan|quan\s*7)\b"), "TP. Hồ Chí Minh"),
    (re.compile(r"\b(binh\s*duong|di\s*an|song\s*than)\b"), "Bình Dương"),
    (re.compile(r"\b(mien\s*nam)\b"), "TP. Hồ Chí Minh / Bình Dương"),
    (re.compile(r"\b(viet\s*nam|trong\s*nuoc)\b"), "Việt Nam"),
)

_SG_HCM_RE = re.compile(r"\bsg\b")
_SG_INTL_CONTEXT_RE = re.compile(
    r"\b(singapore|sing|quoc\s*te|nuoc\s*ngoai|hoa\s*ky|america|usa|us|nhat\s*ban|japan|tokyo|"
    r"han\s*quoc|korea|hong\s*kong|hk|chau\s+au|europe|uk|london|germany|frankfurt|thi\s+truong)\b"
)
_SG_INTL_RAW_RE = re.compile(r"\b(mỹ|nhật|đức|pháp|anh|úc)\b")

_DC_LOCATION_QUERY_RE = re.compile(
    r"\b("
    r"dat\s*(?:may\s*chu\s*)?o\s*dau|may\s*chu\s*dat\s*o\s*dau|"
    r"trung\s*tam\s*du\s*lieu|datacenter|data\s*center|dia\s*chi\s*(?:dat|may\s*chu|datacenter)|"
    r"khu\s*vuc\s*(?:dat|may\s*chu|nao)|o\s*(?:ha\s*noi|tphcm|tp\s*hcm|ho\s*chi\s*minh|sai\s*gon|binh\s*duong|mien\s*bac|mien\s*nam)|"
    r"nam\s*thang\s*long|tan\s*thuan|phap\s*van|song\s*than|han-dc0\d|sgn-dc0\d"
    r")\b"
)


def extract_preferred_location(text: str | None) -> str | None:
    if not text:
        return None
    raw_lower = text.lower()
    norm = strip_vietnamese_tones(text).lower()
    norm = re.sub(r"[^\w\s.+/-]", " ", norm)
    norm = re.sub(r"\s+", " ", norm).strip()
    for pat, label in _DOMESTIC_LOCATION_PATTERNS:
        if pat.search(norm):
            return label
    if _SG_HCM_RE.search(norm) and not _SG_INTL_CONTEXT_RE.search(norm) and not _SG_INTL_RAW_RE.search(raw_lower):
        return "TP. Hồ Chí Minh"
    return None


def is_datacenter_location_query(text: str | None, active_service: str = "chưa xác định") -> bool:
    if not text:
        return False
    norm = strip_vietnamese_tones(text).lower()
    norm = re.sub(r"[^\w\s.+/-]", " ", norm)
    norm = re.sub(r"\s+", " ", norm).strip()
    if _DC_LOCATION_QUERY_RE.search(norm):
        return True
    loc = extract_preferred_location(norm)
    if loc and (
        active_service in ("Colocation", "Cloud Server", "Cloud VPS")
        or any(k in norm for k in ("may chu", "server", "colo", "cho dat", "rack", "vps", "cloud"))
    ):
        return True
    return False


def format_datacenter_knowledge(preferred_location: str | None = None) -> str:
    loc_norm = strip_vietnamese_tones(preferred_location or "").lower()
    ordered = list(DATACENTER_NODES)
    if loc_norm and loc_norm != "viet nam":
        ordered.sort(
            key=lambda n: 0
            if loc_norm in strip_vietnamese_tones(f"{n['city']} {n['address']}").lower()
            else 1
        )
    lines = ["Hệ thống máy chủ và chỗ đặt (Colocation) 168winwin vận hành tại 4 Trung tâm dữ liệu (Datacenter) Tier 3 tại Việt Nam:"]
    for n in ordered:
        lines.append(
            f"- {n['code']} ({n['operator']} · {n['city']}): {n['address']} | "
            f"{n['standard']}, {n['power']}, nhiệt độ {n['climate']}, chữa cháy {n['fireSystem']}, Uptime {n['uptime']}."
        )
    return "\n".join(lines)


def build_datacenter_rag_source(
    query: str | None,
    preferred_location: str | None = None,
    active_service: str = "chưa xác định",
) -> dict | None:
    if not is_datacenter_location_query(query, active_service=active_service):
        return None
    q_loc = extract_preferred_location(query) or (
        preferred_location if preferred_location and preferred_location != "chưa xác định" else None
    )
    return {
        "chunk_id": -101,
        "file_name": DATACENTER_DOC_FILENAME,
        "chunk_index": 1,
        "source_page": 2,
        "text": format_datacenter_knowledge(preferred_location=q_loc),
        "similarity": 0.99,
    }


def sync_datacenter_rag_document() -> dict:
    """Idempotently sync 4 DATACENTER_NODES addresses into rag_documents & rag_chunks."""
    content = format_datacenter_knowledge()
    try:
        with get_connection() as conn:
            has_pgvector = detect_pgvector_column(conn)
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT document_id FROM rag_documents WHERE file_name = %s ORDER BY document_id DESC LIMIT 1;",
                    (DATACENTER_DOC_FILENAME,),
                )
                row = cur.fetchone()
                if row:
                    doc_id = int(row[0])
                    cur.execute(
                        "SELECT chunk_content FROM rag_chunks WHERE document_id = %s ORDER BY chunk_index ASC LIMIT 1;",
                        (doc_id,),
                    )
                    existing_chunk = cur.fetchone()
                    if existing_chunk and existing_chunk[0] == content:
                        return {"synced": False, "documentId": doc_id, "reason": "up_to_date"}

        vec = None
        try:
            from backend.rag.embedding import create_embedding

            emb = create_embedding(content)
            if isinstance(emb, list) and len(emb) == 1024:
                vec = emb
        except Exception as exc:
            logger.debug("BGE-M3 unavailable during datacenter RAG sync (%s)", type(exc).__name__)

        now_ts = datetime.now(timezone.utc).isoformat()
        with get_connection() as conn:
            if has_pgvector and vec is not None:
                from pgvector import Vector

                register_pgvector(conn)

            with conn.cursor() as cur:
                cur.execute(
                    "SELECT document_id FROM rag_documents WHERE file_name = %s ORDER BY document_id DESC LIMIT 1;",
                    (DATACENTER_DOC_FILENAME,),
                )
                row = cur.fetchone()
                if row:
                    doc_id = int(row[0])
                    cur.execute(
                        "UPDATE rag_documents SET status = 'approved', uploaded_at = %s WHERE document_id = %s;",
                        (now_ts, doc_id),
                    )
                    cur.execute("DELETE FROM rag_chunks WHERE document_id = %s;", (doc_id,))
                else:
                    cur.execute(
                        """
                        INSERT INTO rag_documents (uploaded_by, file_name, file_path, status, uploaded_at)
                        VALUES (NULL, %s, %s, 'approved', %s)
                        RETURNING document_id;
                        """,
                        (DATACENTER_DOC_FILENAME, f"system/{DATACENTER_DOC_FILENAME}", now_ts),
                    )
                    doc_id = int(cur.fetchone()[0])

                if has_pgvector:
                    from pgvector import Vector

                    cur.execute(
                        """
                        INSERT INTO rag_chunks (document_id, chunk_index, chunk_content, source_page, embedding)
                        VALUES (%s, 1, %s, 2, %s);
                        """,
                        (doc_id, content, Vector(vec) if vec is not None else None),
                    )
                else:
                    cur.execute(
                        """
                        INSERT INTO rag_chunks (document_id, chunk_index, chunk_content, source_page, embedding_json)
                        VALUES (%s, 1, %s, 2, %s::jsonb);
                        """,
                        (doc_id, content, json.dumps(vec) if vec is not None else None),
                    )
            conn.commit()
            return {"synced": True, "documentId": doc_id, "hasVector": vec is not None}
    except Exception as exc:
        logger.debug("sync_datacenter_rag_document skipped (%s)", type(exc).__name__)
        return {"synced": False, "error": type(exc).__name__}

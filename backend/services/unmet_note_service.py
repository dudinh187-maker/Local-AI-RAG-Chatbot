from __future__ import annotations

import logging
import re
from datetime import datetime, timezone

from psycopg.rows import dict_row

from backend.database.connection import get_connection
from backend.database.migrations import ensure_schema_extensions
from backend.nlp.text_normalizer import strip_vietnamese_tones

logger = logging.getLogger(__name__)

_FOREIGN_REGION_RULES: tuple[tuple[re.Pattern[str] | None, re.Pattern[str] | None, str], ...] = (
    (None, re.compile(r"\b(singapore|sing)\b"), "Singapore"),
    (
        re.compile(r"\b(mỹ|hoa\s+kỳ)\b"),
        re.compile(r"\b(usa|us|america|new\s+york|california|los\s+angeles|silicon\s+valley|(?:o|tai|ben|nuoc|thi\s+truong|khach\s+hang)\s+my)\b"),
        "Mỹ (US)",
    ),
    (
        re.compile(r"\b(nhật\s+bản|nước\s+nhật|ở\s+nhật|tại\s+nhật|bên\s+nhật|thị\s+trường\s+nhật|khách\s+hàng\s+nhật)\b"),
        re.compile(r"\b(nhat\s+ban|japan|tokyo|osaka|(?:o|tai|ben|nuoc|thi\s+truong|khach\s+hang)\s+nhat)\b"),
        "Nhật Bản",
    ),
    (None, re.compile(r"\b(han\s+quoc|korea|seoul)\b"), "Hàn Quốc"),
    (None, re.compile(r"\b(hong\s*kong|hongkong|(?:o|tai|ben|thi\s+truong|node|dc|datacenter|server|vps)\s+hk)\b"), "Hong Kong"),
    (
        re.compile(r"\b(nước\s+anh|ở\s+anh|tại\s+anh|bên\s+anh|thị\s+trường\s+anh|nước\s+đức|ở\s+đức|tại\s+đức|nước\s+pháp|ở\s+pháp|tại\s+pháp)\b"),
        re.compile(r"\b(chau\s+au|europe|eu|germany|frankfurt|uk|london|ha\s+lan|amsterdam|paris|france)\b"),
        "Châu Âu",
    ),
    (
        re.compile(r"\b(nước\s+úc|ở\s+úc|tại\s+úc|bên\s+úc)\b"),
        re.compile(r"\b(australia|sydney)\b"),
        "Úc",
    ),
    (None, re.compile(r"\b(dai\s+loan|taiwan|thai\s+lan|thailand|indonesia|malaysia)\b"), "Khu vực Đông Nam Á / Châu Á khác"),
    (None, re.compile(r"\b(?:vps|may\s+chu|server|colocation)\s+(?:o|tai|ben)?\s*nuoc\s+ngoai\b|\b(?:o|tai|ben)\s+nuoc\s+ngoai\b"), "Nước ngoài / Quốc tế"),
)

_INFRA_CUE_RE = re.compile(
    r"\b(may chu|server|vps|colocation|cho dat|dat may chu|datacenter|trung tam du lieu|cloud)\b"
)
_VPS_SINGAPORE_ALLOW_RE = re.compile(r"\b(?:cloud\s*vps|vps\s*global|vps|may\s+chu\s+ao)\b")
_NON_VPS_SINGAPORE_RE = re.compile(
    r"\b(?:colocation|colo|cho\s+dat|dat\s+may\s+chu|tu\s+rack|dedicated|may\s+chu\s+vat\s+ly)\b"
)

_UNSUPPORTED_SERVICE_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"\b(shared\s*hosting|web\s*hosting|cpanel\s*hosting|hosting\s+gia\s+re)\b"), "Shared Hosting / cPanel Hosting"),
    (
        re.compile(
            r"\b(?:"
            r"(?:co\s+(?:ban|cung\s+cap|ho\s+tro|cho\s+thue|dich\s+vu)|muon\s+(?:mua|dang\s+ky|gia\s+han)|gia\s+(?:ban|mua|gia\s+han))\s+(?:ten\s+mien|domain)"
            r"|(?:mua|dang\s+ky|gia\s+han)\s+(?:ten\s+mien|domain)\s+(?:ben\s+ban|o\s+day|168winwin)"
            r")\b"
        ),
        "Đăng ký tên miền (Domain)",
    ),
    (
        re.compile(
            r"\b(?:"
            r"(?:co\s+(?:ban|cung\s+cap|ho\s+tro|cho\s+thue|dich\s+vu)|muon\s+(?:mua|thue|dang\s+ky))\s+(?:managed\s+kubernetes|k8s\s+managed|cloudflare\s+enterprise)"
            r"|managed\s+kubernetes|k8s\s+managed|cloudflare\s+enterprise"
            r")\b"
        ),
        "Managed Kubernetes / Cloudflare Enterprise",
    ),
)

_AUDIENCE_ONLY_RE = re.compile(
    r"\b(phuc\s+vu\s+khach\s+hang|khach\s+hang\s+den\s+tu|nguoi\s+dung\s+(?:o|tai|tu))\b"
)
_TECH_CONSULTATION_REGION_RE = re.compile(
    r"\b("
    r"(?:o|tai)\s+\S+(?:\s+\S+)?\s+hay\s+(?:my|singapore|nhat|chau\s+au)|"
    r"hay\s+(?:my|singapore|chau\s+au)|"
    r"co\s+phu\s+hop|phu\s+hop\s+voi|"
    r"nen\s+chon\s+(?:vps|server|may\s+chu)\s+o\s+dau|"
    r"nen\s+dat\s+(?:vps|server|may\s+chu)\s+o\s+dau|"
    r"neu\s+su\s+dung\s+cdn|"
    r"broker.{0,30}(?:london|my|singapore|nhat|tokyo)|"
    r"ben\s+ban\s+co\s+(?:vps|server|may\s+chu)\s+o\s+nuoc\s+ngoai\s+khong"
    r")\b"
)
_TECH_CONSULTATION_REGION_RAW_RE = re.compile(
    r"\bhay\s+(?:nhật(?:\s+bản)?|mỹ|châu\s+âu)\b"
)
_EDUCATIONAL_CONCEPT_RE = re.compile(
    r"\b(la\s+gi|khac\s+gi|khac\s+nhau|so\s+sanh|phan\s+biet|uu\s+nhuoc\s+diem|nguyen\s+ly|nen\s+(?:dung|chon)\s+.+\s+hay\s+)\b"
)
_PURCHASE_OR_AVAILABILITY_CUE_RE = re.compile(
    r"\b(ben\s+ban\s+co|co\s+ban|co\s+cung\s+cap|co\s+cho\s+thue|muon\s+(?:thue|mua|dung|dang\s+ky)|can\s+(?:thue|mua)|bang\s+gia|gia\s+re|thi\s+sao)\b"
)


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def detect_unmet_request(
    message: str,
    service_interest: str = "chưa xác định",
    active_service: str = "chưa xác định",
    effective_query: str | None = None,
) -> dict | None:
    """
    Detect when a customer requests an IT service or datacenter region that 168winwin
    does not currently offer (e.g., Colocation/Server in Singapore, US, Japan, or unsupported IT products).
    Returns structured info dict or None.
    `should_short_circuit=False` means record the note silently and let AI continue technical consultation.
    """
    raw_lower = (message or "").lower()
    norm = strip_vietnamese_tones((message or "")).lower()
    norm = re.sub(r"[^\w\s.+/-]", " ", norm)
    norm = re.sub(r"\s+", " ", norm).strip()
    if not norm:
        return None

    eff_norm = strip_vietnamese_tones((effective_query or "")).lower()
    eff_norm = re.sub(r"[^\w\s.+/-]", " ", eff_norm)
    eff_norm = re.sub(r"\s+", " ", eff_norm).strip()

    effective_svc = (
        service_interest
        if service_interest and service_interest != "chưa xác định"
        else active_service
    )
    has_infra_context = (
        bool(_INFRA_CUE_RE.search(norm))
        or bool(eff_norm and _INFRA_CUE_RE.search(eff_norm))
        or (bool(effective_svc) and effective_svc != "chưa xác định")
    )

    # 1. Foreign datacenter / region request paired with server/colocation/VPS intent
    is_tech_consult_region = bool(_TECH_CONSULTATION_REGION_RE.search(norm)) or bool(_TECH_CONSULTATION_REGION_RAW_RE.search(raw_lower))
    is_audience_only = bool(_AUDIENCE_ONLY_RE.search(norm)) and not is_tech_consult_region
    if not is_audience_only:
        is_explicit_non_vps_sg = (
            bool(_NON_VPS_SINGAPORE_RE.search(norm))
            or bool(eff_norm and _NON_VPS_SINGAPORE_RE.search(eff_norm))
            or (effective_svc in ("Colocation", "Dedicated Server", "Email Server"))
        )
        is_vps_singapore_allowed = (
            bool(_VPS_SINGAPORE_ALLOW_RE.search(norm))
            or bool(eff_norm and _VPS_SINGAPORE_ALLOW_RE.search(eff_norm))
            or (effective_svc in ("Cloud VPS", "Cloud VPS Global", "VPS Global"))
        ) and not is_explicit_non_vps_sg
        for raw_pat, norm_pat, region_label in _FOREIGN_REGION_RULES:
            matched_raw = bool(raw_pat and raw_pat.search(raw_lower))
            matched_norm = bool(norm_pat and norm_pat.search(norm))
            if (matched_raw or matched_norm) and has_infra_context:
                if region_label == "Singapore" and is_vps_singapore_allowed:
                    continue
                svc = effective_svc if effective_svc and effective_svc != "chưa xác định" else "Colocation / Thuê máy chủ"
                return {
                    "type": "unsupported_region",
                    "requested_service": svc,
                    "requested_region": region_label,
                    "should_short_circuit": not is_tech_consult_region,
                    "note": f"Khách hỏi {svc} tại khu vực {region_label} (chưa hỗ trợ {svc} trực tiếp tại {region_label}).",
                }

    # 2. Unsupported IT product outside the 4 core categories (only when asking to buy/use as 168winwin service)
    # BST-02: Do NOT short-circuit pure educational/comparison questions (e.g., "VPS là gì và khác gì với Shared Hosting?")
    is_educational_concept = bool(_EDUCATIONAL_CONCEPT_RE.search(norm)) and not bool(
        _PURCHASE_OR_AVAILABILITY_CUE_RE.search(norm)
    )
    if not is_tech_consult_region and not is_educational_concept:
        for pat, svc_label in _UNSUPPORTED_SERVICE_PATTERNS:
            if pat.search(norm):
                return {
                    "type": "unsupported_service",
                    "requested_service": svc_label,
                    "requested_region": "Việt Nam / Chưa xác định",
                    "should_short_circuit": True,
                    "note": f"Khách hỏi dịch vụ chưa có trong danh mục chuẩn: {svc_label}.",
                }

    return None


def build_unmet_service_reply(unmet_info: dict) -> str:
    """Build a polite, accurate Vietnamese reply acknowledging the gap and noting it for the team."""
    req_service = unmet_info.get("requested_service") or "dịch vụ bạn quan tâm"
    req_region = unmet_info.get("requested_region") or ""
    if unmet_info.get("type") == "unsupported_region":
        if req_region == "Singapore":
            return (
                f"Hiện tại 168winwin chưa cung cấp dịch vụ {req_service} trực tiếp tại {req_region} "
                f"(hiện {req_service} triển khai tại các trung tâm dữ liệu trong nước ở Việt Nam; đối với khu vực Singapore, 168winwin hiện có dịch vụ Cloud VPS Global). "
                f"Tôi đã **lưu lại ghi chú nhu cầu ({req_service} - {req_region})** gửi bộ phận kinh doanh & kỹ thuật. "
                "Nếu bạn muốn tham khảo Cloud VPS Global tại Singapore, giải pháp tương đương tại Việt Nam, hoặc để lại SĐT/email để kỹ sư tư vấn chi tiết, bạn cứ nhắn cho tôi nhé."
            )
        return (
            f"Hiện tại 168winwin chưa cung cấp hạ tầng {req_service} trực tiếp tại {req_region} "
            "(hạ tầng chính hiện triển khai tại các trung tâm dữ liệu ở Việt Nam và Cloud VPS Global tại Singapore). "
            f"Tôi đã **lưu lại ghi chú nhu cầu ({req_service} - {req_region})** gửi bộ phận kinh doanh & kỹ thuật. "
            "Nếu bạn muốn tham khảo giải pháp tương đương tại Việt Nam, Cloud VPS Global tại Singapore hoặc để lại SĐT/email để kỹ sư tư vấn phương án kết nối quốc tế, bạn cứ nhắn cho tôi nhé."
        )
    return (
        f"Hiện tại 168winwin chưa có gói **{req_service}** niêm yết trong hệ thống "
        "(danh mục chính gồm Cloud Server, Cloud VPS / VPS Global Singapore, Cloud GPU / GPU Server, CDN, Email Server và Colocation). "
        f"Tôi đã **lưu lại ghi chú nhu cầu ({req_service})** để đội ngũ kinh doanh tổng hợp. "
        "Bạn có muốn tìm hiểu các gói dịch vụ hiện có hoặc để lại SĐT để được tư vấn thêm không?"
    )


def record_unmet_service_note(
    session_id: str | None,
    customer_query: str,
    requested_service: str,
    requested_region: str,
    note: str,
) -> dict:
    """Persist an unmet customer service/region request into PostgreSQL `unmet_service_notes`."""
    created_at = _now_iso()
    record = {
        "noteId": None,
        "sessionId": session_id,
        "customerQuery": (customer_query or "")[:500],
        "requestedService": requested_service or "chưa xác định",
        "requestedRegion": requested_region or "chưa xác định",
        "note": note,
        "status": "new",
        "createdAt": created_at,
        "persisted": False,
    }
    try:
        ensure_schema_extensions()
        with get_connection() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    INSERT INTO unmet_service_notes (
                        session_id, customer_query, requested_service, requested_region, note, status, created_at
                    ) VALUES (%s, %s, %s, %s, %s, 'new', %s)
                    RETURNING note_id;
                    """,
                    (
                        session_id,
                        record["customerQuery"],
                        record["requestedService"],
                        record["requestedRegion"],
                        record["note"],
                        created_at,
                    ),
                )
                row = cur.fetchone()
                if row:
                    record["noteId"] = int(row[0])
                    record["persisted"] = True
            conn.commit()
    except Exception as exc:
        logger.warning("Failed to record unmet_service_note (%s)", type(exc).__name__)
    return record


def list_unmet_service_notes(limit: int = 100) -> list[dict]:
    """List recent unmet service notes for admin review."""
    try:
        ensure_schema_extensions()
        with get_connection() as conn:
            with conn.cursor(row_factory=dict_row) as cur:
                cur.execute(
                    """
                    SELECT note_id, session_id, customer_query, requested_service, requested_region, note, status, created_at
                    FROM unmet_service_notes
                    ORDER BY note_id DESC
                    LIMIT %s;
                    """,
                    (max(1, min(int(limit), 500)),),
                )
                rows = cur.fetchall() or []
        return [
            {
                "noteId": int(r["note_id"]),
                "sessionId": r.get("session_id"),
                "customerQuery": r.get("customer_query"),
                "requestedService": r.get("requested_service"),
                "requestedRegion": r.get("requested_region"),
                "note": r.get("note"),
                "status": r.get("status"),
                "createdAt": r["created_at"].isoformat() if hasattr(r.get("created_at"), "isoformat") else str(r.get("created_at") or ""),
            }
            for r in rows
        ]
    except Exception as exc:
        logger.warning("Failed to list unmet_service_notes (%s)", type(exc).__name__)
        return []

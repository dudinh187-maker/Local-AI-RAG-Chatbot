from __future__ import annotations

import logging
import re
import threading
import uuid
from collections import OrderedDict
from datetime import datetime, timezone
from typing import TYPE_CHECKING, Any

from psycopg.rows import dict_row

from backend.database.connection import get_connection
from backend.nlp.entity_extractor import UNKNOWN_VALUE
from backend.nlp.text_normalizer import strip_vietnamese_tones
from backend.services.sql_service import format_vnd, get_all_service_plans

if TYPE_CHECKING:
    from backend.core.context_manager import CustomerContext

logger = logging.getLogger(__name__)

_MEM_FACTS_LOCK = threading.Lock()
_MEM_FACTS: OrderedDict[str, list[dict[str, Any]]] = OrderedDict()
_MEM_FACTS_MAX_SESSIONS = 4096

_WORKLOAD_USERS_RE = re.compile(
    r"(?:khoang|tam|gan|toi\s+da|hon|duoi|tu|~)?\s*(\d{1,6})\s*(?:nguoi\s*dung(?:\s+dong\s+thoi)?|user(?:s)?|ccu|luot\s+truy\s+cap(?:\s+cung\s+luc)?)\b"
)
_BOUNDARY_CHARS = ("\n", ". ", "! ", "? ", "; ", ": ")
_STRONG_BOUNDARY_CHARS = ("\n", ". ", "! ", "? ")
_WEAK_BOUNDARY_CHARS = ("; ", ": ")
_PRICE_VND_RE = re.compile(
    r"(\d{1,3}(?:[.,]\d{3})+|\d+(?:[.,]\d+)?\s*(?:k|nghin|ngan|tr|trieu))\s*(?:₫|đ|vnd|dong)?(?:/thang)?\b",
    re.IGNORECASE,
)


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _parse_amount_to_vnd(raw: str) -> int | None:
    s = strip_vietnamese_tones(raw or "").lower().strip()
    if not s:
        return None
    m_unit = re.fullmatch(r"(\d+(?:[.,]\d+)?)\s*(k|nghin|ngan|tr|trieu)", s)
    if m_unit:
        num = float(m_unit.group(1).replace(",", "."))
        unit = m_unit.group(2)
        mult = 1_000_000 if unit in ("tr", "trieu") else 1_000
        val = int(round(num * mult))
        return val if val >= 500 else None
    digits = re.sub(r"[.,\s]", "", s)
    if digits.isdigit():
        val = int(digits)
        return val if val >= 1000 else None
    return None


def truncate_on_boundary(text: str, max_chars: int) -> str:
    """Truncate text at a clean line or sentence boundary so output is never cut mid-word/number."""
    cleaned = (text or "").strip()
    if max_chars <= 0 or not cleaned:
        return ""
    if len(cleaned) <= max_chars:
        return cleaned

    window = cleaned[:max_chars]
    min_pos = max(24, int(max_chars * 0.35))
    best_pos = -1
    for sep in _STRONG_BOUNDARY_CHARS:
        pos = window.rfind(sep)
        if pos >= min_pos:
            cand = pos + (1 if sep.strip() in (".", "!", "?") else 0)
            if cand > best_pos:
                best_pos = cand
    if best_pos < 0:
        for sep in _WEAK_BOUNDARY_CHARS:
            pos = window.rfind(sep)
            if pos >= min_pos and pos > best_pos:
                best_pos = pos
    if best_pos > 0:
        return window[:best_pos].rstrip(" ,;:-")

    # Fallback: cut at last whitespace without splitting a number or word
    ws = window.rfind(" ")
    if ws >= 16:
        return window[:ws].rstrip(" ,;:-")
    return window.rstrip()


def _make_fact(
    session_id: str,
    fence_message_id: int,
    fact_type: str,
    fact_key: str,
    fact_value: str,
    numeric_value: float | int | None = None,
    source_message_id: int = 0,
    verified_by: str = "extractor",
) -> dict[str, Any]:
    return {
        "session_id": session_id,
        "fence_message_id": int(fence_message_id or 0),
        "fact_type": str(fact_type),
        "fact_key": str(fact_key),
        "fact_value": str(fact_value).strip(),
        "numeric_value": float(numeric_value) if numeric_value is not None else None,
        "source_message_id": int(source_message_id or 0),
        "verified_by": verified_by,
        "is_active": True,
        "updated_at": _now_iso(),
    }


def extract_grounded_facts_from_turn(
    user_message: str,
    ctx: CustomerContext,
    message_id: int = 0,
) -> list[dict[str, Any]]:
    """Extract grounded, verifiable customer facts from the current turn + CustomerContext."""
    if getattr(ctx, "is_recall_query_this_turn", False) or getattr(ctx, "cross_customer_probe_detected", False):
        return []

    sid = str(getattr(ctx, "session_id", "") or "")
    fence_id = int(getattr(ctx, "context_fence_message_id", 0) or 0)
    norm_msg = strip_vietnamese_tones(user_message or "").lower()
    facts: list[dict[str, Any]] = []

    if ctx.active_service and ctx.active_service != UNKNOWN_VALUE:
        facts.append(_make_fact(sid, fence_id, "service", "active", ctx.active_service, source_message_id=message_id))
    for svc in ctx.interested_services or []:
        if svc and svc != UNKNOWN_VALUE:
            facts.append(_make_fact(sid, fence_id, "service", f"interested:{svc}", svc, source_message_id=message_id))

    if ctx.budget_vnd is not None or (ctx.budget_text and ctx.budget_text != UNKNOWN_VALUE):
        bval = ctx.budget_text if ctx.budget_text != UNKNOWN_VALUE else f"{format_vnd(ctx.budget_vnd)} ₫/tháng"
        facts.append(
            _make_fact(
                sid,
                fence_id,
                "budget",
                "active",
                bval,
                numeric_value=ctx.budget_vnd,
                source_message_id=message_id,
            )
        )
    elif ctx.global_budget_vnd is not None or (ctx.global_budget_text and ctx.global_budget_text != UNKNOWN_VALUE):
        bval = ctx.global_budget_text if ctx.global_budget_text != UNKNOWN_VALUE else f"{format_vnd(ctx.global_budget_vnd)} ₫/tháng"
        facts.append(
            _make_fact(
                sid,
                fence_id,
                "budget",
                "global",
                bval,
                numeric_value=ctx.global_budget_vnd,
                source_message_id=message_id,
            )
        )

    if ctx.preferred_location and ctx.preferred_location != UNKNOWN_VALUE:
        facts.append(_make_fact(sid, fence_id, "location", "preferred", ctx.preferred_location, source_message_id=message_id))

    for k, v in (ctx.technical_requirements or {}).items():
        if v and v != UNKNOWN_VALUE:
            ftype = "use_case" if k == "use_case" else "hardware"
            num_val: float | None = None
            m_num = re.search(r"(\d+(?:[.,]\d+)?)", str(v))
            if m_num and k in ("cpu", "ram", "ssd", "bandwidth"):
                try:
                    num_val = float(m_num.group(1).replace(",", "."))
                except ValueError:
                    num_val = None
            facts.append(_make_fact(sid, fence_id, ftype, k, str(v), numeric_value=num_val, source_message_id=message_id))

    # Extract explicit workload (e.g., "WordPress khoảng 300 người dùng đồng thời")
    m_wl = _WORKLOAD_USERS_RE.search(norm_msg)
    if m_wl:
        users = int(m_wl.group(1))
        if users > 0:
            facts.append(
                _make_fact(
                    sid,
                    fence_id,
                    "workload",
                    "concurrent_users",
                    f"{users} người dùng đồng thời",
                    numeric_value=users,
                    source_message_id=message_id,
                    verified_by="regex_workload",
                )
            )
    if re.search(r"\b(wordpress|woocommerce|magento|shopify|web\s+ban\s+hang|website\s+ban\s+hang|blog|erp|crm)\b", norm_msg):
        m_app = re.search(r"\b(wordpress|woocommerce|magento|shopify|website\s+ban\s+hang|web\s+ban\s+hang|erp|crm)\b", norm_msg)
        if m_app:
            facts.append(
                _make_fact(
                    sid,
                    fence_id,
                    "workload",
                    "app",
                    m_app.group(1).title() if m_app.group(1) not in ("erp", "crm") else m_app.group(1).upper(),
                    source_message_id=message_id,
                    verified_by="regex_workload",
                )
            )

    for plan in ctx.rejected_plans or []:
        if plan:
            facts.append(_make_fact(sid, fence_id, "rejected_plan", plan, plan, source_message_id=message_id))

    for sc in ctx.soft_constraints or []:
        if sc:
            facts.append(_make_fact(sid, fence_id, "soft_constraint", sc, sc, source_message_id=message_id))

    for un in ctx.unmet_notes or []:
        if isinstance(un, dict):
            req_svc = str(un.get("requested_service") or un.get("service") or "").strip()
            req_reg = str(un.get("requested_region") or un.get("region") or "").strip()
            val = " / ".join(x for x in (req_svc, req_reg) if x and x != UNKNOWN_VALUE)
            if val:
                facts.append(_make_fact(sid, fence_id, "unmet_need", val, val, source_message_id=message_id))

    return facts


def _mem_upsert(session_id: str, fence_message_id: int, facts: list[dict[str, Any]]) -> list[dict[str, Any]]:
    with _MEM_FACTS_LOCK:
        bucket = list(_MEM_FACTS.get(session_id, []))
        index = {
            (int(f.get("fence_message_id") or 0), str(f.get("fact_type")), str(f.get("fact_key"))): i
            for i, f in enumerate(bucket)
        }
        for fact in facts:
            key = (int(fence_message_id or 0), str(fact["fact_type"]), str(fact["fact_key"]))
            item = dict(fact)
            item["session_id"] = session_id
            item["fence_message_id"] = int(fence_message_id or 0)
            item["is_active"] = True
            item["updated_at"] = _now_iso()
            if key in index:
                bucket[index[key]] = item
            else:
                index[key] = len(bucket)
                bucket.append(item)
        _MEM_FACTS[session_id] = bucket
        _MEM_FACTS.move_to_end(session_id)
        while len(_MEM_FACTS) > _MEM_FACTS_MAX_SESSIONS:
            _MEM_FACTS.popitem(last=False)
        return [dict(f) for f in bucket if f.get("is_active") and int(f.get("fence_message_id") or 0) == int(fence_message_id or 0)]


def upsert_memory_facts(session_id: str, fence_message_id: int, facts: list[dict[str, Any]]) -> list[dict[str, Any]]:
    if not session_id or not facts:
        return []
    mem_result = _mem_upsert(session_id, fence_message_id, facts)
    ts = _now_iso()
    try:
        with get_connection() as conn:
            with conn.cursor() as cur:
                for fact in facts:
                    cur.execute(
                        """
                        INSERT INTO memory_facts (
                            session_id, fence_message_id, fact_type, fact_key,
                            fact_value, numeric_value, source_message_id, verified_by,
                            is_active, created_at, updated_at
                        ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                        ON CONFLICT (session_id, fence_message_id, fact_type, fact_key)
                        DO UPDATE SET
                            fact_value = EXCLUDED.fact_value,
                            numeric_value = EXCLUDED.numeric_value,
                            source_message_id = EXCLUDED.source_message_id,
                            verified_by = EXCLUDED.verified_by,
                            is_active = TRUE,
                            updated_at = EXCLUDED.updated_at;
                        """,
                        (
                            session_id,
                            int(fence_message_id or 0),
                            str(fact["fact_type"]),
                            str(fact["fact_key"]),
                            str(fact["fact_value"]),
                            fact.get("numeric_value"),
                            int(fact.get("source_message_id") or 0),
                            str(fact.get("verified_by") or "extractor"),
                            True,
                            ts,
                            ts,
                        ),
                    )
            conn.commit()
    except Exception as exc:
        logger.debug("upsert_memory_facts using in-memory fallback (%s)", type(exc).__name__)
    return mem_result


def load_active_memory_facts(session_id: str, fence_message_id: int = 0) -> list[dict[str, Any]]:
    if not session_id:
        return []
    fid = int(fence_message_id or 0)
    try:
        with get_connection() as conn:
            with conn.cursor(row_factory=dict_row) as cur:
                cur.execute(
                    """
                    SELECT session_id, fence_message_id, fact_type, fact_key,
                           fact_value, numeric_value, source_message_id, verified_by,
                           is_active, updated_at
                    FROM memory_facts
                    WHERE session_id = %s AND fence_message_id = %s AND is_active = TRUE
                    ORDER BY fact_id ASC;
                    """,
                    (session_id, fid),
                )
                rows = list(cur.fetchall() or [])
                if rows:
                    return [dict(r) for r in rows]
    except Exception as exc:
        logger.debug("load_active_memory_facts fallback to memory (%s)", type(exc).__name__)

    with _MEM_FACTS_LOCK:
        bucket = _MEM_FACTS.get(session_id, [])
        return [
            dict(f)
            for f in bucket
            if f.get("is_active") and int(f.get("fence_message_id") or 0) == fid
        ]


def invalidate_memory_facts_before_fence(session_id: str, fence_message_id: int) -> None:
    if not session_id:
        return
    fid = int(fence_message_id or 0)
    with _MEM_FACTS_LOCK:
        bucket = _MEM_FACTS.get(session_id, [])
        for f in bucket:
            if int(f.get("fence_message_id") or 0) < fid:
                f["is_active"] = False
    try:
        with get_connection() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    UPDATE memory_facts
                    SET is_active = FALSE, updated_at = %s
                    WHERE session_id = %s AND fence_message_id < %s;
                    """,
                    (_now_iso(), session_id, fid),
                )
            conn.commit()
    except Exception as exc:
        logger.debug("invalidate_memory_facts_before_fence fallback (%s)", type(exc).__name__)


def deactivate_memory_fact(session_id: str, fence_message_id: int, fact_type: str, fact_key: str) -> None:
    if not session_id:
        return
    fid = int(fence_message_id or 0)
    with _MEM_FACTS_LOCK:
        for f in _MEM_FACTS.get(session_id, []):
            if (
                int(f.get("fence_message_id") or 0) == fid
                and str(f.get("fact_type")) == fact_type
                and str(f.get("fact_key")) == fact_key
            ):
                f["is_active"] = False
    try:
        with get_connection() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    UPDATE memory_facts
                    SET is_active = FALSE, updated_at = %s
                    WHERE session_id = %s AND fence_message_id = %s
                      AND fact_type = %s AND fact_key = %s;
                    """,
                    (_now_iso(), session_id, fid, fact_type, fact_key),
                )
            conn.commit()
    except Exception as exc:
        logger.debug("deactivate_memory_fact fallback (%s)", type(exc).__name__)


def verify_summary_against_grounded_facts(
    summary_text: str,
    facts: list[dict[str, Any]] | None = None,
    catalog_plans: list[dict[str, Any]] | None = None,
) -> tuple[bool, list[str], str]:
    """
    Verify LLM-generated summary lines against the real service catalog prices and grounded facts.
    Catches hallucinations like K10-3b (attributing VPS D's 549.000đ price to VPS B) and strips bad lines.
    """
    _ = facts
    text = (summary_text or "").strip()
    if not text:
        return True, [], ""

    plans = catalog_plans
    if plans is None:
        try:
            plans = get_all_service_plans()
        except Exception:
            plans = []

    plan_price_map: list[tuple[str, str, int]] = []
    for p in plans:
        name = str(p.get("plan_name") or "").strip()
        price = p.get("price_vnd")
        if name and price is not None:
            plan_price_map.append((strip_vietnamese_tones(name).lower(), name, int(price)))
    plan_price_map.sort(key=lambda item: -len(item[0]))

    violations: list[str] = []
    kept_lines: list[str] = []
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        line_norm = strip_vietnamese_tones(line).lower()
        # Check if a single plan name appears with a mismatched price on the same line/clause
        matched_plans = [
            (pn, orig_name, pv)
            for pn, orig_name, pv in plan_price_map
            if pn in line_norm and re.search(rf"(?<![a-z0-9]){re.escape(pn)}(?![a-z0-9])", line_norm)
        ]
        line_bad = False
        if len(matched_plans) == 1:
            _, orig_name, expected_price = matched_plans[0]
            for pm in _PRICE_VND_RE.finditer(line):
                mentioned_val = _parse_amount_to_vnd(pm.group(1))
                if mentioned_val is not None and mentioned_val != expected_price:
                    # Ignore if clearly referring to customer's budget (e.g., "ngân sách 600k")
                    prefix = line_norm[max(0, pm.start() - 28):pm.start()]
                    if re.search(r"\b(ngan\s+sach|budget|duoi|toi\s+da|tam\s+gia|chi\s+co)\b", prefix):
                        continue
                    violations.append(
                        f"price_mismatch:{orig_name}:{mentioned_val}!={expected_price}"
                    )
                    line_bad = True
                    break
        if not line_bad:
            kept_lines.append(raw_line.rstrip())

    sanitized = "\n".join(kept_lines).strip()
    return (len(violations) == 0), violations, sanitized


def format_grounded_facts_block(facts: list[dict[str, Any]]) -> str:
    """Format active grounded facts concisely for prompt injection & recall fast-path."""
    if not facts:
        return ""
    services: list[str] = []
    budget: str | None = None
    location: str | None = None
    workloads: list[str] = []
    hardware: list[str] = []
    rejected: list[str] = []
    tickets: list[str] = []

    for f in facts:
        if not f.get("is_active", True):
            continue
        ft = str(f.get("fact_type") or "")
        fk = str(f.get("fact_key") or "")
        fv = str(f.get("fact_value") or "").strip()
        if not fv:
            continue
        if ft == "service" and fv not in services:
            services.append(fv)
        elif ft == "budget":
            if fk == "active" or not budget:
                budget = fv
        elif ft == "location":
            location = fv
        elif ft in ("workload", "use_case") and fv not in workloads:
            workloads.append(fv)
        elif ft == "hardware" and fv not in hardware:
            hardware.append(f"{fk}={fv}")
        elif ft == "rejected_plan" and fv not in rejected:
            rejected.append(fv)
        elif ft == "ticket" and fv not in tickets:
            tickets.append(fv)

    lines: list[str] = []
    if services:
        lines.append(f"- Dịch vụ đã nêu: {', '.join(services)}")
    if workloads:
        lines.append(f"- Mục đích / Tải sử dụng: {', '.join(workloads)}")
    if budget:
        lines.append(f"- Ngân sách: {budget}")
    if location:
        lines.append(f"- Địa điểm: {location}")
    if hardware:
        lines.append(f"- Cấu hình: {', '.join(hardware)}")
    if rejected:
        lines.append(f"- Gói đã từ chối: {', '.join(rejected)}")
    if tickets:
        lines.append(f"- Mã phiếu: {', '.join(tickets)}")
    return "\n".join(lines)

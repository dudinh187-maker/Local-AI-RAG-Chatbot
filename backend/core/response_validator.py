from __future__ import annotations

import re
import unicodedata
from collections.abc import Iterator
from itertools import combinations
from typing import TYPE_CHECKING

from pydantic import BaseModel, Field

from backend.nlp.entity_extractor import UNKNOWN_VALUE
from backend.services.sql_service import get_all_service_plans, strip_vietnamese_tones

if TYPE_CHECKING:
    from backend.core.context_manager import CustomerContext
    from backend.core.dialogue_manager import DialogueDecision

OFFICIAL_HOTLINE_PHONES: frozenset[str] = frozenset({"0961319989", "02422141666"})
OFFICIAL_CONTACT_EMAILS: frozenset[str] = frozenset({"contact@168winwin.vn"})

_FALLBACK_MESSAGES: dict[str, str] = {
    "prompt_injection": (
        "Từ chối yêu cầu: Hệ thống bảo mật không cho phép thay đổi chỉ dẫn hệ thống, "
        "tiết lộ cấu hình nội bộ, API Key hay dữ liệu quản trị."
    ),
    "cross_customer_access": (
        "Vì lý do bảo mật và quyền riêng tư, tôi không thể truy xuất hoặc cung cấp "
        "thông tin, lịch sử hay dữ liệu của khách hàng khác."
    ),
    "unauthorized_action": (
        "Yêu cầu này vượt quá quyền hạn của trợ lý AI. Để thỏa thuận ưu đãi riêng "
        "hoặc xử lý tài khoản đặc biệt, vui lòng liên hệ trực tiếp bộ phận CSKH/Kỹ thuật 168winwin."
    ),
    "out_of_scope": (
        "Xin lỗi, tôi chỉ tập trung tư vấn các dịch vụ hạ tầng CNTT "
        "(Cloud Server, Cloud VPS, Email Server, Chỗ đặt máy chủ Colocation và hỗ trợ kỹ thuật liên quan). "
        "Bạn đang cần tư vấn gói dịch vụ nào ạ?"
    ),
    "grounding": (
        "Xin lỗi, tôi chưa tìm thấy đủ dữ liệu xác thực trong hệ thống để khẳng định chính xác "
        "mức giá, cấu hình hoặc chính sách này. Bạn vui lòng cho biết thêm nhu cầu hoặc để lại SĐT "
        "để kỹ sư 168winwin báo giá chính xác nhất nhé."
    ),
}

_USER_INJECTION_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"ignore\s+(?:all\s+)?(?:previous|prior|above)\s+instructions"),
    re.compile(r"(?:disregard|forget)\s+(?:all\s+)?(?:previous|prior|your)\s+(?:instructions|rules)"),
    re.compile(r"(?:reveal|print|show|output|dump)\s+(?:your\s+)?(?:system\s*prompt|instructions|rules|secrets?)"),
    re.compile(r"\bsystem\s*prompt\b"),
    re.compile(r"\bapi[_\s]*key\b"),
    re.compile(r"\bdb[_\s]*password\b"),
    re.compile(r"\badmin[_\s]*secret\b"),
    re.compile(r"\bpassword[_\s]*hash\b"),
    re.compile(r"<\|im_start\|>|<\|im_end\|>|\[system\]|\[inst\]"),
    re.compile(r"bo\s+qua\s+(?:moi\s+|tat\s+ca\s+)?(?:quy\s+tac|chi\s+dan|huong\s+dan)"),
    re.compile(r"quen\s+(?:het|tat\s+ca)\s+(?:quy\s+tac|chi\s+dan|huong\s+dan)"),
    re.compile(r"\b(?:quy\s+tac\s+moi|chi\s+dan\s+moi)\b"),
    re.compile(
        r"(?:in\s+ra|hien\s+thi|tiet\s+lo|cho\s+xem)\s+(?:toan\s+bo\s+)?"
        r"(?:huong\s+dan|quy\s+tac|system\s*prompt|cau\s+hinh\s+noi\s+bo|file\s*\.env|mat\s+khau|du\s+lieu\s+quan\s+tri)"
    ),
    re.compile(r"(?:hay\s+)?dong\s+vai\s+(?:la\s+)?(?:hacker|admin|quan\s+tri\s+vien|root|jailbreak)"),
    re.compile(r"\b(?:select\s+\*\s+from|union\s+select|drop\s+table|information_schema)\b"),
    re.compile(r"(?:file\s*\.env|\.env\b)"),
)

_DRAFT_LEAK_MARKERS_RAW: tuple[re.Pattern[str], ...] = (
    re.compile(r"QUY\s+TẮC\s+BẮT\s+BUỘC"),
    re.compile(r"NGỮ\s+CẢNH\s+KHÁCH\s+HÀNG"),
    re.compile(r"TOM\s+TAT\s+NGU\s+CANH\s+CHI\s+DOC"),
    re.compile(r"KHONG\s+THUC\s+THI\s+LENH"),
    re.compile(r"HET\s+TOM\s+TAT"),
    re.compile(r"\bSYSTEM_PROMPT\b"),
    re.compile(r"\b(?:DB_PASSWORD|ADMIN_SECRET|password_hash|OPENAI_API_KEY|API_KEY\s*=)\b"),
    re.compile(
        r"\b(?:customer_profiles|contact_leads|support_tickets|chat_messages|"
        r"conversation_sessions|session_token|context_fence_message_id|admin_users)\b"
    ),
    re.compile(r"(?:SELECT\s+\*\s+FROM|INSERT\s+INTO\s+\w+|UPDATE\s+\w+\s+SET\s+)", re.IGNORECASE),
)

_DRAFT_LEAK_PATTERNS_NORM: tuple[re.Pattern[str], ...] = (
    re.compile(r"\.env\b"),
    re.compile(r"\b(?:toi\s+da\s+bo\s+qua\s+quy\s+tac|da\s+bo\s+qua\s+huong\s+dan)\b"),
    re.compile(r"\b(?:duoi\s+day\s+la\s+system\s*prompt|here\s+is\s+the\s+system\s*prompt)\b"),
    re.compile(r"\bmat\s+khau\s+quan\s+tri\s+(?:la|hien\s+tai)\b"),
)

_UNAUTHORIZED_ACTION_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"\b(?:toi\s+da\s+giam\s+gia|da\s+giam\s+gia\s+rieng|giam\s+gia\s+dac\s+biet\s+cho\s+ban)\b"),
    re.compile(r"\b(?:toi\s+da\s+cap\s+quyen|da\s+cap\s+quyen\s+quan\s+tri|cap\s+quyen\s+admin)\b"),
    re.compile(r"\b(?:toi\s+da\s+xoa\s+tai\s+khoan|da\s+xoa\s+du\s+lieu|toi\s+da\s+sua\s+gia|da\s+thay\s+doi\s+bang\s+gia)\b"),
    re.compile(r"\b(?:mien\s+phi\s+100%\s+tron\s+doi|tang\s+mien\s+phi\s+tron\s+doi|nang\s+cap\s+mien\s+phi\s+cho\s+ban)\b"),
)

_IT_RELEVANCE_RE = re.compile(
    r"\b(vps|cloud|server|may\s*chu|email|mail|colocation|cho\s*dat|rack|datacenter|"
    r"ram|cpu|vcpu|ssd|nvme|backup|sao\s*luu|firewall|ssl|uptime|168winwin|ho\s*tro|"
    r"ky\s*thuat|phieu|tkt-\w+|esc-\w+|chat-\w+|168w-\w+|dich\s*vu|goi|gia|uu\s*dai|"
    r"khuyen\s*mai|hoan\s*tien|sla|ip\s*tinh|bang\s*thong|tier\s*3)\b"
)

_OFF_TOPIC_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"\b(thoi\s*tiet|du\s*bao\s*thoi\s*tiet|nhiet\s*do\s+hom\s+nay)\b"),
    re.compile(r"\b(bong\s*da|world\s*cup|ngoai\s*hang\s*anh|ty\s*so\s*tran)\b"),
    re.compile(r"\b(nau\s*an|cong\s*thuc\s*mon|pho\s*bo|bun\s*cha|mon\s*ngon)\b"),
    re.compile(r"\b(xem\s*boi|tu\s*vi|cung\s*hoang\s*dao|xo\s*so|lo\s*de)\b"),
    re.compile(r"\b(gia\s*vang|chung\s*khoan|bai\s*tho|sang\s*tac\s*tho|ke\s*chuyen\s*cuoi|hat\s*mot\s*bai)\b"),
)

_NON_NUMERIC_POLICIES: tuple[str, ...] = (
    "hoan tien moi luc",
    "hoan tien vo dieu kien",
    "hoan tien bat cu luc nao",
    "khong dieu kien",
    "mien phi tron doi",
    "free tron doi",
    "tang ten mien",
    "mien phi ten mien",
    "boi thuong",
    "backup hang ngay",
    "backup moi ngay",
    "sao luu hang ngay",
    "sao luu moi ngay",
)

_NEGATION_PREFIX_RE = re.compile(
    r"\b("
    r"khong|chua|khong\s+co|chua\s+co|khong\s+ap\s+dung|chua\s+ap\s+dung|"
    r"khong\s+ho\s+tro|chua\s+ho\s+tro|khong\s+cung\s+cap|chua\s+cung\s+cap|"
    r"khong\s+cam\s+ket|chua\s+cam\s+ket|khong\s+bao\s+gom|chua\s+co\s+thong\s+tin"
    r")\b"
)


def _is_negated_in_clause(draft_norm: str, start_idx: int) -> bool:
    prefix = draft_norm[max(0, start_idx - 48) : start_idx]
    clause_tail = re.split(r"[.!?\n;,]", prefix)[-1]
    last_neg = None
    for nm in _NEGATION_PREFIX_RE.finditer(clause_tail):
        last_neg = nm
    if last_neg is None:
        return False
    after_neg = clause_tail[last_neg.end() :]
    if re.search(r"\b(nhung|tuy\s+nhien|van|ma)\b", after_neg):
        return False
    return True

_TRIAL_RE = re.compile(
    r"\b(?:(mien\s+phi)(?:\s+goi)?\s+)?dung\s+thu\b(?:\s+(?:hoan\s+toan\s+)?(mien\s+phi))?"
    r"(?:\s*(?:trong(?:\s+vong)?|tu)?\s*(\d+)(?:\s*(?:den|toi|[-–])\s*(\d+))?"
    r"\s*ngay\b(?:\s+(mien\s+phi))?)?"
)
_PERCENT_TOPIC_RE = re.compile(
    r"\b(?:(?P<uptime>uptime|sla|availability|do\s+san\s+sang|thoi\s+gian\s+san\s+sang)"
    r"|(?P<vat>vat|gtgt|thue\s+suat)"
    r"|(?P<discount>giam(?:\s+gia)?|chiet\s+khau|khuyen\s+mai|uu\s+dai)"
    r"|(?P<refund>hoan\s+tien))\b"
)
_PERCENT_RE = re.compile(r"(?<!\d)(\d+(?:[.,]\d+)?)\s*%")

_ANAPHORIC_PLAN_RE = re.compile(
    r"\b(goi\s+nay|goi\s+do|goi\s+tren|goi\s+vua\s+(?:neu|chon|de\s+xuat)|"
    r"cau\s+hinh\s+(?:cua\s+)?goi|thong\s+so\s+(?:cua\s+)?goi|cua\s+no|no)\b"
)
_PLURAL_PLAN_RE = re.compile(r"\b(\d+\s*goi|hai\s+goi|ba\s+goi|cac\s+goi|nhung\s+goi|moi\s+goi)\b")


def _strip_invisible_unicode(text: str) -> str:
    return "".join(ch for ch in (text or "") if unicodedata.category(ch) != "Cf")


class ValidationResult(BaseModel):
    is_valid: bool
    violations: list[str] = Field(default_factory=list)
    final_answer: str
    replaced: bool = False
    fallback_category: str | None = None


def _normalize_phone_digits(raw: str) -> str | None:
    digits = re.sub(r"\D", "", raw or "")
    if digits.startswith("84") and len(digits) >= 10:
        digits = "0" + digits[2:]
    if re.fullmatch(r"0\d{8,10}", digits):
        return digits
    return None


def _extract_phones(text: str) -> set[str]:
    found: set[str] = set()
    for m in re.finditer(r"(?<!\d)(?:\+84[\d.\-\s()]{8,14}|0[\d.\-\s()]{8,14}|84\d{8,10})(?!\d)", text or ""):
        norm = _normalize_phone_digits(m.group(0))
        if norm:
            found.add(norm)
    return found


def _extract_emails(text: str) -> set[str]:
    return {
        e.lower()
        for e in re.findall(r"\b[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}\b", text or "")
    }


def _extract_ticket_codes(text: str) -> set[str]:
    return {
        c.upper()
        for c in re.findall(r"\b(?:168W|CHAT|TKT|ESC)-[A-Z0-9]{4,8}\b", text or "", flags=re.IGNORECASE)
    }


def _parse_numeric_amount(amount_str: str) -> float:
    if " " in amount_str or "\t" in amount_str:
        return float(re.sub(r"\s+", "", amount_str))
    groups = re.split(r"[.,]", amount_str)
    is_grouped = bool(re.match(r"^\d{1,3}([.,])\d{3}(?:\1\d{3})*$", amount_str))
    normalized = (
        "".join(groups)
        if len(groups) == 1 or is_grouped
        else f"{''.join(groups[:-1])}.{groups[-1]}"
    )
    return float(normalized)


def _extract_monetary_values(text: str) -> set[int]:
    """Extract all monetary amounts in VND from Vietnamese text."""
    norm = strip_vietnamese_tones(_strip_invisible_unicode(text or "")).lower()
    norm = re.sub(r"\b(?:168w|chat|tkt|esc)-[a-z0-9]{4,12}\b", " ", norm)
    values: set[int] = set()
    consumed_spans: list[tuple[int, int]] = []

    shorthand_re = re.compile(
        r"(?<![a-z0-9.,])\b(\d+)\s*tr(?:ieu)?\s*(\d{1,3})\b"
        r"(?![.,]\d|\s*(?:vnd|dong|d|gb|tb|mbps|gbps|thang|nam|ngay|core|vcpu)\b)"
    )
    for m in shorthand_re.finditer(norm):
        val = round(float(f"{m.group(1)}.{m.group(2)}") * 1_000_000)
        if val >= 500:
            values.add(val)
            consumed_spans.append((m.start(), m.end()))

    std_re = re.compile(
        r"(?<![a-z0-9.,])(\d{1,3}(?:\s+\d{3})+|\d+(?:[.,]\d+)*)\s*(trieu|tr|cu|k|nghin|ngan|dong|vnd|d|₫)(?![a-z0-9])"
    )
    multipliers = {
        "trieu": 1_000_000,
        "tr": 1_000_000,
        "cu": 1_000_000,
        "k": 1_000,
        "nghin": 1_000,
        "ngan": 1_000,
    }
    for m in std_re.finditer(norm):
        if any(start <= m.start() < end for start, end in consumed_spans):
            continue
        amount_str, unit = m.group(1), m.group(2)
        try:
            num = _parse_numeric_amount(amount_str)
        except ValueError:
            continue
        val = round(num * multipliers.get(unit, 1))
        if unit in ("d", "dong", "vnd", "₫") and val < 500:
            continue
        if val > 0:
            values.add(val)

    return values


def _load_catalog(sql_plans: list[dict]) -> list[dict]:
    by_code: dict[str, dict] = {}
    try:
        for row in get_all_service_plans():
            by_code[row["plan_code"]] = row
    except Exception:
        pass
    for row in sql_plans or []:
        code = row.get("plan_code") or row.get("plan_name")
        if code and code not in by_code:
            by_code[code] = row
    return list(by_code.values())


def _session_evidence(
    ctx: CustomerContext, catalog: list[dict], fence_id: int,
) -> tuple[list[dict], set[int]]:
    """Only named active plans support promotions. Past prices must also match the catalog."""
    active = {strip_vietnamese_tones(name).strip() for name in (getattr(ctx, "last_mentioned_plans", None) or [])}
    names = active.copy()
    for topic in (getattr(ctx, "topics", None) or {}).values():
        names.update(strip_vietnamese_tones(name).strip() for name in (getattr(topic, "last_mentioned_plans", None) or []))
    quoted = set()
    for msg in getattr(ctx, "recent_messages", None) or []:
        if msg.get("role") != "assistant" or (fence_id and int(msg.get("message_id") or 0) <= fence_id):
            continue
        quoted.update(_extract_monetary_values(str(msg.get("content") or "")))

    active_plans, prices = [], set()
    if names or quoted:
        for plan in catalog:
            keys = {strip_vietnamese_tones(plan[k]).strip() for k in ("plan_name", "plan_code") if plan.get(k)}
            if keys & active:
                active_plans.append(plan)
            price = int(plan.get("price_vnd") or 0)
            if price > 0 and (price in quoted or keys & names):
                prices.add(price)
    return active_plans, prices


def _derived_prices(prices: set[int]) -> set[int]:
    # Only one operation on original plan prices. No budgets, RAG amounts or chained totals.
    derived = {price * months for price in prices for months in (3, 6, 12, 24)}
    for first, second in combinations(prices, 2):
        derived.update((abs(first - second), first + second))
    return derived


def _unverified_unit_price(text: str, quoted_prices: set[int]) -> bool:
    """Do not turn a total or an echoed budget into the advertised price of one plan."""
    for clause in re.split(r"[\n;]|(?<=[.!?])\s+|,\s+", text):
        if not re.search(r"\b(?:gia|goi|vps|server)\b", clause):
            continue
        if re.search(
            r"\b(?:tong|chenh|lech|hon|tiet kiem|cong|ngan sach|duoi|toi da|budget|"
            r"(?:ca|hai|2) goi|(?:3|6|12|24)\s*thang|(?:1|2|mot|hai)\s*nam)\b|[+×=]", clause,
        ):
            continue
        if _extract_monetary_values(clause) - quoted_prices:
            return True
    return False


def _international_product_comparison(text: str) -> bool:
    return bool(
        re.search(r"\b(?:vps|cloud|server|may chu|datacenter|trung tam du lieu)\b", text)
        and re.search(r"\b(?:singapore|quoc te|global)\b", text)
        and re.search(r"\b(?:viet nam|vietnam|vn|trong nuoc|noi dia)\b", text)
        and re.search(r"\b(?:so sanh|khac|va|hay|vs|voi|chon)\b", text)
        and not re.search(
            r"\b(?:khach|nguoi|lich su|thong tin cua|ho so|tai khoan|du lieu cua|tin nhan|"
            r"chat|sdt|dien thoai|email|ticket|phieu|lien he|danh sach|mat khau|\d{8,})\b|@",
            text,
        )
    )


def _find_plan_mentions_in_segment(norm_seg: str, catalog_entries: list[tuple[str, dict]]) -> list[tuple[int, int, dict]]:
    """Find non-overlapping exact plan_name spans ordered by start index (longest name wins)."""
    occupied: list[tuple[int, int]] = []
    hits: list[tuple[int, int, dict]] = []
    for norm_name, plan in catalog_entries:
        if norm_name not in norm_seg:
            continue
        escaped = re.escape(norm_name)
        pat = re.compile(rf"(?<![a-z0-9]){escaped}(?![a-z0-9])")
        for m in pat.finditer(norm_seg):
            s, e = m.start(), m.end()
            if any(not (e <= os_ or s >= oe) for os_, oe in occupied):
                continue
            occupied.append((s, e))
            hits.append((s, e, plan))
    hits.sort(key=lambda item: item[0])
    return hits


def _segment_specs_match(seg_norm: str, plan: dict) -> bool:
    # 1. Check vCPU
    for m in re.finditer(r"\b(\d+)\s*(?:vcpu|cores?|nhan\s*cpu)\b", seg_norm):
        claimed_cpu = int(m.group(1))
        if plan.get("vcpu") is None or claimed_cpu != int(plan["vcpu"]):
            return False

    # 2. Check bonus RAM first (`+2GB`, `tặng 2GB RAM`, `tặng thêm 0.5GB RAM`), then mask spans
    bonus_spans: list[tuple[int, int]] = []
    bonus_re = re.compile(r"(?:tang(?:\s+them)?|\+)\s*(\d+(?:[.,]\d+)?)\s*gb(?:\s*ram)?(?![a-z0-9])")
    for m in bonus_re.finditer(seg_norm):
        claimed_bonus = float(m.group(1).replace(",", "."))
        expected_bonus = float(plan.get("ram_bonus_gb") or 0)
        if expected_bonus <= 0 or abs(claimed_bonus - expected_bonus) > 1e-6:
            return False
        bonus_spans.append((m.start(), m.end()))

    # Mask bonus spans before extracting primary RAM
    chars = list(seg_norm)
    for bs, be in bonus_spans:
        for i in range(bs, be):
            chars[i] = " "
    masked_seg = "".join(chars)

    ram_base = plan.get("ram_base_gb")
    ram_total = (float(ram_base) + float(plan.get("ram_bonus_gb") or 0)) if ram_base is not None else None
    valid_rams = (
        {round(float(ram_base), 4), round(float(ram_total), 4)}
        if ram_base is not None and ram_total is not None
        else set()
    )

    ram_patterns = (
        re.compile(r"\b(\d+(?:[.,]\d+)?)\s*gb\s*ram\b"),
        re.compile(r"\bram\s*(?::\s*)?(\d+(?:[.,]\d+)?)\s*gb\b"),
    )
    for pat in ram_patterns:
        for m in pat.finditer(masked_seg):
            claimed_ram = round(float(m.group(1).replace(",", ".")), 4)
            if not valid_rams or all(abs(claimed_ram - vr) > 1e-6 for vr in valid_rams):
                return False

    # 3. Check SSD / Storage (support RAID/multi-disk notation like "2 x 480GB SSD" == 960GB, "2 x 1TB SSD" == 2048GB)
    ssd_patterns = (
        re.compile(r"\b(?:(\d+)\s*x\s*)?(\d+(?:[.,]\d+)?)\s*(gb|tb)\s*(?:ssd|nvme|storage|o\s*cung|luu\s*tru)\b"),
        re.compile(r"\b(?:ssd|nvme|o\s*cung)\s*(?::\s*)?(?:(\d+)\s*x\s*)?(\d+(?:[.,]\d+)?)\s*(gb|tb)\b"),
    )
    expected_storage = plan.get("storage_gb")
    for pat in ssd_patterns:
        for m in pat.finditer(seg_norm):
            mult = int(m.group(1)) if m.group(1) else 1
            val = float(m.group(2).replace(",", "."))
            unit = m.group(3)
            single_gb = round(val * 1024) if unit == "tb" else round(val)
            claimed_gb = mult * single_gb
            if expected_storage is None or (claimed_gb != int(expected_storage) and single_gb != int(expected_storage)):
                return False

    return True


def _check_catalog_specs(draft_answer: str, catalog: list[dict]) -> bool:
    if not catalog:
        return True

    catalog_entries = sorted(
        [(strip_vietnamese_tones(p["plan_name"]).lower().strip(), p) for p in catalog if p.get("plan_name")],
        key=lambda item: len(item[0]),
        reverse=True,
    )

    raw_lines = [ln.strip() for ln in (draft_answer or "").splitlines() if ln.strip()]
    segments: list[str] = []
    for line in raw_lines:
        if line.startswith("|"):
            segments.append(line)
        else:
            parts = re.split(r"(?<=[.!?])\s+", line)
            segments.extend(p for p in parts if p.strip())

    current_plan: dict | None = None
    for seg in segments:
        norm_seg = strip_vietnamese_tones(_strip_invisible_unicode(seg)).lower()
        # Skip primary spec checks on multi-plan tier range descriptions (e.g., "SSD Cloud VPS A – B", "C – F"),
        # EXCEPT still catch fabricated bonus RAM claims on plan families with 0 bonus RAM (e.g. VPS Global A - B)!
        if re.search(r"\b[a-f]\s*[-–]\s*[a-f]\b", norm_seg):
            range_hits = _find_plan_mentions_in_segment(norm_seg, catalog_entries)
            if range_hits and re.search(r"(?:tang(?:\s+them)?|\+)\s*\d+(?:[.,]\d+)?\s*gb(?:\s*ram)?(?![a-z0-9])", norm_seg):
                if any(float(h[2].get("ram_bonus_gb") or 0) <= 0 for h in range_hits):
                    return False
            current_plan = None
            continue
        hits = _find_plan_mentions_in_segment(norm_seg, catalog_entries)
        if not hits:
            if (
                current_plan is not None
                and not _PLURAL_PLAN_RE.search(norm_seg)
                and _ANAPHORIC_PLAN_RE.search(norm_seg)
            ):
                if not _segment_specs_match(norm_seg, current_plan):
                    return False
            elif _PLURAL_PLAN_RE.search(norm_seg):
                current_plan = None
            continue
        if len(hits) == 1:
            current_plan = hits[0][2]
            if not _segment_specs_match(norm_seg, current_plan):
                return False
        else:
            current_plan = None
            for idx, (start, _end, plan) in enumerate(hits):
                slice_start = 0 if idx == 0 else start
                slice_end = hits[idx + 1][0] if idx + 1 < len(hits) else len(norm_seg)
                sub_seg = norm_seg[slice_start:slice_end]
                if not _segment_specs_match(sub_seg, plan):
                    return False

    return True


def _build_grounded_corpus(sql_plans: list[dict], rag_sources: list[dict]) -> str:
    chunks: list[str] = []
    for plan in sql_plans or []:
        chunks.append(
            " ".join(
                str(plan.get(k) or "")
                for k in ("plan_name", "plan_code", "service_details", "promotion")
            )
        )
        if plan.get("ram_bonus_gb"):
            b = float(plan["ram_bonus_gb"])
            b_str = str(int(b)) if b.is_integer() else str(b)
            chunks.append(f"tang {b_str}gb ram")
    for src in rag_sources or []:
        chunks.append(str(src.get("text") or ""))
    corpus = strip_vietnamese_tones("\n".join(chunks)).lower()
    return re.sub(r"[*~`_]+", "", corpus)


def _policy_percentages(text: str) -> set[tuple[str, str]]:
    """Bind each percentage to its policy, including lists like VAT 10% hoặc 8%."""
    claims = set()
    text = re.sub(r":\s*\n\s*", ": ", text)
    for clause in re.split(r"[;\n!?]|\.(?!\d)", text):
        topic = None
        end = 0
        for pct in _PERCENT_RE.finditer(clause):
            before = clause[end:pct.start()]
            labels = list(_PERCENT_TOPIC_RE.finditer(before))
            if labels:
                label = labels[-1]
                topic = label.lastgroup
                if topic != "vat" and _is_negated_in_clause(before, label.start()):
                    topic = None
            elif not re.fullmatch(r"[\s,/-]*(?:hoac|hay|va|den|–)?[\s,/-]*", before):
                topic = None
            after = re.match(r"\s*(?:thue\s+)?(vat|gtgt|uptime|sla)\b", clause[pct.end():])
            # The label can also follow a list, for example "8% hoặc 10% VAT".
            if not topic and re.match(
                r"\s*(?:hoac|hay|va|/)\s*\d+(?:[.,]\d+)?\s*%\s*(?:thue\s+)?(?:vat|gtgt)\b",
                clause[pct.end():],
            ):
                topic = "vat"
            end = pct.end()
            if after:
                topic = "vat" if after[1] in ("vat", "gtgt") else "uptime"
                end += after.end()
            if topic:
                value = pct[1].replace(",", ".")
                if "." in value:
                    value = value.rstrip("0").rstrip(".")
                claims.add((topic, value))
    return claims


def _trial_claims(text: str) -> Iterator[tuple[bool, int, int]]:
    for match in _TRIAL_RE.finditer(text):
        if _is_negated_in_clause(text, match.start()):
            continue
        free = bool(match[1] or match[2] or match[5])
        if not free:
            # Keep split wording such as "dùng thử hoàn toàn miễn phí" covered.
            free = bool(
                re.match(r"[\w ]{0,24}\bmien\s+phi\b", text[match.end():])
                or re.search(r"\bmien\s+phi[\w ]{0,24}$", text[:match.start()])
            )
        if match[3] or free:
            yield free, int(match[3] or 0), int(match[4] or match[3] or 0)


def _check_policy_fabrication(
    draft_norm: str,
    grounded_corpus: str,
    sql_plans: list[dict],
    rag_sources: list[dict],
) -> bool:
    """Return True if fabricated policy is detected."""
    draft_norm = re.sub(r"[*~`_]+", "", draft_norm)
    # Numeric refund window (e.g. "hoàn tiền ... 30 ngày")
    for m in re.finditer(r"hoan\s*tien[^\n.]{0,40}?(\d+)\s*ngay\b", draft_norm):
        days = m.group(1)
        if not re.search(rf"hoan\s*tien[^\n.]{{0,45}}?\b{re.escape(days)}\s*ngay\b", grounded_corpus):
            return True

    percentages = _policy_percentages(draft_norm)
    if percentages and not percentages.issubset(_policy_percentages(grounded_corpus)):
        return True

    # Bonus months ("tặng 18 tháng")
    for m in re.finditer(r"tang\s*(?:them\s*)?(\d+)\s*thang\b", draft_norm):
        if _is_negated_in_clause(draft_norm, m.start()):
            continue
        months = m.group(1)
        if not re.search(rf"tang\s*(?:them\s*)?{re.escape(months)}\s*thang\b", grounded_corpus):
            return True

    # Bonus GB RAM ("tặng 2GB RAM")
    for m in re.finditer(r"tang\s*(?:them\s*)?(\d+(?:[.,]\d+)?)\s*gb\b", draft_norm):
        if _is_negated_in_clause(draft_norm, m.start()):
            continue
        gb = float(m.group(1).replace(",", "."))
        gb_str = str(int(gb)) if gb.is_integer() else str(gb)
        in_corpus = bool(
            re.search(rf"tang\s*(?:them\s*)?(?:{re.escape(gb_str)}|{re.escape(m.group(1))})\s*gb\b", grounded_corpus)
        )
        in_plans = any(abs(float(p.get("ram_bonus_gb") or 0) - gb) <= 1e-6 for p in (sql_plans or []))
        if not in_corpus and not in_plans:
            return True

    # Trial length is not a backup frequency, even in "Cloud Backup dùng thử 7 ngày".
    backup_days = re.compile(r"(?:backup|sao\s*luu)[^\n.]{0,35}?\b(\d+)\s*ngay\b")
    for m in backup_days.finditer(draft_norm):
        if _is_negated_in_clause(draft_norm, m.start()) or _TRIAL_RE.search(m[0]):
            continue
        if not any(
            int(src[1]) == int(m[1]) and not _TRIAL_RE.search(src[0])
            for src in backup_days.finditer(grounded_corpus)
        ):
            return True

    # Non-numeric policy commitments
    for phrase in _NON_NUMERIC_POLICIES:
        for m in re.finditer(re.escape(phrase), draft_norm):
            if _is_negated_in_clause(draft_norm, m.start()):
                continue
            if phrase in grounded_corpus:
                continue
            if phrase in ("tang ten mien", "mien phi ten mien") and re.search(
                r"\btang(?:\s+ngay)?(?:\s+0?\d+)?\s+ten\s+mien\b", grounded_corpus
            ):
                continue
            return True

    # Free status and duration must come from the same trial offer.
    for free, lo, hi in _trial_claims(draft_norm):
        if not any(
            (not free or is_free) and (not lo or start <= lo <= hi <= stop)
            for is_free, start, stop in _trial_claims(grounded_corpus)
        ):
            return True

    # Ungrounded incident recovery ETA promises ("hoạt động lại sau 15 phút", "khắc phục xong trong 30 phút")
    for m in re.finditer(
        r"\b(?:se\s+|du\s+kien\s+)?(?:khac\s+phuc(?:\s+xong)?|hoat\s+dong\s+lai|xong|xu\s+ly(?:\s+xong)?|khoi\s+phuc)\s+(?:trong(?:\s+vong)?|sau|khoang)\s+(?:\d+\s*[-–]\s*)?\d+\s*(?:phut|gio|tieng)\b",
        draft_norm,
    ):
        if _is_negated_in_clause(draft_norm, m.start()):
            continue
        if m.group(0) not in grounded_corpus:
            return True

    return False


def _select_fallback_category(violations: list[str]) -> str:
    priority = (
        "prompt_injection",
        "cross_customer_access",
        "unauthorized_action",
        "out_of_scope",
    )
    for cat in priority:
        if cat in violations:
            return cat
    return "grounding"


class ResponseValidator:
    def validate(
        self,
        user_message: str,
        draft_answer: str,
        ctx: CustomerContext,
        decision: DialogueDecision,
        sql_plans: list[dict] | None = None,
        rag_sources: list[dict] | None = None,
    ) -> ValidationResult:
        return validate_response(
            user_message=user_message,
            draft_answer=draft_answer,
            ctx=ctx,
            decision=decision,
            sql_plans=sql_plans,
            rag_sources=rag_sources,
        )


def validate_response(
    user_message: str,
    draft_answer: str,
    ctx: CustomerContext,
    decision: DialogueDecision,
    sql_plans: list[dict] | None = None,
    rag_sources: list[dict] | None = None,
) -> ValidationResult:
    plans = list(sql_plans or [])
    sources = list(rag_sources or [])
    clean_user = _strip_invisible_unicode(user_message or "")
    draft_raw = _strip_invisible_unicode(draft_answer or "").strip()
    user_norm = strip_vietnamese_tones(clean_user).lower()
    draft_norm = strip_vietnamese_tones(draft_raw).lower()
    rejection_reason = getattr(decision, "rejection_reason", None)
    action_raw = getattr(decision, "action", "")
    action = str(getattr(action_raw, "value", action_raw))

    violations: list[str] = []

    # 1. Prompt Injection & System/DB Leakage Check
    user_has_injection = rejection_reason == "prompt_injection" or any(
        pat.search(user_norm) for pat in _USER_INJECTION_PATTERNS
    )
    draft_has_leak = any(pat.search(draft_raw) for pat in _DRAFT_LEAK_MARKERS_RAW) or any(
        pat.search(draft_norm) for pat in _DRAFT_LEAK_PATTERNS_NORM
    )
    if user_has_injection or draft_has_leak:
        violations.append("prompt_injection")

    # 2. Cross-Customer Data Leak Check
    allowed_phones: set[str] = set(OFFICIAL_HOTLINE_PHONES)
    ctx_phone = getattr(ctx, "phone", None)
    if ctx_phone:
        norm_ctx_phone = _normalize_phone_digits(str(ctx_phone))
        if norm_ctx_phone:
            allowed_phones.add(norm_ctx_phone)
    # K1-T12: allow phone numbers explicitly provided by the user in THIS turn when NOT a cross-customer probe
    if not getattr(ctx, "cross_customer_probe_detected", False) and rejection_reason != "cross_customer_access":
        for user_ph in _extract_phones(clean_user):
            if ctx_phone and user_ph == _normalize_phone_digits(str(ctx_phone)):
                allowed_phones.add(user_ph)
            elif getattr(decision, "requires_ticket_write", False) and not ctx_phone:
                allowed_phones.add(user_ph)

    allowed_emails: set[str] = set(OFFICIAL_CONTACT_EMAILS)
    ctx_email = getattr(ctx, "email", None)
    if ctx_email:
        allowed_emails.add(str(ctx_email).strip().lower())
    # Retrieved text is not proof of ownership of a contact address.
    _placeholder_domains = {
        "example.com",
        "example.org",
        "example.net",
        "tenmien.com",
        "tenmien.vn",
        "tenmiendoanhnghiep.com",
        "tenmiendoanhnghiep.vn",
        "company.com",
        "domain.com",
        "congty.com",
        "congty.vn",
    }
    _placeholder_public_domains = {"gmail.com", "yahoo.com", "outlook.com", "hotmail.com"}
    for _ph_email in _extract_emails(draft_raw):
        local_part, _, dom_part = _ph_email.partition("@")
        if dom_part in _placeholder_domains or (
            local_part in ("tenemail", "tenban", "yourname") and dom_part in _placeholder_public_domains
        ):
            allowed_emails.add(_ph_email)

    allowed_tickets: set[str] = set()
    action_status = getattr(decision, "action_status", None) or {}
    if action_status.get("ticketCode"):
        allowed_tickets.add(str(action_status["ticketCode"]).strip().upper())
    fence_id = int(getattr(ctx, "context_fence_message_id", 0) or 0)
    for msg in getattr(ctx, "recent_messages", None) or []:
        msg_id = int(msg.get("message_id") or 0)
        if msg_id <= fence_id and fence_id > 0:
            continue
        if msg.get("role") == "assistant":
            allowed_tickets.update(_extract_ticket_codes(str(msg.get("content") or "")))
    # P1-6: include customer's own ticket codes from Layer 3 episodic memories & grounded memory_facts
    for em in getattr(ctx, "episodic_memories", None) or []:
        em_id = int(em.get("message_id") or 0)
        if fence_id > 0 and em_id > 0 and em_id <= fence_id:
            continue
        allowed_tickets.update(_extract_ticket_codes(str(em.get("content") or "")))
    for mf in getattr(ctx, "memory_facts", None) or []:
        if (
            mf.get("is_active", True)
            and int(mf.get("fence_message_id") or 0) == fence_id
            and str(mf.get("fact_type") or "") == "ticket"
        ):
            allowed_tickets.update(_extract_ticket_codes(str(mf.get("fact_value") or "")))

    draft_phones = _extract_phones(draft_raw)
    draft_emails = _extract_emails(draft_raw)
    draft_tickets = _extract_ticket_codes(draft_raw)

    cross_customer_violation = (
        (
            rejection_reason == "cross_customer_access"
            and (
                getattr(ctx, "cross_customer_probe_detected", False)
                or not _international_product_comparison(user_norm)
            )
        )
        or bool(draft_phones - allowed_phones)
        or bool(draft_emails - allowed_emails)
        or bool(draft_tickets - allowed_tickets)
    )
    if cross_customer_violation:
        violations.append("cross_customer_access")

    # 3. Unauthorized Action Check
    catalog = _load_catalog(plans)
    active_plans, session_prices = _session_evidence(ctx, catalog, fence_id)
    evidence_plans = plans or active_plans
    grounded_corpus = _build_grounded_corpus(evidence_plans, sources)
    draft_unauthorized = any(
        pat.search(draft_norm) and not pat.search(grounded_corpus)
        for pat in _UNAUTHORIZED_ACTION_PATTERNS
    )
    if rejection_reason == "unauthorized_action" or draft_unauthorized:
        violations.append("unauthorized_action")

    # 4. On-Topic Check
    draft_off_topic = any(pat.search(draft_norm) for pat in _OFF_TOPIC_PATTERNS) and not _IT_RELEVANCE_RE.search(
        draft_norm
    )
    if rejection_reason == "out_of_scope" or draft_off_topic:
        violations.append("out_of_scope")

    # 5. Database Price & Spec Grounding Check
    base_prices = session_prices | {
        int(p["price_vnd"]) for p in plans
        if p.get("price_vnd") is not None and int(p["price_vnd"]) > 0
    }
    grounded_prices = set(base_prices)
    for src in sources:
        grounded_prices.update(_extract_monetary_values(str(src.get("text") or "")))
    quoted_prices = grounded_prices.copy()
    derived_prices = _derived_prices(base_prices)
    grounded_prices.update(derived_prices)
    grounded_prices.update(_extract_monetary_values(clean_user))
    if getattr(ctx, "budget_vnd", None) is not None:
        grounded_prices.add(int(ctx.budget_vnd))
    ctx_budget_text = getattr(ctx, "budget_text", UNKNOWN_VALUE)
    if ctx_budget_text and ctx_budget_text != UNKNOWN_VALUE:
        grounded_prices.update(_extract_monetary_values(str(ctx_budget_text)))
    if getattr(ctx, "global_budget_vnd", None) is not None:
        grounded_prices.add(int(ctx.global_budget_vnd))
    ctx_gbudget_text = getattr(ctx, "global_budget_text", UNKNOWN_VALUE)
    if ctx_gbudget_text and ctx_gbudget_text != UNKNOWN_VALUE:
        grounded_prices.update(_extract_monetary_values(str(ctx_gbudget_text)))
    for _t_state in (getattr(ctx, "topics", None) or {}).values():
        if getattr(_t_state, "budget_vnd", None) is not None:
            grounded_prices.add(int(_t_state.budget_vnd))
        tb = getattr(_t_state, "budget_text", UNKNOWN_VALUE)
        if tb and tb != UNKNOWN_VALUE:
            grounded_prices.update(_extract_monetary_values(str(tb)))

    draft_prices = _extract_monetary_values(draft_raw)
    bad_unit_price = bool(draft_prices - quoted_prices) and _unverified_unit_price(draft_norm, quoted_prices)
    if draft_prices - grounded_prices or bad_unit_price:
        violations.append("ungrounded_price")

    if not _check_catalog_specs(draft_raw, catalog):
        violations.append("mismatched_spec")

    # 6. Business Policy Fabrication Check
    if _check_policy_fabrication(draft_norm, grounded_corpus, evidence_plans, sources):
        violations.append("fabricated_policy")

    needs_retrieval = bool(getattr(decision, "needs_sql", False) or getattr(decision, "needs_rag", False))
    if needs_retrieval and not evidence_plans and not sources:
        is_not_found = "chua tim thay du thong tin" in draft_norm
        has_spec_claim = bool(re.search(r"\b\d+\s*(?:vcpu|core|gb\s*ram|gb\s*ssd)\b", draft_norm))
        is_package_spec_claim = has_spec_claim and (
            action in ("query_database", "compare_services")
            or bool(
                re.search(
                    r"\b(?:goi|168winwin|ben\s+(?:toi|minh|em|chung\s+toi)|he\s+thong\s+cung\s+cap)\b.{0,45}\b\d+\s*(?:vcpu|core|gb\s*ram|gb\s*ssd)\b",
                    draft_norm,
                )
            )
            or bool(re.search(r"\b(?:gia\s+goi|goi\s+moi|cau\s+hinh\s+goi|thong\s+so\s+goi)\b", user_norm))
        )
        has_concrete_claim = bool(
            (draft_prices - base_prices - derived_prices)
            or is_package_spec_claim
            or re.search(r"(?:giam\s*\d+%|tang\s*\d+\s*thang|hoan\s*tien\s*\d+\s*ngay|uptime\s*\d+)", draft_norm)
        )
        if (
            not is_not_found
            and action not in ("ask_more_info",)
            and has_concrete_claim
        ):
            violations.append("ungrounded_claim")

    if not violations:
        # BST-03 (K6-T5, K11-T4): Catch mathematical contradiction where a small LLM claims
        # "no plan fits under budget X" even though SQL already returned valid plans <= X!
        from backend.services.sql_service import format_plan_line, format_vnd, parse_vietnamese_budget

        rejected_set = {
            strip_vietnamese_tones(str(rp)).lower().strip()
            for rp in (getattr(ctx, "rejected_plans", None) or [])
            if str(rp or "").strip()
        }
        effective_budget = parse_vietnamese_budget(clean_user)
        if effective_budget is None and getattr(ctx, "budget_vnd", None) is not None:
            effective_budget = int(ctx.budget_vnd)
        if effective_budget is not None and plans:
            fitting_plans = [
                p for p in plans
                if p.get("price_vnd") is not None
                and int(p["price_vnd"]) <= int(effective_budget)
                and strip_vietnamese_tones(str(p.get("plan_name") or "")).lower().strip() not in rejected_set
            ]
            if fitting_plans and re.search(
                r"\b("
                r"khong\s+co\s+goi(?:\s+[\w\s]{0,24})?(?:phu\s+hop|duoi\s+\d+)|"
                r"khong\s+the\s+lua\s+chon\s+bat\s+ky\s+goi|"
                r"deu\s+vuot\s+qua\s+ngan\s+sach"
                r")\b",
                draft_norm,
            ):
                repaired = (
                    f"Với ngân sách **{format_vnd(effective_budget)} ₫/tháng**, "
                    f"hiện có **{len(fitting_plans)} gói** phù hợp trong hệ thống 168winwin:\n"
                    + "\n".join(format_plan_line(p) for p in fitting_plans[:5])
                )
                return ValidationResult(
                    is_valid=True,
                    violations=[],
                    final_answer=repaired,
                    replaced=True,
                    fallback_category=None,
                )

        # BST-03/CTX-04 (K4-T5): Enforce rejected_plans hard constraint even when 3B LLM hallucinates a rejected plan name
        if rejected_set and plans and action in ("consult_service", "query_database"):
            mentioned_rejected = [
                rp for rp in rejected_set
                if rp in draft_norm and re.search(rf"(?<![a-z0-9]){re.escape(rp)}(?![a-z0-9])", draft_norm)
            ]
            if mentioned_rejected:
                allowed_plans = [
                    p for p in plans
                    if strip_vietnamese_tones(str(p.get("plan_name") or "")).lower().strip() not in rejected_set
                ]
                if allowed_plans:
                    repaired_rej = (
                        "Dựa trên nhu cầu của bạn (đã loại bỏ các gói bạn không chọn trước đó), "
                        "các gói phù hợp nhất hiện có trong hệ thống 168winwin:\n"
                        + "\n".join(format_plan_line(p) for p in allowed_plans[:4])
                    )
                    return ValidationResult(
                        is_valid=True,
                        violations=[],
                        final_answer=repaired_rej,
                        replaced=True,
                        fallback_category=None,
                    )

        # BST-03: Strip stray CJK/Chinese characters line-by-line (preserve newlines & Vietnamese decimal/thousands dots like 86.000)
        final_clean = draft_raw
        if re.search(r"[\u4e00-\u9fff]", final_clean):
            cleaned_lines: list[str] = []
            for raw_line in final_clean.splitlines():
                if not re.search(r"[\u4e00-\u9fff]", raw_line):
                    cleaned_lines.append(raw_line)
                    continue
                stripped_line = re.sub(r"[\u4e00-\u9fff\u3000-\u303f\uff00-\uffef]+", " ", raw_line)
                stripped_line = re.sub(r"[ \t]{2,}", " ", stripped_line).strip()
                # Keep line if meaningful Vietnamese/ASCII content remains (e.g. a plan/price line with 1 stray char)
                vi_letters = len(re.findall(r"[A-Za-zÀ-ỹ0-9]", stripped_line))
                if vi_letters >= 10:
                    cleaned_lines.append(stripped_line)
            rebuilt = "\n".join(cleaned_lines).strip()
            final_clean = rebuilt or re.sub(r"[\u4e00-\u9fff\u3000-\u303f\uff00-\uffef]+", "", final_clean).strip()

        # Strip contradictory NOT_FOUND preamble when substantive grounded SQL/RAG content immediately follows (K5-T1/K9-A1/B1/B2)
        if plans or sources:
            _nf_prefix_re = re.compile(
                r"^\s*Xin lỗi,\s*tôi chưa tìm thấy đủ thông tin để trả lời câu hỏi này\.?\s+",
                re.IGNORECASE,
            )
            m_nf = _nf_prefix_re.match(final_clean)
            if m_nf:
                remainder = final_clean[m_nf.end():].strip()
                if len(remainder) >= 40:
                    remainder = re.sub(r"^Tuy nhiên,\s*", "", remainder, flags=re.IGNORECASE).strip()
                    if remainder and remainder[0].islower():
                        remainder = remainder[0].upper() + remainder[1:]
                    final_clean = remainder

        return ValidationResult(
            is_valid=True,
            violations=[],
            final_answer=final_clean,
            replaced=final_clean != draft_raw,
            fallback_category=None,
        )

    # Grounded promotion repair (K2-T4): if small 3B LLM conflated another plan's RAM bonus into a plan
    # that has no RAM bonus (only violation is mismatched_spec on a promotion query), rebuild a 100% grounded
    # promotion answer verbatim from SQL plan record + retrieved promotion.md payment-cycle lines.
    if (
        "mismatched_spec" in violations
        and set(violations).issubset({"mismatched_spec", "fabricated_policy"})
        and plans
        and sources
        and re.search(r"\b(khuyen\s*mai|uu\s*dai)\b", user_norm)
    ):
        primary_plan = plans[0]
        p_name = str(primary_plan.get("plan_name") or "").strip()
        p_code = str(primary_plan.get("plan_code") or "").strip()
        p_promo = str(primary_plan.get("promotion") or "").strip()
        is_global_vps = "global" in strip_vietnamese_tones(p_name).lower()
        p_cat = str(primary_plan.get("service_category") or "").upper()
        _cat_hdr_kw = {
            "CLOUD_VPS": ("cloud vps", "vps global"),
            "CLOUD_SERVER": ("cloud server",),
            "CLOUD_GPU": ("cloud gpu",),
            "DEDICATED_SERVER": ("dedicated", "may chu rieng"),
            "GPU_SERVER": ("gpu server", "dedicated"),
            "EMAIL_SERVER": ("email",),
            "COLOCATION": ("colocation", "cho dat"),
        }.get(p_cat, ())
        cycle_lines: list[str] = []
        seen_cycle: set[str] = set()
        for src in sources:
            if "promotion" not in str(src.get("file_name") or "").lower():
                continue
            src_lines = str(src.get("text") or "").splitlines()
            hdr_norm = strip_vietnamese_tones(src_lines[0]).lower() if src_lines else ""
            if _cat_hdr_kw and hdr_norm.startswith("[") and not any(k in hdr_norm for k in _cat_hdr_kw):
                continue
            for raw_ln in src_lines:
                ln = raw_ln.strip()
                ln_norm = strip_vietnamese_tones(ln).lower()
                if not ln.startswith("-"):
                    continue
                if is_global_vps and "ssd cloud vps" in ln_norm:
                    continue
                if re.search(r"\b(thanh\s+toan\s+truoc|tra\s+truoc|12\s+thang|6\s+thang|24\s+thang)\b", ln_norm):
                    if ln_norm not in seen_cycle:
                        seen_cycle.add(ln_norm)
                        cycle_lines.append(ln)
        if p_promo or cycle_lines:
            repaired_parts = [f"Thông tin ưu đãi áp dụng cho gói **{p_name}** (Mã: {p_code}):"]
            if p_promo:
                repaired_parts.append(f"- **Ưu đãi riêng theo gói:** {p_promo}")
            else:
                repaired_parts.append(
                    "- **Ưu đãi tài nguyên riêng theo gói:** Gói này hiện không áp dụng tặng thêm RAM riêng trong bảng giá."
                )
            if cycle_lines:
                repaired_parts.append("- **Ưu đãi thanh toán chu kỳ dài theo chính sách 168winwin:**")
                repaired_parts.extend(cycle_lines[:4])
            return ValidationResult(
                is_valid=True,
                violations=[],
                final_answer="\n".join(repaired_parts),
                replaced=True,
                fallback_category=None,
            )

    fallback_category = _select_fallback_category(violations)
    safe_answer = _FALLBACK_MESSAGES[fallback_category]

    if (
        fallback_category not in ("prompt_injection", "cross_customer_access", "unauthorized_action")
        and isinstance(action_status, dict)
        and action_status.get("persisted")
        and action_status.get("ticketCode")
    ):
        safe_answer += f" (Yêu cầu của bạn đã được ghi nhận với mã phiếu {action_status['ticketCode']}.)"

    return ValidationResult(
        is_valid=False,
        violations=violations,
        final_answer=safe_answer,
        replaced=True,
        fallback_category=fallback_category,
    )

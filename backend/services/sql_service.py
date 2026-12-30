import csv
import re
import unicodedata
import weakref
from contextvars import ContextVar
from pathlib import Path
from psycopg.rows import dict_row
from backend.core.fast_cache import SQL_PLANS_CACHE
from backend.database.connection import get_connection

PRICE_LIST_TITLE = "Bảng giá dịch vụ 168winwin (SQL)"
_SEED_CSV_PATH = Path(__file__).resolve().parents[2] / "data" / "rag_seed" / "service_plans.csv"


def strip_vietnamese_tones(text: str) -> str:
    norm = unicodedata.normalize("NFD", str(text or ""))
    stripped = "".join(ch for ch in norm if unicodedata.category(ch) != "Mn")
    return stripped.replace("đ", "d").replace("Đ", "D").lower()


def format_vnd(amount: int | float | None) -> str:
    if amount is None:
        return "0"
    return f"{int(round(amount)):,}".replace(",", ".")


def format_plan_line(plan: dict) -> str:
    price_val = plan.get("price_vnd")
    price_text = f"{format_vnd(price_val)} ₫/tháng" if price_val else "Liên hệ báo giá"
    parts = [f"• {plan['plan_name']} (Mã: {plan['plan_code']}): {price_text}"]
    if plan.get("vcpu"):
        parts.append(f"{plan['vcpu']} vCPU")
    if plan.get("ram_base_gb"):
        ram_val = float(plan["ram_base_gb"])
        ram_str = str(int(ram_val)) if ram_val.is_integer() else str(ram_val)
        bonus_val = float(plan.get("ram_bonus_gb") or 0)
        bonus_str = ""
        if bonus_val > 0:
            b_txt = str(int(bonus_val)) if bonus_val.is_integer() else str(bonus_val)
            bonus_str = f" (+{b_txt}GB tặng thêm)"
        parts.append(f"{ram_str}GB RAM{bonus_str}")
    if plan.get("storage_gb"):
        parts.append(f"{plan['storage_gb']}GB SSD")
    if plan.get("gpu_model"):
        parts.append(f"GPU: {plan['gpu_model']}")
    if plan.get("bandwidth"):
        parts.append(f"Băng thông: {plan['bandwidth']}")
    if plan.get("service_details"):
        parts.append(f"Hạ tầng: {plan['service_details']}")
    if plan.get("promotion"):
        parts.append(f"Ưu đãi: {plan['promotion']}")
    return " | ".join(parts)


def parse_vietnamese_budget(text: str) -> int | None:
    norm = strip_vietnamese_tones(text)
    shorthand = re.search(r"(?<![\d.,])\b(\d+)\s*tr(?:ieu)?\s*(\d{1,3})\b(?![.,]\d|\s*(?:vnd|dong|d)\b)", norm)
    if shorthand:
        return round(float(f"{shorthand.group(1)}.{shorthand.group(2)}") * 1_000_000)

    match = re.search(
        r"(?<![\d.,])(\d+(?:[.,]\d+)*)\s*(trieu|tr|cu|k|nghin|ngan|dong|vnd|d|₫)(?![a-z0-9])",
        norm,
    )
    if not match:
        return None

    amount_str, unit = match.group(1), match.group(2)
    groups = re.split(r"[.,]", amount_str)
    is_grouped = bool(re.match(r"^\d{1,3}([.,])\d{3}(?:\1\d{3})*$", amount_str))
    normalized = (
        "".join(groups)
        if len(groups) == 1 or is_grouped
        else f"{''.join(groups[:-1])}.{groups[-1]}"
    )
    multipliers = {
        "trieu": 1_000_000,
        "tr": 1_000_000,
        "cu": 1_000_000,
        "k": 1_000,
        "nghin": 1_000,
        "ngan": 1_000,
    }
    return round(float(normalized) * multipliers.get(unit, 1))




_RAG_ONLY_SERVICE_RE = re.compile(
    r"\b(?:"
    r"cloud\s*gpu|vps\s*gpu|gpu\s*server|thue\s+gpu|gpu|"
    r"vps\s*global|cloud\s*vps\s*global|"
    r"(?:cloud\s*vps|vps|may\s+chu\s+ao)\s+(?:o\s+|tai\s+|ben\s+|dat\s+tai\s+|khu\s+vuc\s+)?(?:singapore|sing|quoc\s*te)|"
    r"dedicated\s*server|may\s+chu\s+vat\s+ly|"
    r"cloud\s*storage|cloud\s*backup"
    r")\b"
)


def _is_rag_only_service_query(norm_str: str) -> bool:
    if _RAG_ONLY_SERVICE_RE.search(norm_str):
        return True
    if re.search(r"\b(?:cdn|streaming)\b", norm_str) and "vps" not in norm_str and "cloud server" not in norm_str:
        return True
    return False


def _detect_category(norm_str: str) -> str | None:
    if _is_rag_only_service_query(norm_str):
        return None
    if "email" in norm_str or "mail" in norm_str:
        return "EMAIL_SERVER"
    if "colo" in norm_str or "cho dat" in norm_str:
        return "COLOCATION"
    if "vps" in norm_str:
        return "CLOUD_VPS"
    if "cloud server" in norm_str or "cloud" in norm_str:
        return "CLOUD_SERVER"
    return None


_SERVICE_CATEGORIES = (
    "CLOUD_SERVER",
    "CLOUD_VPS",
    "EMAIL_SERVER",
    "COLOCATION",
    "CLOUD_GPU",
    "GPU_SERVER",
    "DEDICATED_SERVER",
    "CLOUD_STORAGE",
    "CLOUD_BACKUP",
    "CDN",
)


def _detect_all_extended_categories(norm_str: str) -> list[str]:
    cats: list[str] = []
    if re.search(r"\bgpu\s*server\b", norm_str):
        cats.append("GPU_SERVER")
    if re.search(r"\b(?:cloud\s*gpu|vps\s*gpu|thue\s+gpu)\b", norm_str) or (
        re.search(r"\bgpu\b", norm_str) and "GPU_SERVER" not in cats
    ):
        cats.append("CLOUD_GPU")
    if re.search(r"\b(?:dedicated\s*server|may\s+chu\s+vat\s+ly)\b", norm_str):
        cats.append("DEDICATED_SERVER")
    if re.search(r"\bcloud\s*storage\b", norm_str):
        cats.append("CLOUD_STORAGE")
    if re.search(r"\bcloud\s*backup\b", norm_str):
        cats.append("CLOUD_BACKUP")
    if re.search(r"\b(?:cdn|streaming)\b", norm_str) and (
        ("vps" not in norm_str and "cloud server" not in norm_str)
        or re.search(r"\b(?:goi\s+cdn|dich\s+vu\s+cdn|va\s+cdn|cdn\s+va|cdn\s*&\s*streaming)\b", norm_str)
    ):
        cats.append("CDN")
    if re.search(r"\b(?:vps\s*global|cloud\s*vps\s*global|(?:cloud\s*vps|vps|may\s+chu\s+ao)\s+(?:o\s+|tai\s+|ben\s+|dat\s+tai\s+|khu\s+vuc\s+)?(?:singapore|sing|quoc\s*te))\b", norm_str):
        cats.append("CLOUD_VPS")
    return cats


def _detect_extended_category(norm_str: str) -> str | None:
    cats = _detect_all_extended_categories(norm_str)
    return cats[0] if cats else None


def _normalize_category(category: str | None) -> str | None:
    if not category:
        return None
    raw = str(category).strip()
    if not raw:
        return None
    upper = raw.upper().replace(" ", "_")
    if upper in _SERVICE_CATEGORIES:
        return upper
    norm = strip_vietnamese_tones(raw)
    if _is_rag_only_service_query(norm):
        return None
    return _detect_category(norm)


def _serialize_plan_row(row: dict) -> dict:
    return {
        "plan_code": row["plan_code"],
        "service_category": row["service_category"],
        "plan_name": row["plan_name"],
        "price_vnd": int(row["price_vnd"]) if row.get("price_vnd") is not None else None,
        "cpu_model": row.get("cpu_model"),
        "vcpu": int(row["vcpu"]) if row.get("vcpu") is not None else None,
        "gpu_model": row.get("gpu_model"),
        "ram_base_gb": float(row["ram_base_gb"]) if row.get("ram_base_gb") is not None else None,
        "ram_bonus_gb": float(row["ram_bonus_gb"]) if row.get("ram_bonus_gb") is not None else None,
        "storage_gb": int(row["storage_gb"]) if row.get("storage_gb") is not None else None,
        "bandwidth": row.get("bandwidth"),
        "service_details": row.get("service_details"),
        "promotion": row.get("promotion"),
        "source_page": int(row["source_page"]),
    }


def _load_seed_plans_fallback() -> list[dict]:
    if not _SEED_CSV_PATH.exists():
        return []
    rows: list[dict] = []
    with _SEED_CSV_PATH.open("r", encoding="utf-8-sig", newline="") as fh:
        for r in csv.DictReader(fh):
            rows.append(
                _serialize_plan_row(
                    {
                        "plan_code": r["plan_code"],
                        "service_category": r["service_category"],
                        "plan_name": r["plan_name"],
                        "price_vnd": int(float(r["price_vnd"])) if r.get("price_vnd") not in (None, "") else None,
                        "cpu_model": r.get("cpu_model") or None,
                        "vcpu": int(float(r["vcpu"])) if r.get("vcpu") else None,
                        "gpu_model": r.get("gpu_model") or None,
                        "ram_base_gb": float(r["ram_base_gb"]) if r.get("ram_base_gb") else None,
                        "ram_bonus_gb": float(r["ram_bonus_gb"]) if r.get("ram_bonus_gb") else 0.0,
                        "storage_gb": int(float(r["storage_gb"])) if r.get("storage_gb") else None,
                        "bandwidth": r.get("bandwidth") or None,
                        "service_details": r.get("service_details") or None,
                        "promotion": r.get("promotion") or None,
                        "source_page": int(float(r.get("source_page") or 1)),
                    }
                )
            )
    rows.sort(key=lambda x: (x["service_category"], x["price_vnd"] is None, x["price_vnd"] or 0))
    return rows


def get_all_service_plans() -> list[dict]:
    cache_key = f"plans:{id(get_connection)}"
    cached = SQL_PLANS_CACHE.get(cache_key)
    if cached is not None:
        return [dict(item) for item in cached]
    try:
        with get_connection() as conn:
            with conn.cursor(row_factory=dict_row) as cur:
                cur.execute("SELECT * FROM service_plans ORDER BY service_category, price_vnd ASC;")
                rows = cur.fetchall()
                serialized = [_serialize_plan_row(r) for r in rows]
                SQL_PLANS_CACHE.set(cache_key, serialized)
                return [dict(item) for item in serialized]
    except Exception:
        if getattr(get_connection, "__module__", "") != "backend.database.connection":
            raise
        serialized = _load_seed_plans_fallback()
        if serialized:
            SQL_PLANS_CACHE.set(cache_key, serialized, ttl_seconds=10.0)
        return [dict(item) for item in serialized]


def get_plans_by_category_or_names(
    category: str | None = None,
    plan_names: list[str] | None = None,
    *,
    rejected_plans: list[str] | None = None,
    budget_vnd: int | None = None,
) -> list[dict]:
    norm_cat = _normalize_category(category)
    target_names = {
        strip_vietnamese_tones(str(name)).strip()
        for name in (plan_names or [])
        if str(name or "").strip()
    }
    if not norm_cat and not target_names:
        return []

    all_rows = sorted(
        get_all_service_plans(),
        key=lambda r: (r.get("price_vnd") is None, r.get("price_vnd") or 0),
    )
    all_rows = _exclude_rejected(all_rows, rejected_plans)
    if budget_vnd is not None:
        all_rows = [p for p in all_rows if p.get("price_vnd") is not None and p["price_vnd"] <= budget_vnd]
    if norm_cat and not target_names:
        return [dict(r) for r in all_rows if r["service_category"] == norm_cat]

    matched: list[dict] = []
    for row in all_rows:
        cat_hit = bool(norm_cat and row["service_category"] == norm_cat)
        p_name = strip_vietnamese_tones(row["plan_name"]).strip()
        p_code = strip_vietnamese_tones(row["plan_code"]).strip()
        p_code_space = p_code.replace("_", " ")
        name_hit = p_name in target_names or p_code in target_names or p_code_space in target_names
        if name_hit and (not norm_cat or cat_hit):
            matched.append(dict(row))
    return matched


_CATALOG_RE = re.compile(
    r"\b(?:(?:co|cung cap)\s+(?:(?:nhung|cac)\s+)?(?:nhom\s+)?dich vu(?:\s+chinh)?\s+(?:gi|nao)|"
    r"(?:nhung|cac)\s+(?:nhom\s+)?dich vu(?:\s+chinh)?\s+(?:nao|gi)|"
    r"danh muc dich vu|cung cap nhung gi|gioi thieu (?:ve )?dich vu)\b"
)
_COMBO_RE = re.compile(r"\b(?:combo|ket hop|so sanh|kem theo|dung chung|ca hai|vs)\b")
_MORE_RAM_RE = re.compile(r"\b(?:nhieu ram hon|ram (?:nhieu|cao|lon) hon|tang ram|nang (?:cap )?ram)\b")
_DOMESTIC_RE = re.compile(r"\b(?:vn|viet nam|vietnam|noi dia|trong nuoc|ha noi|hcm)\b")
_COMPUTE = {"CLOUD_VPS", "CLOUD_SERVER"}
_LABELS = {
    "CLOUD_SERVER": "Cloud Server", "CLOUD_VPS": "Cloud VPS",
    "EMAIL_SERVER": "Email Server", "COLOCATION": "Colocation",
    "CLOUD_GPU": "Cloud GPU", "GPU_SERVER": "GPU Server", "CDN": "CDN",
}


_NON_CATALOG_RE = re.compile(r"\b(?:kiem tra|loi|500|502|503|504|nginx|apache|systemctl|tren server|khac phuc|sua loi|timeout)\b")


def is_catalog_overview(norm: str) -> bool:
    if _NON_CATALOG_RE.search(norm):
        return False
    return bool(_CATALOG_RE.search(norm)) and not (_detect_category(norm) or _is_rag_only_service_query(norm))


def is_ram_upgrade(norm: str) -> bool:
    return bool(_MORE_RAM_RE.search(norm))


def is_email_only(norm: str) -> bool:
    return bool(re.search(r"\b(?:e-?mail|mail)\s+server\b", norm) and not _COMBO_RE.search(norm))


def is_web_sizing_request(norm: str) -> bool:
    return bool(
        re.search(r"\b(?:thue|can|tu van|chon)\b", norm)
        and re.search(r"\b(?:server|may chu|vps)\b", norm)
        and re.search(r"\b(?:web|website|trang web)\s+ban hang\b", norm)
        and not re.search(r"\d+\s*(?:gb|vcpu|nguoi|luot|user|ccu)|\b(?:bang gia|gia bao nhieu)\b", norm)
        and parse_vietnamese_budget(norm) is None
    )


def price_operation(norm: str) -> str | None:
    if re.search(r"\b(?:chenh (?:lech|nhau|bao nhieu)|(?:dat|mac|re|cao|thap) hon\b.*\bbao nhieu)\b", norm):
        return "-"
    if re.search(r"\b(?:tong (?:chi phi|tien|gia|cong)|cong lai|tong (?:hai|2) goi)\b", norm) and re.search(
        r"\b(?:(?:hai|2)\s+(?:ma\s+)?goi|ca hai|va|voi)\b|\+", norm
    ):
        return "+"
    return None


def _is_global_vps(plan: dict) -> bool:
    if plan["service_category"] != "CLOUD_VPS":
        return False
    info = strip_vietnamese_tones(f"{plan['plan_code']} {plan['plan_name']} {plan.get('service_details') or ''}")
    return bool(re.search(r"vps_sg_|global|singapore|vps quoc te", info))


def _aliases(plan: dict) -> set[str]:
    code = strip_vietnamese_tones(plan["plan_code"])
    name = strip_vietnamese_tones(plan["plan_name"]).strip()
    aliases = {name, code, code.replace("_", " ")}
    if plan["service_category"] == "CLOUD_VPS" and name.startswith("ssd cloud vps "):
        aliases.add(name.removeprefix("ssd cloud "))
    return aliases


def _exclude_rejected(rows: list[dict], rejected_plans) -> list[dict]:
    rejected = {strip_vietnamese_tones(r).strip() for r in rejected_plans or ()}
    return [p for p in rows if not rejected.intersection(_aliases(p))] if rejected else rows


def _find_plans(rows: list[dict], norm: str) -> list[dict]:
    # Prefer a full name over a short code embedded in it (Cloud Backup - Cloud VPS A).
    hits = []
    for p in rows:
        for alias in _aliases(p):
            if not alias or alias not in norm:
                continue
            for m in re.finditer(rf"(?<![a-z0-9]){re.escape(alias)}(?![a-z0-9])", norm):
                hits.append((m.start(), m.end(), p))
    found = []
    end = 0
    for start, stop, p in sorted(hits, key=lambda hit: (hit[0], -hit[1])):
        if start >= end:
            end = stop
            if p not in found:
                found.append(p)
    return found


def _sources(rows: list[dict]) -> list[dict]:
    return [
        {"file_name": PRICE_LIST_TITLE, "source_page": page, "similarity": 1.0}
        for page in sorted({p.get("source_page") or 1 for p in rows})
    ]


def _direct_result(intent: str, answer: str, evidence: list[dict]) -> dict:
    # Aggregate answers have no individual recommendations. The chat adapter forwards
    # answer directly for planCount == 0, while retaining the source pages.
    return {
        "matched": True, "intentType": intent, "planCount": 0, "plans": [],
        "answer": answer, "sql_direct_answer": answer, "sources": _sources(evidence),
    }


def _plan_result(rows: list[dict], header: str, intent: str = "SQL_PRICING") -> dict:
    if not rows:
        return _direct_result(intent, "Chưa tìm thấy gói phù hợp với các điều kiện đã chọn.", [])
    return {
        "matched": True, "intentType": intent, "planCount": len(rows), "plans": rows,
        "answer": header + "\n" + "\n".join(format_plan_line(p) for p in rows),
        "sources": _sources(rows),
    }


def _catalog_overview(rows: list[dict]) -> dict:
    categories = {p["service_category"] for p in rows}
    ordered = [c for c in _SERVICE_CATEGORIES if c in categories] + sorted(categories.difference(_SERVICE_CATEGORIES))
    lines = [f"168winwin có {len(ordered)} nhóm dịch vụ trong bảng giá hiện hành."]
    for i, cat in enumerate(ordered, 1):
        label = _LABELS.get(cat, cat.replace("_", " ").title())
        if cat == "CLOUD_VPS" and any(_is_global_vps(p) for p in rows):
            label += " (bao gồm Cloud VPS Global)"
        lines.append(f"{i}. {label}")
    lines.append("Bạn có thể tham khảo thêm thông tin về CDN & Streaming trong tài liệu dịch vụ.")
    return _direct_result("CATALOG_OVERVIEW", "\n".join(lines), rows)


def web_sizing_questions(rows: list[dict] | None = None, rejected_plans=None) -> list[str]:
    if rows is None:
        rows = _exclude_rejected(get_all_service_plans(), rejected_plans)
    prices = []
    for cat in ("CLOUD_VPS", "CLOUD_SERVER"):
        amounts = [p["price_vnd"] for p in rows if p["service_category"] == cat
                   and not _is_global_vps(p) and p.get("price_vnd") is not None]
        if amounts:
            prices.append(f"{_LABELS[cat]} từ {format_vnd(min(amounts))}")
    note = f" Giá khởi điểm tham khảo (đ/tháng) — {', '.join(prices)}." if prices else ""
    return [
        f"Ngân sách dự kiến mỗi tháng là bao nhiêu?{note}",
        "Lưu lượng truy cập dự kiến vào giờ cao điểm là bao nhiêu?",
        "Website cần bao nhiêu GB RAM?",
    ]


def _price_calculation(op: str, norm: str, explicit: list[dict], known: list[dict]) -> dict:
    pair = list(explicit)
    for p in known:
        if p not in pair:
            pair.append(p)
    if op == "-" and "re nhat" in norm and len(pair) >= 2 and len(explicit) < 2:
        priced = [p for p in pair if p.get("price_vnd") is not None]
        if len(priced) >= 2:
            # The newest plan is first, even if an older proposal cost more.
            pair = [priced[0], min(priced[1:], key=lambda p: p["price_vnd"])]
    if len(pair) < 2 or len(explicit) > 2:
        return _direct_result("SQL_PRICING", "Bạn cho mình biết tên hoặc mã của hai gói cần tính giá nhé.", [])
    a, b = pair[:2]
    if a.get("price_vnd") is None or b.get("price_vnd") is None:
        return _direct_result("SQL_PRICING", "Chưa có đủ giá niêm yết của cả hai gói để tính.", [a, b])
    if op == "-" and a["price_vnd"] < b["price_vnd"]:
        a, b = b, a
    x, y = a["price_vnd"], b["price_vnd"]
    total = x + y if op == "+" else x - y
    label = "Tổng chi phí" if op == "+" else "Chênh lệch giá"

    def describe(plan: dict) -> str:
        name, code = plan["plan_name"], plan["plan_code"]
        return name if code in name else f"{name} ({code})"

    answer = (
        f"{describe(a)} {op} {describe(b)}\n"
        f"{label} (đ/tháng) = {format_vnd(x)} {op} {format_vnd(y)} = {format_vnd(total)}."
    )
    return _direct_result("SQL_PRICING", answer, [a, b])


# The legacy chat adapter passes only question and effective_query to synchronous
# SQL calls. Keep the turn task-local, single-use and tied to the same message.
_sql_turn = ContextVar("sql_turn", default=None)


def bind_sql_turn(message: str, ctx) -> None:
    _sql_turn.set((message, weakref.ref(ctx)) if ctx is not None else None)


def try_query_service_plans_sql(
    question: str,
    effective_query: str | None = None,
    *,
    service_category: str | None = None,
    budget_vnd: int | None = None,
    rejected_plans: list[str] | None = None,
    last_mentioned_plans: list[str] | None = None,
    ctx=None,
) -> dict:
    """Query the cached SQL catalog, applying turn constraints before ranking or slicing."""
    turn = _sql_turn.get()
    _sql_turn.set(None)
    if ctx is None and turn and turn[0] is question:
        ctx = turn[1]()
    norm = strip_vietnamese_tones(question)
    context_norm = strip_vietnamese_tones(effective_query or question)
    if ctx is not None:
        service_category = service_category or ctx.active_service
        if budget_vnd is None:
            budget_vnd = ctx.budget_vnd
        if rejected_plans is None:
            rejected_plans = ctx.rejected_plans
        if last_mentioned_plans is None:
            last_mentioned_plans = ctx.last_mentioned_plans

    catalog = sorted(get_all_service_plans(), key=lambda p: (p.get("price_vnd") is None, p.get("price_vnd") or 0))
    all_plans = _exclude_rejected(catalog, rejected_plans)
    if is_catalog_overview(norm):
        return _catalog_overview(catalog)
    if is_web_sizing_request(norm) and budget_vnd is None:
        return _direct_result("ASK_MORE_INFO", "\n".join(web_sizing_questions(all_plans)), all_plans)

    op = price_operation(norm)
    explicit = _find_plans(catalog, norm)
    refs = _find_plans(catalog, context_norm) if context_norm != norm else []
    if op:
        if any(p not in all_plans for p in explicit):
            return _direct_result("SQL_PRICING", "Bạn vui lòng chọn hai gói chưa loại để tính giá.", [])
        known = _find_plans(all_plans, ", ".join(strip_vietnamese_tones(n) for n in last_mentioned_plans or []))
        known.extend(p for p in refs if p in all_plans and p not in known)
        if ctx is not None and len(known) < 2:
            for m in reversed(ctx.recent_messages):
                if ctx.context_fence_message_id and int(m.get("message_id") or 0) <= ctx.context_fence_message_id:
                    continue
                if m.get("role") == "user":
                    for p in _find_plans(all_plans, strip_vietnamese_tones(m.get("content"))):
                        if p not in known:
                            known.append(p)
                    if len(known) >= 2:
                        break
        return _price_calculation(op, norm, explicit, known)

    category = _detect_category(norm)
    active = _normalize_category(service_category)
    ext_cats = _detect_all_extended_categories(norm)
    effective_category = category or active or _detect_category(context_norm)
    if ext_cats:
        effective_category = ext_cats[0]
    elif explicit and not category:
        effective_category = explicit[0]["service_category"]
    email_only = is_email_only(norm)
    if email_only:
        effective_category = "EMAIL_SERVER"
        ext_cats = []
    combo = bool(_COMBO_RE.search(norm) and "vps" in norm and "mail" in norm)
    more_ram = is_ram_upgrade(norm) and not ext_cats and (
        not effective_category or effective_category in _COMPUTE or
        (not category and effective_category in {"CLOUD_BACKUP", "CLOUD_STORAGE"})
    )
    current_budget = parse_vietnamese_budget(question)
    budget = current_budget
    if budget is None and (not category or not active or category == active):
        budget = budget_vnd
        if budget is None and context_norm != norm and "ngan sach" in context_norm:
            budget = parse_vietnamese_budget(context_norm.split("ngan sach")[-1])
    domestic = bool(_DOMESTIC_RE.search(norm) or (not category and _DOMESTIC_RE.search(context_norm)))
    if domestic or (more_ram and not re.search(r"\d+\s*(?:gb|g)\b", norm)):
        all_plans = [p for p in all_plans if not _is_global_vps(p)]

    if combo:
        allowed = {"CLOUD_VPS", "EMAIL_SERVER"}
    elif more_ram:
        allowed = _COMPUTE
    elif len(explicit) >= 2 and not email_only and _COMBO_RE.search(norm):
        allowed = {p["service_category"] for p in explicit}
    elif ext_cats:
        allowed = set(ext_cats)
    elif effective_category:
        allowed = {effective_category}
    else:
        allowed = set()
    candidates = [p for p in all_plans if not allowed or p["service_category"] in allowed]
    if "CLOUD_VPS" in ext_cats:
        candidates = [p for p in candidates if p["service_category"] != "CLOUD_VPS" or _is_global_vps(p)]
    in_category = candidates
    if budget is not None:
        candidates = [p for p in candidates if p.get("price_vnd") is not None and p["price_vnd"] <= budget]
    if combo and len(explicit) < 2:
        return _plan_result(candidates, "Các gói Cloud VPS và Email Server", "COMPARE_SERVICE")

    # Use even a rejected reference as a price threshold, never as a recommendation.
    cheaper = re.search(r"\b(?:re|thap|tiet kiem) hon\b", norm)
    higher = re.search(r"\b(?:manh|cao|dat|nang cap) hon\b", norm)
    matched_plans = explicit or refs
    if not matched_plans and last_mentioned_plans and (cheaper or higher or more_ram):
        matched_plans = _find_plans(catalog, strip_vietnamese_tones(last_mentioned_plans[0]))
    if (cheaper or higher) and not more_ram and len(matched_plans) == 1:
        ref = matched_plans[0]
        price = ref.get("price_vnd")
        if price is not None and (not allowed or ref["service_category"] in allowed):
            alts = [
                p for p in candidates if p["service_category"] == ref["service_category"]
                and _is_global_vps(p) == _is_global_vps(ref)
                and p.get("price_vnd") is not None
                and (p["price_vnd"] < price if cheaper else p["price_vnd"] > price)
            ]
            if cheaper:
                alts.reverse()
            return _plan_result(alts[:4], "Các gói rẻ hơn" if cheaper else "Các gói giá cao hơn")

    if more_ram and not re.search(r"\d+\s*(?:gb|g)\b", norm):
        baseline = max(
            (p.get("ram_base_gb") or 0 for p in matched_plans if p["service_category"] in _COMPUTE),
            default=0,
        )
        upgrades = [p for p in candidates if (p.get("ram_base_gb") or 0) > baseline]
        upgrades.sort(key=lambda p: -p["ram_base_gb"])
        result = _plan_result(upgrades[:1], "Gói có nhiều RAM cơ bản nhất trong ngân sách")
        result["ramUpgradeNotice"] = True
        return result

    if matched_plans and not more_ram and (explicit or (current_budget is None and not category and not ext_cats)):
        selected = [p for p in matched_plans if p in candidates]
        if selected:
            if re.search(r"\b(?:dat|cao) nhat\b", norm):
                selected = [max(selected, key=lambda p: p.get("price_vnd") or 0)]
            elif "re nhat" in norm:
                selected = [min(selected, key=lambda p: p.get("price_vnd") or float("inf"))]
            return _plan_result(selected, "Thông tin gói dịch vụ", "COMPARE_SERVICE" if len(selected) > 1 else "SQL_PRICING")

    if ext_cats and not candidates and not any(p["service_category"] in ext_cats and (
        p["service_category"] != "CLOUD_VPS" or _is_global_vps(p)
    ) for p in catalog):
        return {"matched": False}
    if ext_cats and candidates:
        if budget is not None and re.search(r"\b(?:tom tat|vua so|vua hoi)\b", norm):
            known = refs or _find_plans(catalog, strip_vietnamese_tones(", ".join(last_mentioned_plans or [])))
            if any(p["service_category"] in allowed for p in known):
                candidates = [p for p in candidates if p in known]
        limit = 6 if len(ext_cats) == 1 else 3
        rows = []
        for cat in ext_cats:
            rows.extend([p for p in candidates if p["service_category"] == cat][:limit])
        return _plan_result(rows, "Bảng giá " + " & ".join(c.replace("_", " ") for c in ext_cats))
    if not ext_cats and not category and not more_ram and _is_rag_only_service_query(context_norm) and not active:
        return {"matched": False}

    if budget is not None and not candidates:
        cheapest = next((p for p in in_category if p.get("price_vnd") is not None), None)
        answer = f"Chưa có gói phù hợp với ngân sách {format_vnd(budget)} ₫/tháng."
        if cheapest:
            answer += f" Gói thấp nhất là {cheapest['plan_name']} ({format_vnd(cheapest['price_vnd'])} ₫/tháng)."
        result = _direct_result("SQL_PRICING", answer, [cheapest] if cheapest else [])
        result["cheapestPlan"] = cheapest
        return result

    mbps_match = re.search(r"(\d+)\s*mbps", norm)
    if mbps_match and effective_category == "COLOCATION":
        bw = f"trongnuoc{mbps_match.group(1)}mbps"
        rows = [p for p in candidates if bw in re.sub(r"\s+", "", strip_vietnamese_tones(p.get("service_details")))]
        return _plan_result(rows, f"Chỗ đặt máy chủ (Colocation {mbps_match.group(1)}Mbps)")

    user_load = re.search(r"(\d+)\s*(?:nguoi\s*dung|user|ccu|truy\s*cap\s*cung\s*luc)", norm)
    if user_load and effective_category != "EMAIL_SERVER":
        users = int(user_load.group(1))
        if users >= 800:
            min_cpu, max_cpu = 12, 32
        elif users >= 300:
            min_cpu, max_cpu = 10, 12
        elif users >= 100:
            min_cpu, max_cpu = 6, 8
        else:
            min_cpu, max_cpu = 2, 6
        sized = [p for p in candidates if p.get("vcpu")]
        rows = [p for p in sized if min_cpu <= p["vcpu"] <= max_cpu]
        if not rows and effective_category:
            rows = sorted(sized, key=lambda p: -p["vcpu"])
        if rows:
            return _plan_result(rows[:3], f"Các gói tham khảo cho {format_vnd(users)} người dùng đồng thời", "SQL_SIZING")

    # D. Tra cứu theo số nhân vCPU hoặc dung lượng RAM (CTX-04 K1-T6 / K4-T6: hỗ trợ cả 2 trật tự VN)
    cpu_match = (
        re.search(r"(\d+)\s*(?:cores?|vcpu|nhan\s*cpu)", norm)
        or re.search(r"\b(?:vcpu|cpu|core|nhan)\s*(?:len|xuong|khoang|tam|toi\s*thieu|tu|la|thanh|>=|=|:)?\s*(\d+)\b", norm)
    )
    ram_match = (
        re.search(r"(\d+(?:[.,]\d+)?)\s*(?:gb|g)\s*ram", norm)
        or re.search(r"\bram\s*(?:len|xuong|khoang|tam|toi\s*thieu|tu|la|thanh|>=|=|:)?\s*(\d+(?:[.,]\d+)?)\s*(?:gb|g)\b", norm)
    )
    if cpu_match or ram_match:
        cores = int(cpu_match.group(1)) if cpu_match else None
        ram_gb = float(ram_match.group(1).replace(",", ".")) if ram_match else None

        def _ram_total(plan: dict) -> float:
            return float(plan.get("ram_base_gb") or 0) + float(plan.get("ram_bonus_gb") or 0)

        def matches_specs(p: dict) -> bool:
            return (cores is None or p.get("vcpu") == cores) and (ram_gb is None or _ram_total(p) >= ram_gb)

        filtered = [p for p in candidates if matches_specs(p)]
        if effective_category == "CLOUD_VPS" and not more_ram and ram_gb and not cores and not any(
            not _is_global_vps(p) for p in filtered
        ):
            servers = [
                p for p in all_plans if p["service_category"] == "CLOUD_SERVER" and matches_specs(p)
                and (budget is None or (p.get("price_vnd") is not None and p["price_vnd"] <= budget))
            ]
            if servers or filtered:
                max_ram = max((p.get("ram_base_gb") or 0 for p in all_plans
                               if p["service_category"] == "CLOUD_VPS" and not _is_global_vps(p)), default=0)
                note = f"Trong các gói khả dụng, VPS nội địa có tối đa {max_ram:g}GB RAM cơ bản. " if max_ram else ""
                result = _plan_result(servers[:3] + filtered, note + f"Các lựa chọn từ {ram_gb:g}GB RAM")
                result["ramUpgradeNotice"] = True
                return result
        if more_ram and ram_gb and not filtered and budget is not None:
            # Explain the shortfall without recommending an over-budget plan.
            higher = [p for p in in_category if matches_specs(p) and p.get("price_vnd") is not None]
            ceiling = max(
                (p.get("ram_base_gb") or 0 for p in in_category
                 if p["service_category"] == "CLOUD_VPS" and not _is_global_vps(p)),
                default=0,
            )
            if higher and ceiling:
                names = ", ".join(p["plan_name"] for p in higher[:3])
                answer = (
                    f"VPS nội địa có tối đa {ceiling:g}GB RAM cơ bản. "
                    f"Các gói đạt {ram_gb:g}GB RAM như {names} đều vượt ngân sách."
                )
                result = _direct_result("SQL_PRICING", answer, in_category)
                result["cheapestPlan"] = higher[0]
                result["ramUpgradeNotice"] = True
                return result
        return _plan_result(filtered, "Các gói máy chủ khớp cấu hình")

    if budget is not None:
        label = " / ".join(c.replace("_", " ") for c in sorted(allowed)) or "dịch vụ"
        return _plan_result(
            candidates,
            f"{len(candidates)} gói {label} không quá {format_vnd(budget)} ₫/tháng, theo giá tăng dần",
        )

    has_price_cue = re.search(r"\b(gia|bang\s*gia|bao\s*nhieu|duoi|re\s*nhat|cac\s*goi|chi\s*phi|muc\s*gia)\b", norm)
    is_tech_rag_question = re.search(
        r"\b(khac\s*gi|cong\s*nghe|luu\s*tru|du\s*phong|su\s*co|phuc\s*hoi|failover|ban\s*ghi|xac\s*thuc|spf|dkim|hoan\s*tien|chuyen\s*du\s*lieu|backup|openstack|ceph|uu\s*dai|khuyen\s*mai|12\s*thang|giao\s*thuc|kubernetes|k8s)\b",
        norm,
    )
    if effective_category and (has_price_cue or email_only or rejected_plans) and not is_tech_rag_question:
        return _plan_result(candidates, f"Bảng giá {effective_category.replace('_', ' ')} theo giá tăng dần")
    return {"matched": False}


def try_query_customer_contract_sql(question: str) -> dict:
    """Tra cứu thông tin hợp đồng khi khách cung cấp đồng thời Mã hợp đồng (HNSV... / HD...) và Số điện thoại."""
    norm = strip_vietnamese_tones(question)
    code_match = re.search(r"\b(?:HD[-_])?(HNSV\d{4,10}|HD[-_]?[A-Z0-9]{3,12})\b", question.upper())
    has_explicit_contract_lookup = bool(
        re.search(
            r"\b(?:kiem\s*tra|tra\s*cuu|xem|hieu\s*luc|thoi\s*han|gia\s*han)\b.{0,24}\b(?:hop\s*dong|ma\s*hd)\b"
            r"|\b(?:hop\s*dong|ma\s*hd)\b.{0,24}\b(?:con\s+hieu\s*luc|het\s*han|den\s+khi\s+nao|ma\s+la|cua\s+toi)\b",
            norm,
        )
    )

    if not code_match and not has_explicit_contract_lookup:
        return {"matched": False}

    text_without_code = question
    if code_match:
        text_without_code = re.sub(re.escape(code_match.group(0)), " ", question, flags=re.IGNORECASE)

    compact_phone = re.sub(r"[\s.\-()]", "", text_without_code)
    phone_match = re.search(r"(?:0|\+84)\d{8,10}", compact_phone)

    if not code_match or not phone_match:
        return {
            "matched": True,
            "intentType": "CONTRACT_AUTH_REQUIRED",
            "answer": (
                "Để bảo mật và tra cứu chính xác thông tin hợp đồng, vui lòng cung cấp đồng thời "
                "**Mã hợp đồng** (ví dụ: `HNSV260101`) kèm **Số điện thoại** đã đăng ký."
            ),
            "sources": [],
        }

    contract_code = code_match.group(1).strip().upper()
    raw_phone = phone_match.group(0)
    normalized_phone = "0" + raw_phone[3:] if raw_phone.startswith("+84") else raw_phone

    row = None
    try:
        with get_connection() as conn:
            with conn.cursor() as cur:
                try:
                    cur.execute(
                        """
                        SELECT
                            c.contract_code,
                            c.customer_name,
                            c.customer_phone,
                            c.plan_code,
                            p.plan_name,
                            c.service_summary,
                            c.start_date,
                            c.end_date,
                            c.billing_cycle,
                            c.total_amount,
                            c.status,
                            c.notes
                        FROM customer_contracts c
                        LEFT JOIN service_plans p ON c.plan_code = p.plan_code
                        WHERE UPPER(c.contract_code) = %s
                          AND REGEXP_REPLACE(c.customer_phone, '[^0-9]', '', 'g') = %s
                        LIMIT 1;
                        """,
                        (contract_code, normalized_phone),
                    )
                    row = cur.fetchone()
                except Exception:
                    conn.rollback()
                    cur.execute(
                        """
                        SELECT
                            contract_code,
                            customer_name,
                            customer_phone,
                            plan_code,
                            service_summary,
                            start_date,
                            end_date,
                            billing_cycle,
                            total_amount,
                            status,
                            notes
                        FROM customer_contracts;
                        """
                    )
                    raw_rows = cur.fetchall() or []
                    plan_name_by_code = {p["plan_code"]: p["plan_name"] for p in get_all_service_plans()}
                    for rr in raw_rows:
                        r_code = str(rr[0] or "").strip().upper()
                        r_phone = re.sub(r"[^0-9]", "", str(rr[2] or ""))
                        if r_phone.startswith("84") and len(r_phone) >= 10:
                            r_phone = "0" + r_phone[2:]
                        if r_code == contract_code and r_phone == normalized_phone:
                            row = (
                                rr[0],
                                rr[1],
                                rr[2],
                                rr[3],
                                plan_name_by_code.get(rr[3], rr[3]),
                                rr[4],
                                rr[5],
                                rr[6],
                                rr[7],
                                rr[8],
                                rr[9],
                                rr[10],
                            )
                            break
    except Exception:
        row = None

    if not row:
        return {
            "matched": True,
            "intentType": "CONTRACT_NOT_FOUND",
            "answer": (
                f"Không tìm thấy hợp đồng mã **{contract_code}** khớp với số điện thoại **{normalized_phone}**. "
                "Vui lòng kiểm tra lại thông tin hoặc để lại số liên hệ để kỹ thuật viên hỗ trợ."
            ),
            "sources": [],
        }

    (
        db_code,
        customer_name,
        _db_phone,
        plan_code,
        plan_name,
        service_summary,
        start_date,
        end_date,
        billing_cycle,
        total_amount,
        status,
        notes,
    ) = row

    status_map = {
        "active": "Đang hoạt động",
        "expiring_soon": "Sắp hết hạn",
        "expired": "Đã hết hạn (Tạm khóa chờ gia hạn)",
        "cancelled": "Đã hủy",
    }
    cycle_map = {
        "monthly": "Hàng tháng",
        "quarterly": "3 tháng/lần",
        "semi_annual": "6 tháng/lần",
        "yearly": "12 tháng/lần",
    }

    status_label = status_map.get(status, status)
    cycle_label = cycle_map.get(billing_cycle, billing_cycle)
    amount_str = format_vnd(total_amount or 0)
    plan_display = f"{plan_name} ({plan_code})" if plan_name else (plan_code or "Dịch vụ theo hợp đồng")
    start_str = start_date.strftime("%d/%m/%Y") if hasattr(start_date, "strftime") else str(start_date)
    end_str = end_date.strftime("%d/%m/%Y") if hasattr(end_date, "strftime") else str(end_date)

    answer_lines = [
        f"Thông tin hợp đồng **{db_code}** của **{customer_name}**:",
        f"- **Gói dịch vụ:** {plan_display}",
        f"- **Chi tiết bàn giao:** {service_summary or 'Theo gói tiêu chuẩn'}",
        f"- **Thời hạn hiệu lực:** {start_str} – {end_str} ({cycle_label})",
        f"- **Tổng giá trị hợp đồng:** {amount_str} VNĐ",
        f"- **Trạng thái:** {status_label}",
    ]
    if notes:
        answer_lines.append(f"- **Ghi chú:** {notes}")

    return {
        "matched": True,
        "intentType": "CONTRACT_LOOKUP",
        "answer": "\n".join(answer_lines),
        "sources": [
            {
                "file_name": "CSDL Hợp đồng Khách hàng (PostgreSQL)",
                "source_page": 1,
                "score": 1.0,
                "text": f"Hợp đồng {db_code} - {customer_name} - {plan_display}",
            }
        ],
    }

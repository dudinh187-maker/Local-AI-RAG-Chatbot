import csv
import re
import unicodedata
from pathlib import Path
from psycopg.rows import dict_row
from backend.core.fast_cache import SQL_PLANS_CACHE
from backend.database.connection import get_connection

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


def _has_whole_phrase(haystack: str, needle: str) -> bool:
    if not needle:
        return False
    escaped = re.escape(needle)
    return bool(re.search(rf"(^|[^a-z0-9]){escaped}($|[^a-z0-9])", haystack))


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
    if norm_cat and not target_names:
        return [dict(r) for r in all_rows if r["service_category"] == norm_cat]

    matched: list[dict] = []
    for row in all_rows:
        cat_hit = bool(norm_cat and row["service_category"] == norm_cat)
        p_name = strip_vietnamese_tones(row["plan_name"]).strip()
        p_code = strip_vietnamese_tones(row["plan_code"]).strip()
        p_code_space = p_code.replace("_", " ")
        name_hit = p_name in target_names or p_code in target_names or p_code_space in target_names
        if cat_hit or name_hit:
            matched.append(dict(row))
    return matched


def try_query_service_plans_sql(question: str, effective_query: str | None = None) -> dict:
    """
    Thực thi truy vấn gói dịch vụ trên service_plans (tận dụng SQL_PLANS_CACHE < 5ms).
    Hỗ trợ đủ 9 nhóm dịch vụ khi DB có dữ liệu; tự động nhường RAG nếu DB ở bộ 20 gói cơ bản.
    """
    effective = effective_query or question
    norm = strip_vietnamese_tones(question)
    context_norm = strip_vietnamese_tones(effective)

    all_plans = sorted(
        get_all_service_plans(),
        key=lambda r: (r.get("price_vnd") is None, r.get("price_vnd") or 0),
    )

    # A. Tra cứu tên gói hoặc mã gói cụ thể (hỗ trợ 1 hoặc nhiều gói để so sánh; pre-check substring O(1) cho quy mô 1.000+ gói)
    def find_plans(target_str: str) -> list[dict]:
        found = []
        for p in all_plans:
            p_norm = strip_vietnamese_tones(p["plan_name"])
            code_raw = strip_vietnamese_tones(p["plan_code"])
            code_space = code_raw.replace("_", " ")
            if p_norm in target_str and _has_whole_phrase(target_str, p_norm):
                found.append(p)
            elif len(code_space) >= 4 and code_space in target_str and _has_whole_phrase(target_str, code_space):
                found.append(p)
            elif len(code_raw) >= 4 and code_raw in target_str and _has_whole_phrase(target_str, code_raw):
                found.append(p)
        return found

    matched_plans = find_plans(norm) or (find_plans(context_norm) if context_norm != norm else [])
    if matched_plans:
        # CTX-04 (K2-T5): If user asks for a cheaper/stronger alternative relative to the referenced plan(s),
        # return OTHER plans in the same category with strictly lower/higher price_vnd instead of repeating ref_plan.
        wants_cheaper = bool(re.search(r"\b(re\s+hon|thap\s+hon|tiet\s+kiem\s+hon)\b", norm))
        wants_higher = bool(re.search(r"\b(manh\s+hon|cao\s+hon|dat\s+hon|nang\s+cap\s+hon|cau\s+hinh\s+cao\s+hon)\b", norm))
        if (wants_cheaper or wants_higher) and len(matched_plans) == 1 and matched_plans[0].get("price_vnd") is not None:
            ref_plan = matched_plans[0]
            ref_price = int(ref_plan["price_vnd"])
            ref_cat = ref_plan["service_category"]
            if wants_cheaper:
                alts = [
                    p for p in all_plans
                    if p["service_category"] == ref_cat
                    and p.get("price_vnd") is not None
                    and int(p["price_vnd"]) < ref_price
                    and p["plan_code"] != ref_plan["plan_code"]
                ]
                alts.sort(key=lambda x: -int(x["price_vnd"]))
                label = f"các gói {ref_cat.replace('_', ' ')} rẻ hơn {ref_plan['plan_name']} ({format_vnd(ref_price)} ₫/tháng)"
            else:
                alts = [
                    p for p in all_plans
                    if p["service_category"] == ref_cat
                    and p.get("price_vnd") is not None
                    and int(p["price_vnd"]) > ref_price
                    and p["plan_code"] != ref_plan["plan_code"]
                ]
                alts.sort(key=lambda x: int(x["price_vnd"]))
                label = f"các gói {ref_cat.replace('_', ' ')} cao hơn {ref_plan['plan_name']} ({format_vnd(ref_price)} ₫/tháng)"
            if alts:
                pages = sorted({p["source_page"] for p in alts[:4]})
                return {
                    "matched": True,
                    "intentType": "SQL_PRICING",
                    "planCount": len(alts[:4]),
                    "plans": [dict(p) for p in alts[:4]],
                    "answer": f"Danh sách {label}:\n" + "\n".join(format_plan_line(p) for p in alts[:4]),
                    "sources": [
                        {
                            "file_name": "service_plans (SQL) · bang_gia_cloud_vps.pdf",
                            "source_page": pg,
                            "similarity": 0.99,
                        }
                        for pg in pages
                    ],
                }
        pages = sorted({p["source_page"] for p in matched_plans})
        header = (
            "Thông tin các gói dịch vụ từ CSDL:"
            if len(matched_plans) > 1
            else f"Thông tin chi tiết gói {matched_plans[0]['plan_name']} từ CSDL:"
        )
        return {
            "matched": True,
            "intentType": "COMPARE_SERVICE" if len(matched_plans) > 1 else "SQL_PRICING",
            "planCount": len(matched_plans),
            "plans": [dict(p) for p in matched_plans],
            "answer": f"{header}\n" + "\n".join(format_plan_line(p) for p in matched_plans),
            "sources": [
                {
                    "file_name": "service_plans (SQL) · bang_gia_cloud_vps.pdf",
                    "source_page": pg,
                    "similarity": 1.0,
                }
                for pg in pages
            ],
        }

    # A2. Các dịch vụ mở rộng (Cloud GPU, GPU Server, VPS Global/Singapore, Dedicated, Storage, Backup, CDN):
    # Hỗ trợ cả truy vấn đa nhóm (VD: "Dedicated Server và GPU Server") & lọc theo trần ngân sách nếu có; tự động nhường RAG nếu DB không có gói thuộc nhóm đó.
    ext_cats = _detect_all_extended_categories(norm) or (
        _detect_all_extended_categories(context_norm) if context_norm != norm else []
    )
    if ext_cats and _is_rag_only_service_query(norm):
        ext_budget = parse_vietnamese_budget(question)
        has_ext_budget_filter = ext_budget is not None and bool(
            re.search(r"\b(duoi|toi\s+da|ngan\s+sach|tam|khoang|<=)\b", norm)
        )
        ext_rows: list[dict] = []
        ext_all_in_cat: list[dict] = []
        per_cat_limit = 6 if len(ext_cats) == 1 else 3
        for ec in ext_cats:
            ec_rows = [
                p
                for p in all_plans
                if p["service_category"] == ec
                and (
                    ec != "CLOUD_VPS"
                    or "global" in strip_vietnamese_tones(p.get("plan_name") or "")
                    or "singapore" in strip_vietnamese_tones(p.get("service_details") or "")
                )
            ]
            ext_all_in_cat.extend(ec_rows)
            if has_ext_budget_filter:
                ec_rows = [
                    p for p in ec_rows
                    if p.get("price_vnd") is not None and int(p["price_vnd"]) <= int(ext_budget)
                ]
            ext_rows.extend(ec_rows[:per_cat_limit])
        if has_ext_budget_filter and ext_all_in_cat and not ext_rows:
            cat_title = " & ".join(ec.replace("_", " ") for ec in ext_cats)
            priced = [p for p in ext_all_in_cat if p.get("price_vnd") is not None]
            cheapest = min(priced, key=lambda p: int(p["price_vnd"])) if priced else None
            extra = (
                f" Gói có giá niêm yết thấp nhất hiện là {cheapest['plan_name']} ({format_vnd(cheapest['price_vnd'])} ₫/tháng)."
                if cheapest
                else " Các gói thuộc nhóm này hiện áp dụng hình thức liên hệ báo giá theo cấu hình thực tế."
            )
            return {
                "matched": True,
                "intentType": "SQL_PRICING",
                "planCount": 0,
                "plans": [],
                "cheapestPlan": dict(cheapest) if cheapest else None,
                "answer": f"Hiện tại chưa có gói {cat_title} nào niêm yết dưới mức ngân sách {format_vnd(ext_budget)} ₫/tháng.{extra}",
                "sources": [
                    {
                        "file_name": "service_plans (SQL) · bang_gia_cloud_vps.pdf",
                        "source_page": ext_all_in_cat[0]["source_page"],
                        "similarity": 0.94,
                    }
                ],
            }
        if ext_rows and re.search(r"\b(gia|bang\s*gia|bao\s*nhieu|goi|cau\s*hinh|thong\s*so|duoi|so\s*sanh|xem)\b", norm):
            cat_title = " & ".join(ec.replace("_", " ") for ec in ext_cats)
            pages = sorted({p["source_page"] for p in ext_rows})
            return {
                "matched": True,
                "intentType": "SQL_PRICING",
                "planCount": len(ext_rows),
                "plans": [dict(p) for p in ext_rows[:6]],
                "answer": f"Bảng giá {cat_title} hiện hành trong CSDL ({len(ext_rows)} gói tiêu biểu):\n"
                + "\n".join(format_plan_line(p) for p in ext_rows[:6]),
                "sources": [
                    {
                        "file_name": "service_plans (SQL) · bang_gia_cloud_vps.pdf",
                        "source_page": pg,
                        "similarity": 0.96,
                    }
                    for pg in pages
                ],
            }
        return {"matched": False}

    if _is_rag_only_service_query(norm) or (
        _detect_category(norm) is None and _is_rag_only_service_query(context_norm)
    ):
        return {"matched": False}

    # B. Tra cứu băng thông Colocation (VD: "Colocation 300Mbps")
    mbps_match = re.search(r"(\d+)\s*mbps", norm)
    if mbps_match and any(k in context_norm for k in ("colo", "cho dat", "rack")):
        bw = f"{mbps_match.group(1)}mbps"
        bw_matches = [
            p
            for p in all_plans
            if p["service_category"] == "COLOCATION"
            and f"trongnuoc{bw}"
            in re.sub(r"\s+", "", strip_vietnamese_tones(p.get("service_details") or ""))
        ]
        if bw_matches:
            pages = sorted({p["source_page"] for p in bw_matches})
            return {
                "matched": True,
                "intentType": "SQL_PRICING",
                "planCount": len(bw_matches),
                "plans": [dict(p) for p in bw_matches],
                "answer": f"Kết quả tra cứu gói Chỗ đặt máy chủ (Colocation {mbps_match.group(1)}Mbps):\n"
                + "\n".join(format_plan_line(p) for p in bw_matches),
                "sources": [
                    {
                        "file_name": "service_plans (SQL) · bang_gia_cloud_vps.pdf",
                        "source_page": pg,
                        "similarity": 0.98,
                    }
                    for pg in pages
                ],
            }

    category = _detect_category(norm)
    effective_category = category or (_detect_category(context_norm) if context_norm != norm else None)

    # C. Tư vấn cấu hình theo tải người dùng đồng thời (Test #13 & CTX-04 K1-T2)
    user_load = re.search(r"(\d+)\s*(?:nguoi\s*dung|user|ccu|truy\s*cap\s*cung\s*luc)", norm)
    if user_load:
        users = int(user_load.group(1))
        if users >= 800:
            min_cpu, max_cpu = 12, 32
        elif users >= 300:
            min_cpu, max_cpu = 10, 12
        elif users >= 100:
            min_cpu, max_cpu = 6, 8
        else:
            min_cpu, max_cpu = 2, 6

        # Respect explicit/effective service_category first (e.g., Cloud VPS must stay Cloud VPS if available)
        cat_candidates = [p for p in all_plans if not effective_category or p["service_category"] == effective_category]
        rec_rows = [
            p
            for p in cat_candidates
            if p.get("vcpu") is not None and min_cpu <= int(p["vcpu"]) <= max_cpu
        ][:3]
        if not rec_rows and effective_category and cat_candidates:
            # Pick highest-vCPU plans within the requested category instead of switching category silently
            sized_cat = [p for p in cat_candidates if p.get("vcpu") is not None]
            sized_cat.sort(key=lambda p: (-int(p["vcpu"]), int(p.get("price_vnd") or 0)))
            rec_rows = sized_cat[:3]
        if not rec_rows:
            rec_rows = [
                p
                for p in all_plans
                if p.get("vcpu") is not None and min_cpu <= int(p["vcpu"]) <= max_cpu
            ][:3]
        if rec_rows:
            return {
                "matched": True,
                "intentType": "SQL_SIZING",
                "planCount": len(rec_rows),
                "plans": [dict(p) for p in rec_rows],
                "answer": (
                    f"Với tải khoảng {format_vnd(users)} người dùng đồng thời, các gói cấu hình "
                    f"phù hợp trong CSDL:\n"
                    + "\n".join(format_plan_line(p) for p in rec_rows)
                ),
                "sources": [
                    {
                        "file_name": "service_plans (SQL) · bang_gia_cloud_vps.pdf",
                        "source_page": rec_rows[0]["source_page"],
                        "similarity": 0.95,
                    }
                ],
            }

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

        filtered = [
            p
            for p in all_plans
            if (not effective_category or p["service_category"] == effective_category)
            and (cores is None or p.get("vcpu") == cores)
            and (ram_gb is None or _ram_total(p) >= ram_gb)
        ]
        note_prefix = ""
        ram_upgrade_notice = False
        if effective_category == "CLOUD_VPS" and ram_gb is not None and cores is None:
            def _is_global_vps(plan: dict) -> bool:
                code = str(plan.get("plan_code") or "").upper()
                name = strip_vietnamese_tones(str(plan.get("plan_name") or "")).lower()
                return "VPS_SG_" in code or "global" in name

            domestic_vps_matches = [p for p in filtered if not _is_global_vps(p)]
            if not domestic_vps_matches:
                # SSD Cloud VPS nội địa tối đa 5GB RAM (+1GB khi đăng ký 12 tháng = 6GB).
                # Bổ sung gợi ý Cloud Server nội địa đạt >= ram_gb kèm VPS Global để không bị kẹt ở lựa chọn Singapore vượt ngân sách.
                cloud_server_matches = [
                    p
                    for p in all_plans
                    if p.get("service_category") == "CLOUD_SERVER"
                    and (cores is None or p.get("vcpu") == cores)
                    and _ram_total(p) >= ram_gb
                ]
                cloud_server_matches.sort(key=lambda p: (int(p.get("price_vnd") or 10**12), str(p.get("plan_code") or "")))
                combined: list[dict] = list(cloud_server_matches[:3])
                seen_codes = {str(p.get("plan_code") or "") for p in combined}
                for p in filtered:
                    code = str(p.get("plan_code") or "")
                    if code not in seen_codes:
                        combined.append(p)
                        seen_codes.add(code)
                if combined:
                    filtered = combined
                    ram_upgrade_notice = True
                    note_prefix = (
                        f"Dòng SSD Cloud VPS nội địa (Hà Nội/TP.HCM) hiện tối đa 5GB RAM (+1GB khi đăng ký 12 tháng). "
                        f"Để nâng cấp lên tối thiểu {ram_gb:g}GB RAM, bạn có thể tham khảo các gói sau:\n"
                    )
        if not filtered and effective_category and ram_gb is not None:
            # Never dump a 1GB VPS when the user explicitly asked for 8GB RAM!
            cross_cat = [
                p for p in all_plans
                if (cores is None or p.get("vcpu") == cores)
                and _ram_total(p) >= ram_gb
            ]
            if cross_cat:
                filtered = cross_cat
                ram_upgrade_notice = True
                note_prefix = (
                    f"Nhóm {effective_category.replace('_', ' ')} hiện chưa có gói đạt tối thiểu "
                    f"{ram_gb:g}GB RAM. Bạn có thể tham khảo các gói máy chủ khác đáp ứng mức RAM này:\n"
                )
            else:
                return {
                    "matched": True,
                    "intentType": "SQL_PRICING",
                    "planCount": 0,
                    "plans": [],
                    "answer": f"Hiện tại chưa tìm thấy gói cấu hình sẵn nào đạt tối thiểu {ram_gb:g}GB RAM trong bảng giá chuẩn. Vui lòng liên hệ để được tư vấn nâng cấp tùy chỉnh.",
                    "sources": [],
                }
        if filtered:
            return {
                "matched": True,
                "intentType": "SQL_PRICING",
                "planCount": len(filtered),
                "plans": [dict(p) for p in filtered],
                "ramUpgradeNotice": ram_upgrade_notice,
                "answer": (note_prefix or "Các gói máy chủ khớp cấu hình trong CSDL:\n")
                + "\n".join(format_plan_line(p) for p in filtered[:6]),
                "sources": [
                    {
                        "file_name": "service_plans (SQL) · bang_gia_cloud_vps.pdf",
                        "source_page": filtered[0]["source_page"],
                        "similarity": 0.98,
                    }
                ],
            }

    # E. Lọc gói dịch vụ theo trần ngân sách (US-01)
    budget = parse_vietnamese_budget(question)
    has_price_cue = budget is not None or bool(
        re.search(r"\b(gia|bang\s*gia|bao\s*nhieu(?:\s*tien)?|duoi|re\s*nhat|cac\s*goi|chi\s*phi|muc\s*gia)\b", norm)
    )
    if budget is not None:
        target_cat = effective_category
        rows = [
            p
            for p in all_plans
            if p.get("price_vnd") is not None
            and int(p["price_vnd"]) <= budget
            and (not target_cat or p["service_category"] == target_cat)
        ]
        if not rows:
            cheapest = next(
                (
                    p
                    for p in all_plans
                    if p.get("price_vnd") is not None and (not target_cat or p["service_category"] == target_cat)
                ),
                None,
            )
            extra = (
                f" Gói thấp nhất của nhóm này đang là {cheapest['plan_name']} "
                f"({format_vnd(cheapest['price_vnd'])} ₫/tháng)."
                if cheapest
                else ""
            )
            return {
                "matched": True,
                "intentType": "SQL_PRICING",
                "planCount": 0,
                "plans": [],
                "cheapestPlan": dict(cheapest) if cheapest else None,
                "answer": f"Hiện tại không có gói {target_cat or 'dịch vụ'} nào dưới mức ngân sách {format_vnd(budget)} ₫/tháng.{extra}",
                "sources": [
                    {
                        "file_name": "service_plans (SQL) · bang_gia_cloud_vps.pdf",
                        "source_page": cheapest["source_page"],
                        "similarity": 0.9,
                    }
                ]
                if cheapest
                else [],
            }

        cat_label = target_cat.replace("_", " ") if target_cat else "dịch vụ"
        return {
            "matched": True,
            "intentType": "SQL_PRICING",
            "planCount": len(rows),
            "plans": [dict(p) for p in rows],
            "answer": f"Danh sách đầy đủ {len(rows)} gói {cat_label} thỏa mãn ngân sách dưới {format_vnd(budget)} ₫/tháng:\n"
            + "\n".join(format_plan_line(p) for p in rows[:6]),
            "sources": [
                {
                    "file_name": "service_plans (SQL) · bang_gia_cloud_vps.pdf",
                    "source_page": rows[0]["source_page"],
                    "similarity": 0.99,
                }
            ],
        }

    # F. Tổng quan bảng giá theo nhóm dịch vụ (khi hỏi giá/gói mà không phải câu hỏi kỹ thuật RAG)
    is_tech_rag_question = bool(
        re.search(
            r"\b(khac\s*gi|cong\s*nghe|luu\s*tru|du\s*phong|su\s*co|phuc\s*hoi|failover|ban\s*ghi|xac\s*thuc|spf|dkim|hoan\s*tien|chuyen\s*du\s*lieu|backup|openstack|ceph|uu\s*dai|khuyen\s*mai|12\s*thang|giao\s*thuc|kubernetes|k8s)\b",
            norm,
        )
    )
    if effective_category and has_price_cue and not is_tech_rag_question:
        cat_rows = [p for p in all_plans if p["service_category"] == effective_category]
        if cat_rows:
            return {
                "matched": True,
                "intentType": "SQL_PRICING",
                "planCount": len(cat_rows),
                "plans": [dict(p) for p in cat_rows],
                "answer": f"Bảng giá {effective_category.replace('_', ' ')} hiện hành trong CSDL ({len(cat_rows)} gói):\n"
                + "\n".join(format_plan_line(p) for p in cat_rows),
                "sources": [
                    {
                        "file_name": "service_plans (SQL) · bang_gia_cloud_vps.pdf",
                        "source_page": cat_rows[0]["source_page"],
                        "similarity": 0.96,
                    }
                ],
            }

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

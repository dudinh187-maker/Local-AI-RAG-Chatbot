import re
import unicodedata
from psycopg.rows import dict_row
from backend.services.db_runtime import get_connection


def strip_vietnamese_tones(text: str) -> str:
    norm = unicodedata.normalize("NFD", str(text or ""))
    stripped = "".join(ch for ch in norm if unicodedata.category(ch) != "Mn")
    return stripped.replace("đ", "d").replace("Đ", "D").lower()


def format_vnd(amount: int | float) -> str:
    return f"{int(round(amount)):,}".replace(",", ".")


def format_plan_line(plan: dict) -> str:
    parts = [f"• {plan['plan_name']} (Mã: {plan['plan_code']}): {format_vnd(plan['price_vnd'])} ₫/tháng"]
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


def _detect_category(norm_str: str) -> str | None:
    if "email" in norm_str or "mail" in norm_str:
        return "EMAIL_SERVER"
    if "colo" in norm_str or "cho dat" in norm_str:
        return "COLOCATION"
    if "vps" in norm_str:
        return "CLOUD_VPS"
    if "cloud server" in norm_str or "cloud" in norm_str:
        return "CLOUD_SERVER"
    return None


def get_all_service_plans() -> list[dict]:
    with get_connection() as conn:
        with conn.cursor(row_factory=dict_row) as cur:
            cur.execute("SELECT * FROM service_plans ORDER BY service_category, price_vnd ASC;")
            rows = cur.fetchall()
            for r in rows:
                r["price_vnd"] = int(r["price_vnd"])
            return rows


def try_query_service_plans_sql(question: str, effective_query: str | None = None) -> dict:
    """
    Thực thi Parameterized SQL trên bảng service_plans đáp ứng US-01.
    Trả về {"matched": False} nếu câu hỏi là kiến thức kỹ thuật/chính sách cần chuyển cho RAG Python.
    """
    effective = effective_query or question
    norm = strip_vietnamese_tones(question)
    context_norm = strip_vietnamese_tones(effective)

    with get_connection() as conn:
        with conn.cursor(row_factory=dict_row) as cur:
            cur.execute("SELECT * FROM service_plans ORDER BY price_vnd ASC;")
            all_plans = cur.fetchall()

            def find_plans(target_str: str) -> list[dict]:
                found = []
                for p in all_plans:
                    p_norm = strip_vietnamese_tones(p["plan_name"])
                    code_space = strip_vietnamese_tones(p["plan_code"]).replace("_", " ")
                    code_raw = strip_vietnamese_tones(p["plan_code"])
                    if (
                        _has_whole_phrase(target_str, p_norm)
                        or (len(code_space) >= 4 and _has_whole_phrase(target_str, code_space))
                        or (len(code_raw) >= 4 and _has_whole_phrase(target_str, code_raw))
                    ):
                        found.append(p)
                return found

            matched_plans = find_plans(norm) or (find_plans(context_norm) if context_norm != norm else [])
            if matched_plans:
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

                cur.execute(
                    """
                    SELECT * FROM service_plans
                    WHERE vcpu >= %s AND vcpu <= %s
                    ORDER BY price_vnd ASC
                    LIMIT 3;
                    """,
                    (min_cpu, max_cpu),
                )
                rec_rows = cur.fetchall()
                if rec_rows:
                    return {
                        "matched": True,
                        "intentType": "SQL_SIZING",
                        "planCount": len(rec_rows),
                        "answer": (
                            f"Với tải khoảng {format_vnd(users)} người dùng đồng thời, các gói cấu hình "
                            f"{min_cpu}–{max_cpu} vCPU phù hợp trong CSDL:\n"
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

            category = _detect_category(norm)

            cpu_match = re.search(r"(\d+)\s*(?:cores?|vcpu|nhan\s*cpu)", norm)
            ram_match = re.search(r"(\d+(?:[.,]\d+)?)\s*gb\s*ram", norm)
            if cpu_match or ram_match:
                cores = int(cpu_match.group(1)) if cpu_match else None
                ram_gb = float(ram_match.group(1).replace(",", ".")) if ram_match else None
                filtered = [
                    p
                    for p in all_plans
                    if (not category or p["service_category"] == category)
                    and (cores is None or p.get("vcpu") == cores)
                    and (ram_gb is None or float(p.get("ram_base_gb") or 0) >= ram_gb)
                ]
                if filtered:
                    return {
                        "matched": True,
                        "intentType": "SQL_PRICING",
                        "planCount": len(filtered),
                        "answer": "Các gói máy chủ khớp cấu hình trong CSDL:\n"
                        + "\n".join(format_plan_line(p) for p in filtered[:6]),
                        "sources": [
                            {
                                "file_name": "service_plans (SQL) · bang_gia_cloud_vps.pdf",
                                "source_page": filtered[0]["source_page"],
                                "similarity": 0.98,
                            }
                        ],
                    }

            budget = parse_vietnamese_budget(question)
            has_price_cue = budget is not None or bool(
                re.search(r"\b(gia|bang\s*gia|bao\s*nhieu\s*tien|duoi|re\s*nhat|cac\s*goi)\b", norm)
            )
            if budget is not None:
                target_cat = category or _detect_category(context_norm)
                if target_cat:
                    cur.execute(
                        """
                        SELECT * FROM service_plans
                        WHERE service_category = %s AND price_vnd <= %s
                        ORDER BY price_vnd ASC;
                        """,
                        (target_cat, budget),
                    )
                else:
                    cur.execute(
                        """
                        SELECT * FROM service_plans
                        WHERE price_vnd <= %s
                        ORDER BY price_vnd ASC;
                        """,
                        (budget,),
                    )
                rows = cur.fetchall()
                if not rows:
                    cheapest = next(
                        (p for p in all_plans if not target_cat or p["service_category"] == target_cat),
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

            is_tech_rag_question = bool(
                re.search(
                    r"\b(khac\s*gi|cong\s*nghe|luu\s*tru|du\s*phong|su\s*co|phuc\s*hoi|failover|ban\s*ghi|xac\s*thuc|spf|dkim|hoan\s*tien|chuyen\s*du\s*lieu|backup|openstack|ceph|uu\s*dai|khuyen\s*mai|12\s*thang|giao\s*thuc|kubernetes|k8s)\b",
                    norm,
                )
            )
            if category and has_price_cue and not is_tech_rag_question:
                cat_rows = [p for p in all_plans if p["service_category"] == category]
                if cat_rows:
                    return {
                        "matched": True,
                        "intentType": "SQL_PRICING",
                        "planCount": len(cat_rows),
                        "answer": f"Bảng giá {category.replace('_', ' ')} hiện hành trong CSDL ({len(cat_rows)} gói):\n"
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

import re
import unicodedata
from psycopg.rows import dict_row
from backend.services.db_runtime import get_connection


def strip_vietnamese_tones(text: str) -> str:
    norm = unicodedata.normalize("NFD", str(text or ""))
    stripped = "".join(ch for ch in norm if unicodedata.category(ch) != "Mn")
    return stripped.replace("đ", "d").replace("Đ", "D").lower()


#def format_vnd(amount: int | float) -> str:
 #   return f"{int(round(amount)):,}".replace(",", ".")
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



def _detect_category(norm_str: str) -> str | None:
    # 1. Backup & Storage (phải đặt trước VPS/Cloud vì tên gói có chứa "Cloud VPS" / "Cloud")
    if any(k in norm_str for k in ("backup", "sao luu")):
        return "CLOUD_BACKUP"
    if any(k in norm_str for k in ("storage", "luu tru", "cloud nas", "cloud camera", "personal cloud", "enterprise cloud")):
        return "CLOUD_STORAGE"

    # 2. Phân tách GPU Server (máy chủ vật lý gắn card rời) và Cloud GPU (vGPU A100)
    if any(k in norm_str for k in ("gpu server", "may chu gpu", "tesla", "l4", "t4", "rtx", "a6000")):
        return "GPU_SERVER"
    if any(k in norm_str for k in ("cloud gpu", "vgpu", "a100", "gpu", "vga", "render", "deep learning", "gia lap android")):
        return "CLOUD_GPU"

    # 3. Máy chủ vật lý dùng riêng & Chỗ đặt máy chủ
    if any(k in norm_str for k in ("dedicated", "may chu rieng", "may chu vat ly", "thue may chu")):
        return "DEDICATED_SERVER"
    if any(k in norm_str for k in ("colo", "cho dat", "rack")):
        return "COLOCATION"

    # 4. Email & VPS
    if any(k in norm_str for k in ("email", "mail")):
        return "EMAIL_SERVER"
    if any(k in norm_str for k in ("vps", "global", "singapore", "quoc te")):
        return "CLOUD_VPS"

    # 5. Cloud Server (đặt cuối cùng để tránh bắt nhầm các nhóm Cloud chuyên biệt ở trên)
    if any(k in norm_str for k in ("cloud server", "cloud")):
        return "CLOUD_SERVER"

    return None

#def get_all_service_plans() -> list[dict]:
   # with get_connection() as conn:
       # with conn.cursor(row_factory=dict_row) as cur:
          #  cur.execute("SELECT * FROM service_plans ORDER BY service_category, price_vnd ASC;")
           # rows = cur.fetchall()
            #for r in rows:
             #   r["price_vnd"] = int(r["price_vnd"])if r.get("price_vnd") is not None else 0
             
            #return rows
def get_all_service_plans() -> list[dict]:
    with get_connection() as conn:
        with conn.cursor(row_factory=dict_row) as cur:
            #cur.execute("SELECT * FROM service_plans ORDER BY service_category, price_vnd ASC NULLS LAST, plan_code ASC;")
            cur.execute("SELECT * FROM service_plans ORDER BY price_vnd ASC NULLS LAST, plan_code ASC;")
            rows = cur.fetchall()
            for r in rows:
                r["price_vnd"] = int(r["price_vnd"]) if r.get("price_vnd") is not None else None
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
                    ORDER BY price_vnd ASC nulls last, vcpu ASC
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
            category = _detect_category(norm)

            # --- THÊM MỚI: Ưu tiên tra cứu cột `promotion` trực tiếp từ bảng service_plans ---
            has_promo_cue = bool(
                re.search(
                    r"\b(khuyen\s*mai|uu\s*dai|giam\s*gia|chiet\s*khau|voucher|tang\s*them|chuong\s*trinh\s*km)\b",
                    norm,
                )
            )
            if has_promo_cue:
                target_cat = category or _detect_category(context_norm)
                promo_plans = [
                    p
                    for p in all_plans
                    if p.get("promotion")
                    and str(p.get("promotion")).strip()
                    and (not target_cat or p["service_category"] == target_cat)
                ]
                if promo_plans:
                    pages = sorted({p["source_page"] for p in promo_plans if p.get("source_page") is not None})
                    cat_label = target_cat.replace("_", " ") if target_cat else "dịch vụ"
                    return {
                        "matched": True,
                        "intentType": "SQL_PROMOTION",
                        "planCount": len(promo_plans),
                        "answer": (
                            f"Các chương trình khuyến mãi / ưu đãi {cat_label} đang áp dụng trong CSDL ({len(promo_plans)} gói):\n"
                            + "\n".join(format_plan_line(p) for p in promo_plans)
                        ),
                        "sources": [
                            {
                                "file_name": "service_plans (SQL) · promotion",
                                "source_page": pg,
                                "similarity": 1.0,
                            }
                            for pg in (pages or [1])
                        ],
                    }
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
                        WHERE service_category = %s AND price_vnd <= %s and price_vnd IS NOT NULL and price_vnd > 0
                        ORDER BY price_vnd ASC;
                        """,
                        (target_cat, budget),
                    )
                else:
                    cur.execute(
                        """
                        SELECT * FROM service_plans
                        WHERE price_vnd <= %s and price_vnd IS NOT NULL and price_vnd > 0
                        ORDER BY price_vnd ASC;
                        """,
                        (budget,),
                    )
                rows = cur.fetchall()
                if not rows:
                    cheapest = next(
                       # (p for p in all_plans if not target_cat or p["service_category"] == target_cat),
                       (p
        for p in all_plans
        if p.get("price_vnd") is not None
        and p["price_vnd"] > 0
        and (not target_cat or p["service_category"] == target_cat)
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
                    r"\b(khac\s*gi|cong\s*nghe|luu\s*tru|du\s*phong|su\s*co|phuc\s*hoi|failover|ban\s*ghi|xac\s*thuc|spf|dkim|hoan\s*tien|chuyen\s*du\s*lieu|backup|openstack|ceph|12\s*thang|giao\s*thuc|kubernetes|k8s)\b",
                    norm,
                )
            )
            # is_tech_rag_question = bool(
            #     re.search(
            #         r"\b(khac\s*gi|cong\s*nghe|luu\s*tru|du\s*phong|su\s*co|phuc\s*hoi|failover|ban\s*ghi|xac\s*thuc|spf|dkim|hoan\s*tien|chuyen\s*du\s*lieu|backup|openstack|ceph|uu\s*dai|khuyen\s*mai|12\s*thang|giao\s*thuc|kubernetes|k8s)\b",
            #         norm,
            #     )
            # )
            target_cat = category or _detect_category(context_norm)
            if target_cat and has_price_cue and not is_tech_rag_question:
                cat_rows = [p for p in all_plans if p["service_category"] == target_cat]
                display_cat_name = target_cat.replace("_", " ")

                # Tách lọc riêng dòng VPS Quốc tế Singapore (VPS Global) khỏi VPS Việt Nam
                if target_cat == "CLOUD_VPS" and any(k in context_norm for k in ("global", "singapore", "quoc te")):
                    sg_rows = [
                        p
                        for p in cat_rows
                        if "singapore" in strip_vietnamese_tones(p.get("service_details") or "")
                        or "global" in strip_vietnamese_tones(p.get("plan_name") or "")
                    ]
                    if sg_rows:
                        cat_rows = sg_rows
                        display_cat_name = "VPS Global (Datacenter Singapore)"

                if cat_rows:
                    return {
                        "matched": True,
                        "intentType": "SQL_PRICING",
                        "planCount": len(cat_rows),
                        "answer": f"Bảng giá {display_cat_name} hiện hành trong CSDL ({len(cat_rows)} gói):\n"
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
    has_contract_cue = bool(
        re.search(r"\b(hop\s*dong|ma\s*hd|hnsv\d*|hd[-\s]?\d+|gia\s*han|het\s*han|kiem\s*tra\s*goi)\b", norm)
    )
    # Bắt riêng mã hợp đồng (tự động bỏ qua tiền tố 'HD-' nếu khách gõ thừa trước HNSV)
    code_match = re.search(r"\b(?:HD[-_])?(HNSV\d{4,10}|HD[-_]?[A-Z0-9]{3,12})\b", question.upper())

    if not has_contract_cue and not code_match:
        return {"matched": False}

    # Xóa phần mã hợp đồng ra khỏi câu trước khi tìm số điện thoại để tránh dính số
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

    contract_code = code_match.group(1).strip()
    raw_phone = phone_match.group(0)
    normalized_phone = "0" + raw_phone[3:] if raw_phone.startswith("+84") else raw_phone

    with get_connection() as conn:
        with conn.cursor() as cur:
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
        db_phone,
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
    amount_str = f"{int(total_amount):,}".replace(",", ".")
    plan_display = f"{plan_name} ({plan_code})" if plan_name else (plan_code or "Dịch vụ theo hợp đồng")

    answer_lines = [
        f"Thông tin hợp đồng **{db_code}** của **{customer_name}**:",
        f"- **Gói dịch vụ:** {plan_display}",
        f"- **Chi tiết bàn giao:** {service_summary}",
        f"- **Thời hạn hiệu lực:** {start_date.strftime('%d/%m/%Y')} – {end_date.strftime('%d/%m/%Y')} ({cycle_label})",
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
# def try_query_customer_contract_sql(question: str) -> dict:
#     """Tra cứu thông tin hợp đồng khi khách cung cấp đồng thời Mã hợp đồng và Số điện thoại."""
#     norm = strip_vietnamese_tones(question)
#     has_contract_cue = bool(
#         re.search(r"\b(hop\s*dong|ma\s*hd|hd[-\s]?\d+|gia\s*han|het\s*han|kiem\s*tra\s*goi)\b", norm)
#     )
#     code_match = re.search(r"\b(HD[-_]?[A-Z0-9\-]{3,30})\b", question.upper())

#     if not has_contract_cue and not code_match:
#         return {"matched": False}

#     compact_phone = re.sub(r"[\s.\-()]", "", question)
#     phone_match = re.search(r"(0|\+84)\d{8,10}", compact_phone)

#     if not code_match or not phone_match:
#         return {
#             "matched": True,
#             "intentType": "CONTRACT_AUTH_REQUIRED",
#             "answer": (
#                 "Để tra cứu thông tin và thời hạn hợp đồng, vui lòng cung cấp đầy đủ "
#                 "**Mã hợp đồng** (ví dụ: HD-2026-001) kèm **Số điện thoại** đã đăng ký."
#             ),
#             "sources": [],
#         }

#     contract_code = code_match.group(1).strip()
#     phone = phone_match.group(0)
#     if phone.startswith("+84"):
#         phone = "0" + phone[3:]

#     with get_connection() as conn:
#         with conn.cursor(row_factory=dict_row) as cur:
#             cur.execute(
#                 """
#                 SELECT
#                     c.*,
#                     sp.plan_name,
#                     sp.price_vnd AS plan_price_vnd,
#                     (c.end_date - CURRENT_DATE) AS days_remaining
#                 FROM customer_contracts c
#                 LEFT JOIN service_plans sp ON sp.plan_code = c.plan_code
#                 WHERE UPPER(c.contract_code) = %s
#                   AND REPLACE(REPLACE(c.customer_phone, '+84', '0'), ' ', '') = %s
#                 LIMIT 1;
#                 """,
#                 (contract_code, phone),
#             )
#             contract = cur.fetchone()

#     if not contract:
#         return {
#             "matched": True,
#             "intentType": "CONTRACT_NOT_FOUND",
#             "answer": (
#                 f"Không tìm thấy hợp đồng mã **{contract_code}** khớp với số điện thoại **{phone}**. "
#                 "Vui lòng kiểm tra lại thông tin hoặc để lại số liên hệ để kỹ thuật viên hỗ trợ."
#             ),
#             "sources": [],
#         }

#     days_left = int(contract["days_remaining"])
#     status_vi = {
#         "active": "Đang hoạt động",
#         "expiring_soon": "Sắp hết hạn",
#         "expired": "Đã hết hạn",
#         "cancelled": "Đã hủy",
#     }.get(contract["status"], contract["status"])

#     time_note = (
#         f"còn **{days_left} ngày** (hết hạn ngày {contract['end_date'].strftime('%d/%m/%Y')})"
#         if days_left >= 0
#         else f"đã quá hạn **{abs(days_left)} ngày** (từ ngày {contract['end_date'].strftime('%d/%m/%Y')})"
#     )
#     plan_label = (
#         f"{contract['plan_name']} ({contract['plan_code']})"
#         if contract.get("plan_name")
#         else (contract.get("plan_code") or "Theo cấu hình tùy chỉnh")
#     )

#     answer = (
#         f"Thông tin hợp đồng **{contract['contract_code']}** (Khách hàng: {contract['customer_name']}):\n"
#         f"• Gói dịch vụ: {plan_label}\n"
#         f"• Cấu hình/Chi tiết: {contract.get('service_summary') or 'Theo gói tiêu chuẩn'}\n"
#         f"• Hiệu lực: {contract['start_date'].strftime('%d/%m/%Y')} – {contract['end_date'].strftime('%d/%m/%Y')} ({time_note})\n"
#         f"• Giá trị hợp đồng: {format_vnd(contract['total_amount'])} ₫ ({contract['billing_cycle']})\n"
#         f"• Trạng thái: {status_vi}"
#     )

#     return {
#         "matched": True,
#         "intentType": "CONTRACT_LOOKUP",
#         "answer": answer,
#         "sources": [{"file_name": "customer_contracts (SQL)", "source_page": 1, "similarity": 1.0}],
#     }
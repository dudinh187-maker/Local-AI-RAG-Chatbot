from __future__ import annotations

import re
from pydantic import BaseModel, Field

from backend.nlp.text_normalizer import normalize_vietnamese_text, strip_vietnamese_tones

UNKNOWN_VALUE = "chưa xác định"


class HardwareSpec(BaseModel):
    cpu: str = UNKNOWN_VALUE
    ram: str = UNKNOWN_VALUE
    gpu: str = UNKNOWN_VALUE
    ssd: str = UNKNOWN_VALUE


class EntityExtractionResult(BaseModel):
    customer_type: str = UNKNOWN_VALUE
    service_interest: str = UNKNOWN_VALUE
    use_case: str = UNKNOWN_VALUE
    budget: str = UNKNOWN_VALUE
    hardware_requirements: HardwareSpec = Field(default_factory=HardwareSpec)
    operating_system: str = UNKNOWN_VALUE
    usage_duration: str = UNKNOWN_VALUE
    technical_level: str = UNKNOWN_VALUE
    customer_sentiment: str = UNKNOWN_VALUE
    urgency_level: str = UNKNOWN_VALUE
    missing_information: list[str] = Field(default_factory=list)


_SERVICE_PATTERNS: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r"\b(?:cloud\s*gpu|vps\s*gpu|thue\s+gpu|gpu\s+server)\b"), "Cloud GPU"),
    (
        re.compile(
            r"\b(?:cloud\s*vps\s*global|vps\s*global|"
            r"(?:cloud\s*vps|vps|may\s+chu\s+ao)\s+(?:o\s+|tai\s+|ben\s+|dat\s+tai\s+|khu\s+vuc\s+)?(?:singapore|sing|quoc\s*te))\b"
        ),
        "Cloud VPS Global",
    ),
    (re.compile(r"\bcloud\s*server\b"), "Cloud Server"),
    (re.compile(r"\bcloud\s*vps\b|\bvps\b"), "Cloud VPS"),
    (re.compile(r"\bemail\s*server\b|\bmail\s*server\b"), "Email Server"),
    (re.compile(r"\bcolocation\b|\bcho\s+dat\s+may\s+chu\b|\b(?:lap\s+dat|dat)\s+(?:may\s+chu|server|sever)\b"), "Colocation"),
    (re.compile(r"\bdedicated\s*server\b|\bmay chu vat ly\b"), "Dedicated Server"),
    (re.compile(r"\b(?:cloud\s*storage|luu\s*tru\s*dam\s*may|object\s*storage|s3\s*storage)\b"), "Cloud Storage"),
    (re.compile(r"\b(?:cloud\s*backup|sao\s*luu\s*dam\s*may|goi\s*backup|dich\s*vu\s*backup)\b"), "Cloud Backup"),
    (re.compile(r"\b(?:dich\s+vu\s+cdn|cdn\s*&\s*streaming|thue\s+cdn|mua\s+cdn|goi\s+cdn|bao\s+gia\s+cdn|gia\s+cdn|co\s+cdn|cdn)\b"), "CDN"),
]

_CUSTOMER_TYPE_PATTERNS: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r"\b(doanh nghiep|cong ty|cty|to chuc|doanh nghiep vua va nho|sme|startup)\b"), "Doanh nghiệp"),
    (re.compile(r"\b(ca nhan|tu nhan|hoc sinh|sinh vien|freelancer|mot minh)\b"), "Cá nhân"),
]

_USE_CASE_PATTERNS: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r"\b(chay web|website|web ban hang|thuong mai dien tu|ecommerce|wordpress|woocommerce|landing page)\b"), "Chạy website / Thương mại điện tử"),
    (re.compile(r"\b(?:chay\s+ai|ai\s+local|chatbot\s+ai|model\s+ai|ung\s+dung\s+ai|tich\s+hop\s+ai|machine learning|deep learning|train model|huan luyen mo hinh|llm|ollama)\b"), "Chạy AI / Machine Learning"),
    (re.compile(r"\b(game server|minecraft|game|giai tri)\b"), "Chạy Game Server"),
    (re.compile(r"\b(app|ung dung|api|backend|he thong noi bo|erp|crm|ke toan|phan mem quan ly|quan ly nhan vien|quan ly nhan su|hrm|n8n|automation|workflow|mt4|mt5)\b"), "Chạy ứng dụng / Hệ thống nội bộ"),
    (re.compile(r"\b(email doanh nghiep|gui nhan email|mail noi bo)\b"), "Email doanh nghiệp"),
    (re.compile(r"\b(luu tru|backup|sao luu du lieu|file server)\b"), "Lưu trữ / Sao lưu dữ liệu"),
    (re.compile(r"\b(dat may chu|colocation|tu rack)\b"), "Đặt máy chủ vật lý"),
]

_NEGATED_TECH_PREFIX_RE = re.compile(
    r"\b(?:khong|ko|chua|dung|bo|thoi|khong\s+can|khong\s+dung|khong\s+chay|khong\s+phai|thay\s+vi)\s*(?:chay|dung|su\s+dung|trien\s+khai|cai|lam)?\s*$"
)

_OS_PATTERNS: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r"\b(ubuntu(?:\s*\d+(?:\.\d+)?)?)\b"), "Ubuntu"),
    (re.compile(r"\b(windows\s*server(?:\s*\d+)?|windows(?:\s*\d+)?)\b"), "Windows"),
    (re.compile(r"\b(centos(?:\s*\d+)?)\b"), "CentOS"),
    (re.compile(r"\b(debian(?:\s*\d+)?)\b"), "Debian"),
    (re.compile(r"\b(alma\s*linux|rocky\s*linux|linux)\b"), "Linux"),
]

_TECH_LEVEL_PATTERNS: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r"\b(khong ranh ky thuat|moi bat dau|chua biet gi|nguoi moi|khong biet it|khong chuyen|newbie)\b"), "Cơ bản / Chưa có kinh nghiệm"),
    (re.compile(r"\b(chuyen sau|senior|devops|sysadmin|quan tri he thong|lap trinh vien|developer|dev|it chuyen nghiep)\b"), "Chuyên sâu / Kỹ thuật viên"),
    (re.compile(r"\b(biet co ban|tu quan tri duoc|dung quen roi)\b"), "Trung bình / Biết cơ bản"),
]

_SENTIMENT_PATTERNS: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r"\b(buc minh|tuc gian|qua te|that vong|chan nan|kho chiu|khong hai long|te hai|phan nan)\b"), "Tiêu cực / Bức xúc"),
    (re.compile(r"\b(lo lang|ban khoan|phan van|so mat du lieu)\b"), "Lo lắng"),
    (re.compile(r"\b(hai long|rat tot|tuyet voi|cam on|ung y|thich)\b"), "Tích cực"),
]

_URGENCY_PATTERNS: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r"\b(gap|khan cap|ngay lap tuc|ngay bay gio|trong hom nay|ngay hom nay|can lien|cang nhanh cang tot|sap sap|dang loi|mat ket noi|khong vao duoc|khong ssh|moi phut deu mat tien|het han tu)\b"), "Khẩn cấp / Cao"),
    (re.compile(r"\b(tuan nay|trong tuan|som nhat|can som)\b"), "Trung bình / Cần sớm"),
    (re.compile(r"\b(tham khao truoc|chua gap|thang sau|tim hieu dan)\b"), "Thấp / Chưa gấp"),
]


_COMPETITOR_PRICE_CUE_RE = re.compile(
    r"\b(ben\s+khac|ben\s+kia|doi\s+thu|nha\s+cung\s+cap\s+khac)\b"
)
_CUSTOMER_BUDGET_CUE_RE = re.compile(
    r"\b(ngan\s+sach|chi\s+co|toi\s+da|chi\s+tra|nang\s+ngan\s+sach|muon\s+thue\s+goi)\b"
)


_NON_BUDGET_AMOUNT_CONTEXT_RE = re.compile(
    r"\b(?:mat|thiet\s+hai|quang\s+cao|doanh\s+thu|loi\s+nhuan|phat|lo\s+mat|chi\s+phi\s+quang\s+cao)\b"
)


def _extract_budget(norm_text: str) -> str:
    if _COMPETITOR_PRICE_CUE_RE.search(norm_text) and not _CUSTOMER_BUDGET_CUE_RE.search(norm_text):
        return UNKNOWN_VALUE
    if _NON_BUDGET_AMOUNT_CONTEXT_RE.search(norm_text) and not _CUSTOMER_BUDGET_CUE_RE.search(norm_text):
        return UNKNOWN_VALUE
    patterns = (
        re.compile(r"\b(\d+\s*(?:trieu|tr)\s*\d{1,3})\b"),
        re.compile(r"(?:ngan sach|tam|khoang|duoi|toi da|budget)?\s*(\d+(?:[.,]\d+)?\s*(?:trieu|tr|k|ngan|nghin|vnd|d)\b(?:\s*/\s*(?:thang|nam))?)"),
        re.compile(r"\b(duoi\s+\d+(?:[.,]\d+)?\s*(?:trieu|tr|k|vnd))\b"),
    )
    for pat in patterns:
        m = pat.search(norm_text)
        if m:
            val = m.group(1).strip()
            # Avoid mistaking hardware storage/ram (gb/tb) or duration (thang/nam) for budget
            if not re.search(r"\b(gb|tb|core|vcpu)\b", val):
                return val
    return UNKNOWN_VALUE


def _extract_hardware(norm_text: str) -> HardwareSpec:
    cpu = UNKNOWN_VALUE
    ram = UNKNOWN_VALUE
    gpu = UNKNOWN_VALUE
    ssd = UNKNOWN_VALUE

    cpu_match = re.search(
        r"\b(\d+\s*(?:vcpu|cpu|core|nhan(?!\s*(?:vien|su|khau))))\b|(?:cpu|vcpu)\s*(\d+)\b",
        norm_text,
    )
    if cpu_match:
        cpu = (cpu_match.group(1) or f"{cpu_match.group(2)} vCPU").strip()

    ram_match = re.search(
        r"\b(\d+\s*(?:gb|g)\s*ram)\b|\bram\s*(\d+\s*(?:gb|g))\b",
        norm_text,
    )
    if ram_match:
        ram = (ram_match.group(1) or f"{ram_match.group(2)} RAM").strip()

    gpu_match = re.search(
        r"\b(rtx\s*\d{3,4}(?:\s*ti)?|gtx\s*\d{3,4}|a100|h100|l40s?|t4|v100|p100|a10|a40|a6000)\b",
        norm_text,
    ) or re.search(
        r"\b(gpu(?:\s+(?:nvidia|amd|tesla|quadro|geforce|rtx|gtx|a\d+|h\d+|l\d+s?|t\d+|v\d+))?)\b",
        norm_text,
    )
    if gpu_match:
        gpu = gpu_match.group(1).strip().upper()

    ssd_match = re.search(
        r"\b(\d+\s*(?:gb|tb)\s*(?:ssd|nvme|o cung))\b|\b(?:ssd|nvme|o cung)\s*(\d+\s*(?:gb|tb))\b",
        norm_text,
    )
    if ssd_match:
        ssd = (ssd_match.group(1) or f"SSD {ssd_match.group(2)}").strip()

    return HardwareSpec(cpu=cpu, ram=ram, gpu=gpu, ssd=ssd)


def _extract_duration(norm_text: str) -> str:
    m = re.search(r"\b(\d+\s*(?:thang|nam|tuan|ngay))\b", norm_text)
    if m:
        return m.group(1).strip()
    m_word = re.search(r"\b(mot thang|mot nam|sau thang|ba thang|hang thang|dai han|ngan han)\b", norm_text)
    if m_word:
        return m_word.group(1).strip()
    return UNKNOWN_VALUE


def _first_match(norm_text: str, patterns: list[tuple[re.Pattern[str], str]]) -> str:
    for pat, label in patterns:
        m = pat.search(norm_text)
        if m:
            return label
    return UNKNOWN_VALUE


def _is_negated_match(norm_text: str, start_idx: int) -> bool:
    prefix = norm_text[max(0, start_idx - 36) : start_idx]
    clause_tail = re.split(r"[.!?\n;,]", prefix)[-1]
    return bool(_NEGATED_TECH_PREFIX_RE.search(clause_tail))


_POLICY_BACKUP_INQUIRY_RE = re.compile(
    r"\b(?:chinh\s+sach|cam\s+ket|sla|uptime|quy\s+dinh|ho\s+tro)\b"
)
_EXPLICIT_STORAGE_DEMAND_RE = re.compile(
    r"\b(?:can\s+thue|muon\s+thue|dung\s+de|nhu\s+cau|cloud\s+backup|cloud\s+storage|goi\s+backup|file\s+server)\b"
)


_DATACENTER_LOC_Q_RE = re.compile(
    r"\b(?:datacenter|trung\s+tam\s+du\s+lieu|(?:o|tai)\s+(?:ha\s+noi|tp\s*hcm|ho\s+chi\s+minh|sai\s+gon|da\s+nang|singapore|viet\s+nam))\b"
)
_EXPLICIT_COLO_RE = re.compile(r"\b(?:colocation|cho\s+dat\s+may\s+chu|tu\s+rack|1u|2u|4u|colo)\b")


def _extract_use_case(norm_text: str) -> str:
    for pat, label in _USE_CASE_PATTERNS:
        for m in pat.finditer(norm_text):
            if _is_negated_match(norm_text, m.start()):
                continue
            if (
                label == "Lưu trữ / Sao lưu dữ liệu"
                and _POLICY_BACKUP_INQUIRY_RE.search(norm_text)
                and not _EXPLICIT_STORAGE_DEMAND_RE.search(norm_text)
            ):
                continue
            if (
                label == "Đặt máy chủ vật lý"
                and _DATACENTER_LOC_Q_RE.search(norm_text)
                and not _EXPLICIT_COLO_RE.search(norm_text)
            ):
                continue
            return label
    return UNKNOWN_VALUE


def _extract_os(norm_text: str) -> str:
    # 1. Explicit switch or conditional preference clause takes highest priority
    # e.g. "chuyển từ Linux sang Windows", "nếu Windows tốn thêm phí thì mình dùng Linux cũng được"
    target_sub = norm_text
    switch_m = re.search(
        r"\b(?:chuyen|doi)\s+tu\s+.+?\s+(?:sang|qua)\s+(.+)$",
        norm_text,
    )
    cond_m = re.search(
        r"\bneu\s+.+?\s+thi\s+(?:minh|toi|em)?\s*(?:dung|su\s+dung|chon|lay|chuyen\s+sang|quay\s+lai|quay\s+ve)?\s*(.+)$",
        norm_text,
    )
    if cond_m:
        target_sub = cond_m.group(1)
    elif switch_m:
        target_sub = switch_m.group(1)

    def _find_hits(sub: str) -> list[tuple[int, str]]:
        hits: list[tuple[int, str]] = []
        for pat, label in _OS_PATTERNS:
            for m in pat.finditer(sub):
                if _is_negated_match(sub, m.start()):
                    continue
                matched = m.group(1).strip()
                os_val = matched.title() if len(matched) > len(label) else label
                hits.append((m.start(), os_val))
        return hits

    hits = _find_hits(target_sub)
    if not hits and target_sub != norm_text:
        hits = _find_hits(norm_text)
    if not hits:
        return UNKNOWN_VALUE
    # Prefer the last non-negated OS mentioned in the target clause
    hits.sort(key=lambda item: item[0])
    return hits[-1][1]


def _extract_single_message(text: str) -> EntityExtractionResult:
    norm_text = normalize_vietnamese_text(text)
    raw_lower = strip_vietnamese_tones(text).lower()

    customer_type = _first_match(norm_text, _CUSTOMER_TYPE_PATTERNS)
    service_interest = _first_match(norm_text, _SERVICE_PATTERNS)
    use_case = _extract_use_case(norm_text)
    budget = _extract_budget(norm_text)
    hardware = _extract_hardware(norm_text)
    operating_system = _extract_os(raw_lower)
    usage_duration = _extract_duration(norm_text)
    technical_level = _first_match(norm_text, _TECH_LEVEL_PATTERNS)
    customer_sentiment = _first_match(norm_text, _SENTIMENT_PATTERNS)
    urgency_level = _first_match(norm_text, _URGENCY_PATTERNS)

    return EntityExtractionResult(
        customer_type=customer_type,
        service_interest=service_interest,
        use_case=use_case,
        budget=budget,
        hardware_requirements=hardware,
        operating_system=operating_system,
        usage_duration=usage_duration,
        technical_level=technical_level,
        customer_sentiment=customer_sentiment,
        urgency_level=urgency_level,
        missing_information=[],
    )


def _compute_missing_fields(res: EntityExtractionResult) -> list[str]:
    missing: list[str] = []
    field_labels = [
        ("Loại khách hàng", res.customer_type),
        ("Dịch vụ quan tâm", res.service_interest),
        ("Mục đích sử dụng", res.use_case),
        ("Ngân sách", res.budget),
        ("CPU", res.hardware_requirements.cpu),
        ("RAM", res.hardware_requirements.ram),
        ("GPU", res.hardware_requirements.gpu),
        ("SSD", res.hardware_requirements.ssd),
        ("Hệ điều hành", res.operating_system),
        ("Thời gian sử dụng", res.usage_duration),
        ("Trình độ kỹ thuật", res.technical_level),
        ("Cảm xúc khách hàng", res.customer_sentiment),
        ("Mức độ khẩn cấp", res.urgency_level),
    ]
    for label, val in field_labels:
        if val == UNKNOWN_VALUE:
            missing.append(label)
    return missing


def extract_entities(
    message: str,
    history: list[dict] | None = None,
    use_llm: bool = False,
) -> EntityExtractionResult:
    """
    Extract explicit customer entities without hallucination or inference.
    Any field not explicitly stated by the customer remains "chưa xác định".
    """
    _ = use_llm  # Reserved for optional future LLM extraction with strict grounding
    current = _extract_single_message(message or "")

    # Merge only explicitly stated facts from prior user turns when current turn omits them
    if history:
        user_turns = [
            str(turn.get("content") or "")
            for turn in history[-4:]
            if turn.get("role") == "user"
        ]
        for prev_text in reversed(user_turns):
            prev = _extract_single_message(prev_text)
            for attr in (
                "customer_type",
                "service_interest",
                "use_case",
                "budget",
                "operating_system",
                "usage_duration",
                "technical_level",
            ):
                if getattr(current, attr) == UNKNOWN_VALUE and getattr(prev, attr) != UNKNOWN_VALUE:
                    setattr(current, attr, getattr(prev, attr))

            for hw_attr in ("cpu", "ram", "gpu", "ssd"):
                if (
                    getattr(current.hardware_requirements, hw_attr) == UNKNOWN_VALUE
                    and getattr(prev.hardware_requirements, hw_attr) != UNKNOWN_VALUE
                ):
                    setattr(
                        current.hardware_requirements,
                        hw_attr,
                        getattr(prev.hardware_requirements, hw_attr),
                    )

    current.missing_information = _compute_missing_fields(current)
    return current

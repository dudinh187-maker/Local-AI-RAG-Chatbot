from __future__ import annotations

import json
import os
import re
from enum import Enum
from typing import Any, Literal

import requests
from pydantic import BaseModel, Field

from backend.nlp.text_normalizer import normalize_vietnamese_text

OLLAMA_BASE_URL = os.getenv("OLLAMA_URL", "http://127.0.0.1:11434").rstrip("/")
GENERATION_MODEL = os.getenv("GENERATION_MODEL", "qwen2.5:7b")


class IntentType(str, Enum):
    SERVICE_DISCOVERY = "SERVICE_DISCOVERY"
    PRICING_INQUIRY = "PRICING_INQUIRY"
    SPEC_INQUIRY = "SPEC_INQUIRY"
    CONSULTATION = "CONSULTATION"
    COMPARISON = "COMPARISON"
    PERFORMANCE_SECURITY_STABILITY = "PERFORMANCE_SECURITY_STABILITY"
    SERVICE_REGISTRATION = "SERVICE_REGISTRATION"
    PAYMENT = "PAYMENT"
    TECHNICAL_SUPPORT = "TECHNICAL_SUPPORT"
    UPGRADE_DOWNGRADE = "UPGRADE_DOWNGRADE"
    RENEWAL = "RENEWAL"
    CANCELLATION_REFUND = "CANCELLATION_REFUND"
    PROVIDER_MIGRATION = "PROVIDER_MIGRATION"
    PROMOTION = "PROMOTION"
    COMPLAINT = "COMPLAINT"
    HUMAN_AGENT_REQUEST = "HUMAN_AGENT_REQUEST"
    OUT_OF_SCOPE = "OUT_OF_SCOPE"


INTENT_LABELS_VI: dict[IntentType, str] = {
    IntentType.SERVICE_DISCOVERY: "Tìm hiểu dịch vụ",
    IntentType.PRICING_INQUIRY: "Hỏi giá",
    IntentType.SPEC_INQUIRY: "Hỏi cấu hình",
    IntentType.CONSULTATION: "Tư vấn lựa chọn dịch vụ",
    IntentType.COMPARISON: "So sánh dịch vụ",
    IntentType.PERFORMANCE_SECURITY_STABILITY: "Hỏi hiệu năng, bảo mật và độ ổn định",
    IntentType.SERVICE_REGISTRATION: "Đăng ký dịch vụ",
    IntentType.PAYMENT: "Thanh toán",
    IntentType.TECHNICAL_SUPPORT: "Hỗ trợ kỹ thuật",
    IntentType.UPGRADE_DOWNGRADE: "Nâng cấp, hạ cấp dịch vụ",
    IntentType.RENEWAL: "Gia hạn",
    IntentType.CANCELLATION_REFUND: "Hủy dịch vụ và hoàn tiền",
    IntentType.PROVIDER_MIGRATION: "Chuyển đổi nhà cung cấp",
    IntentType.PROMOTION: "Khuyến mãi",
    IntentType.COMPLAINT: "Khiếu nại",
    IntentType.HUMAN_AGENT_REQUEST: "Yêu cầu gặp nhân viên",
    IntentType.OUT_OF_SCOPE: "Câu hỏi ngoài phạm vi",
}


class IntentResult(BaseModel):
    primary_intent: IntentType
    primary_intent_label: str
    intents: list[IntentType] = Field(default_factory=list)
    intent_labels: list[str] = Field(default_factory=list)
    confidence: float = Field(ge=0.0, le=1.0)
    scores: dict[str, float] = Field(default_factory=dict)
    is_multi_intent: bool = False
    context_dependent: bool = False
    normalized_text: str = ""
    method: Literal["rule", "hybrid_llm"] = "rule"


# Shared with the domain guard. Both inputs are lowercase and tone-stripped.
TECHNICAL_TOPIC_PATTERN = (
    r"bgp4?|multi[\s-]*homing|peering|anycast|packet\s+loss|scrubbing\s+center|"
    r"waf|owasp|layer\s*7|zero\s+trust|tls\s*1\.3|spf|dkim|dmarc|rfc\s*7208|"
    r"statefulset|kubernetes|k8s|pod|docker|postgresql|postgres|mysql|"
    r"cuda|ttft|tokens?\s*/\s*second|prometheus|grafana|metrics|bon\s+tin\s+hieu\s+vang|"
    r"rpo|rto|immutable\s+backup|worm|object\s+lock|s3|lifecycle"
)
_TECHNICAL_TOPIC_RE = re.compile(rf"\b(?:{TECHNICAL_TOPIC_PATTERN})\b")
_COMMERCIAL_REQUEST_RE = re.compile(
    r"\b(?:ngan sach|chi phi|cuoc phi|phi thue|bao nhieu tien|bang gia|bao gia|"
    r"(?<!danh )(?<!chuyen )(?<!tham )gia(?! tri| mao| lap| han)|vnd|trieu|nghin|"
    r"\d+(?:[.,]\d+)?\s*(?:k|tr|d|ngan)|re nhat|dat hon|"
    r"chon goi|goi nao|cau hinh goi|thong so goi|vps nao|server nao|tu van|"
    r"can thue|muon thue|dang ky|mua goi|nang cap|ha cap)\b"
)

# Weighted regex rules (applied on normalized ASCII text)
# Each entry: (compiled_regex, weight)
_INTENT_PATTERNS: dict[IntentType, list[tuple[re.Pattern[str], float]]] = {
    IntentType.SERVICE_DISCOVERY: [
        (re.compile(r"\b(tim hieu|gioi thieu|dich vu gi|co nhung dich vu|cac goi dich vu|cung cap nhung gi|la gi|cho thue may tinh|may tinh online|dich vu lap dat)\b"), 0.55),
        (re.compile(r"\b(dat may chu o dau|may chu dat o dau|datacenter o dau|trung tam du lieu o dau|dia chi dat may chu|khu vuc dat may chu|dat o dau|dia chi van phong|cong ty hay ca nhan|uy tin)\b"), 0.70),
        (re.compile(r"\b(cloud server|cloud vps|email server|colocation|cho dat may chu|lap dat (?:may chu|server|sever)|may chu ao|datacenter|trung tam du lieu)\b"), 0.30),
    ],
    IntentType.PRICING_INQUIRY: [
        (re.compile(r"\b(bao nhieu tien|gia bao nhieu|gia sao|bang gia|chi phi|muc gia|cuoc phi|phi thue|bao nhieu 1 thang|bao nhieu mot thang|gia the nao|gia ca|it nhat bao nhieu|tiet kiem chi phi|gia re|duoi \d+(?:[.,]\d+)?\s*(?:k|tr|trieu)|tam \d+(?:[.,]\d+)?\s*(?:k|tr|trieu))\b"), 0.65),
        (re.compile(r"(?<!mat\s)(?<!chuyen\s)\b(gia|tien|vnd|trieu|ngan|nghin|re nhat|dat hon|\d+k|\d+tr)\b"), 0.35),
    ],
    IntentType.SPEC_INQUIRY: [
        (re.compile(r"\b(cau hinh|thong so|specs?|vcpu|cpu(?!\s+(?:chi\s+co|dung\s+khoang|chiem)\s+\d+)|ram(?!\s+(?:chi\s+co|dung\s+khoang|chiem)\s+\d+)|ssd|nvme|o cung|dung luong|bang thong|bandwidth|ip tinh|ip public|ip co dinh|gpu|vram|quyen root|mang private|outbound|overcommit|iops|floating ip|network port)\b"), 0.60),
        (re.compile(r"\b(he dieu hanh|windows|ubuntu|centos|debian|linux|may core|bao nhieu gb|kvm|vmware|openvz|dedicated|shared|ban quyen)\b"), 0.40),
    ],
    IntentType.CONSULTATION: [
        (re.compile(r"\b(tu van|chon goi nao|nen chon|phu hop|goi y|de xuat|dung cho|chay web|chay app|nen dung|tuong ung|co chay duoc khong|chay duoc|chay tool|vps nao|server nao|nen dat|chot giup|muon lap dat|can lap dat)\b"), 0.65),
        (re.compile(r"\b(can tim|can thue|muon thue|nhu cau|muc dich|do an|san pham|luot truy cap|luong truy cap|phan mem quan ly|quan ly nhan vien|dung he thong|lam viec tu xa)\b"), 0.35),
        (re.compile(r"\b(odoo|erp|crm|magento|thuong mai dien tu|ecommerce|wordpress|woocommerce|ollama|docker|kubernetes|k8s|mt4|mt5|minecraft|n8n|workflow|sql server|postgresql|postgres|mysql|redis|nginx|react|node\.?js|python|github actions|chatbot|gemini|rag|database|cdn|replication|webhook|plugin|asp\.net|7b|8b|\d+\s*(?:user|ccu|nguoi dung|nguoi choi|truy cap cung luc|tai khoan giao dich))\b"), 0.50),
    ],
    IntentType.COMPARISON: [
        (re.compile(r"\b(so sanh|(?<!may chu )(?<!vat ly )(?<!node )khac nhau|khac gi|hon gi|khac biet|chon cai nao giua|hay la|dat hon|ben khac|ben kia|doi thu)\b"), 0.70),
        (re.compile(r"\b(voi nhau|giua .+ voi|vs)\b"), 0.40),
    ],
    IntentType.PERFORMANCE_SECURITY_STABILITY: [
        (re.compile(r"\b(hieu nang|toc do|iops|cpu manh|benchmark|uptime|sla|on dinh|do tre|latency|ping|qua tai|luu luong dot bien|chong qua tai|load balancer|floating ip|tu chuyen sang node|hai may chu vat ly|gioi han port|luu luong outbound|kiem tra ping|su co vat ly|mat bao lau de khoi phuc)\b"), 0.70),
        (re.compile(r"\b(bao mat|firewall|ddos|chong tan cong|ssl|ma hoa|iso|backup|sao luu|snapshot|replication|an toan du lieu|tier 3|2fa|xac thuc hai yeu to|ssh key|ssh bang key|chan tat ca ip|dang nhap bat thuong|trai phep|thoa thuan bao mat|nda|boi thuong|chiu trach nhiem|bo phan chuyen trach|xoa nham)\b"), 0.60),
    ],
    IntentType.SERVICE_REGISTRATION: [
        (re.compile(r"\b(dang ky|mua goi|dat mua|tao tai khoan|kich hoat|trien khai|mo dich vu|su dung ngay|dat thue|thue thu)\b"), 0.70),
        (re.compile(r"\b(thu tuc|can giay to gi|bao lau co may|bat buoc dang ky lau dai|nhan duoc vps|nhan duoc dich vu)\b"), 0.45),
    ],
    IntentType.PAYMENT: [
        (re.compile(r"\b(thanh toan|chuyen khoan|chuyen tien|tra tien|hoa don|vat(?!\s+ly)|xuat hoa don|cong thanh toan|momo|vnpay|the tin dung|visa|chu ky thanh toan|tra gop|hop dong)\b"), 0.75),
    ],
    IntentType.TECHNICAL_SUPPORT: [
        (re.compile(r"\b(ho tro ky thuat|loi ket noi|khong vao duoc|khong truy cap|mat mang|cau hinh loi|(?<!bang )(?<!key )ssh(?!\s+bang\s+key)|rdp|tro giup|fix loi|bi loi|reset mat khau|khoi dong lai|reboot|chuyen.*node|node khac|ma yeu cau|theo doi su co|hoat dong lai|nguyen nhan|kiem tra.*may chu|web\s+cham|website\s+cham|kiem tra giup|(?<!de )khoi phuc|da xoa)\b"), 0.70),
        (re.compile(r"\b((?<!gap )su co|debug|trouble|error|timeout|lag|cham)\b"), 0.45),
        (re.compile(r"\b(?:cpu\s+(?:chi\s+co|dung\s+khoang|chiem)|ram\s+(?:chi\s+co|dung\s+khoang|chiem))\s+\d+|\bmang\s+(?:nha\s+minh|van)\s+binh\s+thuong\b"), 0.75),
    ],
    IntentType.UPGRADE_DOWNGRADE: [
        (re.compile(r"\b(nang cap|ha cap|upgrade|downgrade|len goi|xuong goi|tang ram|giam ram|them cpu|them ssd|mo rong tai nguyen|thay doi cau hinh)\b"), 0.80),
    ],
    IntentType.RENEWAL: [
        (re.compile(r"\b(gia han|tiep tuc su dung|het han|sap het han|renew|gia han hop dong|gia han goi)\b"), 0.80),
    ],
    IntentType.CANCELLATION_REFUND: [
        (re.compile(r"\b(huy dich vu|ngung su dung|cat dich vu|thanh ly hop dong|hoan tien|refund|tra lai tien|chinh sach hoan|dung thu)\b"), 0.80),
    ],
    IntentType.PROVIDER_MIGRATION: [
        (re.compile(r"\b(chuyen doi|chuyen nha cung cap|migrate|di chuyen du lieu|chuyen server tu|dang dung ben khac|chuyen sang ben ban|keo du lieu)\b"), 0.80),
    ],
    IntentType.PROMOTION: [
        (re.compile(r"\b(khuyen mai|uu dai|giam gia|ma giam|voucher|promo|tang thang|mien phi|chiet khau|12 thang)\b"), 0.75),
    ],
    IntentType.COMPLAINT: [
        (re.compile(r"\b(khieu nai|qua te|buc minh|that vong|cham chap|khong hai long|phan nan|thai do|tre han|(?<!bao\s)mat du lieu|lam an|gian doi|lua dao|te hai|mat tien|khong cai thien)\b"), 0.80),
    ],
    IntentType.HUMAN_AGENT_REQUEST: [
        (re.compile(r"\b(gap nhan vien|noi chuyen voi nguoi|tu van vien|nhan vien ho tro|tong dai|goi dien|lien he truc tiep|chuyen may|nguoi that|ky su ho tro)\b"), 0.85),
    ],
    IntentType.OUT_OF_SCOPE: [
        (re.compile(r"\b(thoi tiet|nau an|bong da|ty so|xem phim|nghe nhac|tinh yeu|hoc toan|lam van|du lich|gia vang|chung khoan|xo so|ke chuyen cuoi|hat mot bai)\b"), 0.85),
    ],
}

_CONTEXT_DEPENDENT_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"\b(goi do|goi nay|goi kia|cai do|cai nay|cai kia|dich vu do|dich vu nay|ben do)\b"),
    re.compile(r"\b(the con|con gia|con cau hinh|vay thi|the thi|con uu dai|gia sao|bao nhieu vay)\b"),
    re.compile(r"^(gia|cau hinh|nang cap|gia han|dang ky|thanh toan|huy|hoan tien)\s*(thi sao|sao|nhu the nao|the nao|duoc khong|khong)?$"),
)

_AFFIRMATIVE_FOLLOWUP_RE = re.compile(
    r"^(?:da\s+)?(?:co|vang|ok|oke|okay|duoc|dong y|tu van di|co nhe|co a|cho xem|xem di|yes|uh|dung roi|chuan roi)(?:\s+(?:a|nhe|ban|shop|ad|di))?$"
)

_CONCEPTUAL_IT_QUESTION_RE = re.compile(
    r"\b(tat\s+may\s+tinh|co\s+tat\s+theo|co\s+can\s+bat\s+may|hoat\s+dong\s+nhu\s+the\s+nao|"
    r"hoat\s+dong\s+ra\s+sao|co\s+chay\s+lien\s+tuc|chay\s+24\s*/\s*7|co\s+truy\s+cap\s+tu\s+xa|"
    r"dung\s+dien\s+thoai\s+dieu\s+khien|tat\s+may\s+o\s+nha)\b"
)

_IT_DOMAIN_CUE = re.compile(
    r"\b(cloud|server|sever|vps|email|colocation|may chu|may tinh online|cho thue|ram|cpu|vcpu|gpu|vram|ssd|nvme|"
    r"gia|goi|dich vu|cau hinh|nang cap|gia han|het han|huy|hoan tien|thanh toan|khuyen mai|uu dai|"
    r"bao mat|hieu nang|on dinh|uptime|nhan vien|ky thuat|khieu nai|migrate|chuyen doi|"
    r"docker|kubernetes|k8s|odoo|erp|crm|magento|thuong mai dien tu|ecommerce|wordpress|woocommerce|"
    r"ollama|chatbot|gemini|rag|database|csdl|mt4|mt5|minecraft|n8n|workflow|webhook|"
    r"sql server|postgresql|postgres|mysql|redis|nginx|react|node\.?js|python|github actions|"
    r"cdn|snapshot|deploy|replication|ip|port|ssh|rdp|khoi dong lai|uy tin|van phong|website|"
    r"100k|\d+k|\d+tr|\d+\s*(?:user|ccu|nguoi dung|nguoi choi|truy cap cung luc))\b"
)

_HUMAN_ESC_NEG_PREFIX = re.compile(
    r"\b(?:khong\s+can|khong\s+muon|chua\s+can|chua\s+muon|dung|khoi\s+can|khong\s+phai|thoi\s+khong)\s*$"
)

MULTI_INTENT_THRESHOLD = 0.35


def _has_assistant_offer_in_history(history: list[dict] | None) -> bool:
    if not history:
        return False
    for turn in reversed(history[-4:]):
        if turn.get("role") == "assistant":
            content = str(turn.get("content") or "")
            if "?" in content or "tu van" in content.lower() or "tư vấn" in content.lower() or "muốn" in content.lower():
                return True
            return False
    return False


def _score_intents(norm_text: str) -> dict[IntentType, float]:
    scores: dict[IntentType, float] = {}
    for intent, rules in _INTENT_PATTERNS.items():
        total = 0.0
        for pattern, weight in rules:
            if intent == IntentType.HUMAN_AGENT_REQUEST:
                matched_unnegated = False
                for m in pattern.finditer(norm_text):
                    prefix = norm_text[max(0, m.start() - 30) : m.start()]
                    if not _HUMAN_ESC_NEG_PREFIX.search(prefix):
                        matched_unnegated = True
                        break
                if matched_unnegated:
                    total += weight
            elif pattern.search(norm_text):
                total += weight
        if total > 0:
            scores[intent] = round(min(total, 1.0), 3)
    return scores


def _is_context_dependent(norm_text: str, scores: dict[IntentType, float]) -> bool:
    if any(p.search(norm_text) for p in _CONTEXT_DEPENDENT_PATTERNS):
        return True
    # Very short follow-up questions like "gia sao?" or "the con bao mat?"
    if len(norm_text.split()) <= 5 and not _IT_DOMAIN_CUE.search(norm_text) and bool(scores):
        return True
    return False


def _llm_classify_intent(message: str, context_hint: str = "") -> IntentType | None:
    """Optional Ollama fallback when rule confidence is low, protected by GPU concurrency slot."""
    intent_list = ", ".join(intent.value for intent in IntentType)
    ctx_line = f"Ngữ cảnh phiên hiện tại: {context_hint}\n" if context_hint else ""
    prompt = (
        "Phân loại câu hỏi khách hàng vào ĐÚNG 1 nhãn trong danh sách sau: "
        f"[{intent_list}].\n"
        'Trả về JSON duy nhất dạng {"intent": "<TEN_NHAN>"}.\n'
        f"{ctx_line}"
        f"Câu hỏi: {message}"
    )
    ollama_url = (os.getenv("OLLAMA_URL") or OLLAMA_BASE_URL).rstrip("/")
    try:
        from backend.core.response_generator import get_effective_generation_model

        gen_model = get_effective_generation_model()
    except Exception:
        gen_model = (os.getenv("GENERATION_MODEL") or GENERATION_MODEL).strip() or GENERATION_MODEL
    try:
        from backend.core.fast_cache import acquire_ollama_slot

        nlu_wait_s = max(0.05, float(os.getenv("OLLAMA_NLU_QUEUE_TIMEOUT", "2.0")))
        nlu_http_timeout = max(1.0, float(os.getenv("NLU_LLM_FALLBACK_TIMEOUT", "4.0")))
        with acquire_ollama_slot(timeout=nlu_wait_s) as acquired:
            if not acquired:
                return None
            resp = requests.post(
                f"{ollama_url}/api/chat",
                json={
                    "model": gen_model,
                    "messages": [{"role": "user", "content": prompt}],
                    "stream": False,
                    "format": "json",
                    "keep_alive": "60m",
                    "options": {
                        "temperature": 0,
                        "num_ctx": int(os.getenv("OLLAMA_NLU_NUM_CTX", "1024")),
                        "num_predict": 60,
                    },
                },
                timeout=nlu_http_timeout,
            )
            resp.raise_for_status()
            content = (resp.json().get("message", {}).get("content") or "").strip()
            parsed = json.loads(content)
            candidate = str(parsed.get("intent", "")).strip()
            return IntentType(candidate)
    except Exception:
        return None


def classify_intent(
    message: str,
    history: list[dict] | None = None,
    use_llm: bool = False,
    pending_resolution: dict[str, Any] | None = None,
    active_service: str | None = None,
) -> IntentResult:
    """
    Classify customer message into 1 or more of the 17 supported intents.
    Handles unaccented Vietnamese, abbreviations, typos, multi-intent, state-machine replies, and context-dependent queries.
    """
    norm_text = normalize_vietnamese_text(message)
    if not norm_text:
        return IntentResult(
            primary_intent=IntentType.OUT_OF_SCOPE,
            primary_intent_label=INTENT_LABELS_VI[IntentType.OUT_OF_SCOPE],
            intents=[IntentType.OUT_OF_SCOPE],
            intent_labels=[INTENT_LABELS_VI[IntentType.OUT_OF_SCOPE]],
            confidence=0.0,
            scores={},
            is_multi_intent=False,
            context_dependent=False,
            normalized_text="",
            method="rule",
        )

    # State-machine deterministic resolution for elliptical replies ("4", "gói 2", "không", "ở Hà Nội")
    if pending_resolution:
        rtype = pending_resolution.get("type")
        if rtype == "select_option":
            kind = pending_resolution.get("kind")
            if kind == "service":
                chosen = IntentType.SERVICE_DISCOVERY
                return IntentResult(
                    primary_intent=chosen,
                    primary_intent_label=INTENT_LABELS_VI[chosen],
                    intents=[chosen],
                    intent_labels=[INTENT_LABELS_VI[chosen]],
                    confidence=0.92,
                    scores={chosen.value: 0.92},
                    is_multi_intent=False,
                    context_dependent=True,
                    normalized_text=norm_text,
                    method="rule",
                )
            chosen_primary = IntentType.SPEC_INQUIRY
            chosen_list = [IntentType.SPEC_INQUIRY]
            return IntentResult(
                primary_intent=chosen_primary,
                primary_intent_label=INTENT_LABELS_VI[chosen_primary],
                intents=chosen_list,
                intent_labels=[INTENT_LABELS_VI[i] for i in chosen_list],
                confidence=0.92,
                scores={IntentType.SPEC_INQUIRY.value: 0.92},
                is_multi_intent=False,
                context_dependent=True,
                normalized_text=norm_text,
                method="rule",
            )
        if rtype in ("invalid_option", "reject_pending", "provide_location"):
            chosen = IntentType.CONSULTATION if rtype != "reject_pending" else IntentType.SERVICE_DISCOVERY
            return IntentResult(
                primary_intent=chosen,
                primary_intent_label=INTENT_LABELS_VI[chosen],
                intents=[chosen],
                intent_labels=[INTENT_LABELS_VI[chosen]],
                confidence=0.86,
                scores={chosen.value: 0.86},
                is_multi_intent=False,
                context_dependent=True,
                normalized_text=norm_text,
                method="rule",
            )

    raw_scores = _score_intents(norm_text)
    # Technical questions use the knowledge route even when "cau hinh" or
    # "trien khai" also matches a plan rule, or "ngan chan" resembles a price.
    technical_question = (
        _TECHNICAL_TOPIC_RE.search(norm_text) is not None
        and not _COMMERCIAL_REQUEST_RE.search(norm_text)
        and IntentType.OUT_OF_SCOPE not in raw_scores
    )
    if technical_question:
        for intent in (
            IntentType.PRICING_INQUIRY, IntentType.SPEC_INQUIRY, IntentType.CONSULTATION,
            IntentType.SERVICE_DISCOVERY, IntentType.SERVICE_REGISTRATION, IntentType.COMPARISON,
        ):
            raw_scores.pop(intent, None)
        knowledge = IntentType.PERFORMANCE_SECURITY_STABILITY
        raw_scores[knowledge] = max(0.65, raw_scores.get(knowledge, 0.0))
    is_affirmative_offer = bool(_AFFIRMATIVE_FOLLOWUP_RE.match(norm_text)) and _has_assistant_offer_in_history(history)
    context_dep = is_affirmative_offer or (not technical_question and _is_context_dependent(norm_text, raw_scores))

    # Check domain scores (excluding OUT_OF_SCOPE)
    domain_scores = {
        intent: sc
        for intent, sc in raw_scores.items()
        if intent != IntentType.OUT_OF_SCOPE
    }

    if is_affirmative_offer and not domain_scores:
        domain_scores = {IntentType.CONSULTATION: 0.78}

    # Check conceptual IT questions (e.g. "Nếu mình tắt máy tính ở nhà thì cái VPS đấy có tắt theo không?")
    # BEFORE inheriting prior turn intent from history or forcing short follow-ups into CONSULTATION.
    if not domain_scores and raw_scores.get(IntentType.OUT_OF_SCOPE, 0.0) == 0.0 and _CONCEPTUAL_IT_QUESTION_RE.search(norm_text):
        domain_scores = {IntentType.SERVICE_DISCOVERY: 0.65}

    # If context-dependent follow-up OR active IT session lacks explicit domain intent, inherit from recent user history
    has_active_ctx = bool(active_service and active_service != "chưa xác định")
    if (context_dep or has_active_ctx) and history and not domain_scores and raw_scores.get(IntentType.OUT_OF_SCOPE, 0.0) == 0.0:
        recent_user_turns = [
            normalize_vietnamese_text(str(turn.get("content") or ""))
            for turn in history[-4:]
            if turn.get("role") == "user"
        ]
        for prev in reversed(recent_user_turns):
            prev_scores = {
                k: round(v * 0.8, 3)
                for k, v in _score_intents(prev).items()
                if k != IntentType.OUT_OF_SCOPE
            }
            if prev_scores:
                domain_scores = prev_scores
                context_dep = True
                break
    if not domain_scores and has_active_ctx and raw_scores.get(IntentType.OUT_OF_SCOPE, 0.0) == 0.0 and len(norm_text.split()) <= 18:
        domain_scores = {IntentType.CONSULTATION: 0.65}
        context_dep = True

    # Handle explicit out-of-scope or zero-match non-domain input
    oos_score = raw_scores.get(IntentType.OUT_OF_SCOPE, 0.0)
    if oos_score >= 0.70 and not domain_scores:
        return IntentResult(
            primary_intent=IntentType.OUT_OF_SCOPE,
            primary_intent_label=INTENT_LABELS_VI[IntentType.OUT_OF_SCOPE],
            intents=[IntentType.OUT_OF_SCOPE],
            intent_labels=[INTENT_LABELS_VI[IntentType.OUT_OF_SCOPE]],
            confidence=oos_score,
            scores={IntentType.OUT_OF_SCOPE.value: oos_score},
            is_multi_intent=False,
            context_dependent=context_dep,
            normalized_text=norm_text,
            method="rule",
        )

    method: Literal["rule", "hybrid_llm"] = "rule"
    ctx_hint = f"Dịch vụ đang trao đổi: {active_service}" if active_service and active_service != "chưa xác định" else ""

    if not domain_scores:
        if use_llm:
            llm_intent = _llm_classify_intent(message, context_hint=ctx_hint)
            if llm_intent == IntentType.OUT_OF_SCOPE and _IT_DOMAIN_CUE.search(norm_text):
                llm_intent = None
            if llm_intent is not None:
                method = "hybrid_llm"
                return IntentResult(
                    primary_intent=llm_intent,
                    primary_intent_label=INTENT_LABELS_VI[llm_intent],
                    intents=[llm_intent],
                    intent_labels=[INTENT_LABELS_VI[llm_intent]],
                    confidence=0.65,
                    scores={llm_intent.value: 0.65},
                    is_multi_intent=False,
                    context_dependent=context_dep or bool(ctx_hint),
                    normalized_text=norm_text,
                    method=method,
                )

        # Fallback: if there is an IT domain cue without strong specific intent -> SERVICE_DISCOVERY; else OUT_OF_SCOPE
        if _IT_DOMAIN_CUE.search(norm_text):
            fallback = IntentType.SERVICE_DISCOVERY
            conf = 0.40
        else:
            fallback = IntentType.OUT_OF_SCOPE
            conf = 0.60
        return IntentResult(
            primary_intent=fallback,
            primary_intent_label=INTENT_LABELS_VI[fallback],
            intents=[fallback],
            intent_labels=[INTENT_LABELS_VI[fallback]],
            confidence=conf,
            scores={fallback.value: conf},
            is_multi_intent=False,
            context_dependent=context_dep,
            normalized_text=norm_text,
            method=method,
        )

    # Sort matched domain intents descending by score
    sorted_intents = sorted(domain_scores.items(), key=lambda kv: kv[1], reverse=True)
    primary_intent, top_score = sorted_intents[0]

    # Collect all intents meeting threshold for multi-intent support
    matched_intents = [
        intent for intent, sc in sorted_intents if sc >= MULTI_INTENT_THRESHOLD
    ]
    if not matched_intents:
        matched_intents = [primary_intent]

    # Optional LLM refinement when top score is weak
    if use_llm and top_score < 0.55:
        llm_intent = _llm_classify_intent(message, context_hint=ctx_hint)
        if llm_intent is not None and llm_intent != IntentType.OUT_OF_SCOPE:
            method = "hybrid_llm"
            if llm_intent not in matched_intents:
                matched_intents.insert(0, llm_intent)
            primary_intent = llm_intent
            top_score = max(top_score, 0.65)

    return IntentResult(
        primary_intent=primary_intent,
        primary_intent_label=INTENT_LABELS_VI[primary_intent],
        intents=matched_intents,
        intent_labels=[INTENT_LABELS_VI[i] for i in matched_intents],
        confidence=top_score,
        scores={k.value: v for k, v in sorted_intents},
        is_multi_intent=len(matched_intents) > 1,
        context_dependent=context_dep,
        normalized_text=norm_text,
        method=method,
    )

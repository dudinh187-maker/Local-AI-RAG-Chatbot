from __future__ import annotations

import re
import unicodedata

from backend.nlp.intent_classifier import TECHNICAL_TOPIC_PATTERN
from backend.nlp.text_normalizer import strip_vietnamese_tones

DOMAIN_LOCK_REFUSAL = (
    "Xin lỗi, trợ lý AI của 168winwin chỉ tiếp nhận và tư vấn các nội dung liên quan đến "
    "dịch vụ hạ tầng CNTT (Cloud Server, Cloud VPS, Email Server, Chỗ đặt máy chủ Colocation, "
    "báo giá, cấu hình và hỗ trợ kỹ thuật dịch vụ). "
    "Tôi không thể trả lời các câu hỏi ngoài phạm vi dịch vụ nhằm đảm bảo chất lượng và tài nguyên hệ thống."
)

# Explicit IT infrastructure / business domain cues
_DOMAIN_ALLOW_RE = re.compile(
    r"\b("
    r"168winwin|cloud|server|vps|email|mail|colocation|colo|may\s+chu|cho\s+dat|dat\s+may\s+chu|"
    r"may\s+tinh\s+online|cho\s+thue\s+may|cho\s+thue|may\s+tinh|"
    rf"{TECHNICAL_TOPIC_PATTERN}|"
    r"datacenter|trung\s+tam\s+du\s+lieu|hosting|domain|ten\s+mien|ssl|dns|"
    r"cpu|vcpu|core|ram|ssd|nvme|gpu|rtx|a100|h100|vram|bang\s+thong|bandwidth|ip\s+tinh|ip\s+public|ip\s+co\s+dinh|ip|"
    r"gia|bang\s+gia|bao\s+nhieu|chi\s+phi|ngan\s+sach|goi|dich\s+vu|cau\s+hinh|thong\s+so|"
    r"tu\s+van|so\s+sanh|khac\s+gi|dat\s+hon|re\s+hon|hieu\s+nang|bao\s+mat|on\s+dinh|uptime|sla|ddos|firewall|"
    r"backup|sao\s+luu|khoi\s+phuc|snapshot|openstack|ceph|kvm|vmware|openvz|ubuntu|windows|centos|debian|linux|"
    r"dang\s+ky|mua\s+goi|thanh\s+toan|chuyen\s+khoan|hoa\s+don|vat|gia\s+han|het\s+han|nang\s+cap|ha\s+cap|"
    r"huy\s+dich\s+vu|hoan\s+tien|chuyen\s+doi|migrate|khuyen\s+mai|uu\s+dai|voucher|"
    r"ho\s+tro|ky\s+thuat|ssh|rdp|port|outbound|ping|lag|cham|loi|khoi\s+dong\s+lai|reboot|"
    r"khieu\s+nai|nhan\s+vien|tu\s+van\s+vien|ma\s+yeu\s+cau|theo\s+doi\s+su\s+co|"
    r"singapore|my|nhat\s+ban|han\s+quoc|chau\s+au|viet\s+nam|"
    r"doanh\s+nghiep|ca\s+nhan|website|web\s+ban\s+hang|web|game\s+server|"
    r"odoo|erp|crm|magento|thuong\s+mai\s+dien\s+tu|ecommerce|"
    r"wordpress|woocommerce|ollama|chatbot|gemini|rag|model|7b|8b|mt4|mt5|ea|broker|tai\s+khoan\s+giao\s+dich|"
    r"minecraft|plugin|nguoi\s+choi|n8n|workflow|webhook|sql\s+server|redis|nginx|"
    r"react|node\.?js|python|github\s+actions|self-hosted|runner|asp\.net|deploy|replication|dong\s+bo|"
    r"cdn|mang\s+private|private|node|overcommit|iops|dedicated|shared|2fa|xac\s+thuc\s+hai\s+yeu\s+to|"
    r"ban\s+quyen|hop\s+dong|nda|uy\s+tin|van\s+phong|dia\s+chi|root|quyen\s+root|"
    r"luot\s+truy\s+cap|luong\s+truy\s+cap|nguoi\s+dung|truy\s+cap|dang\s+nhap|bat\s+thuong|trai\s+phep|"
    r"luu\s+tru|may\s+ao|du\s+lieu|database|csdl|he\s+thong\s+noi\s+bo|lam\s+viec\s+tu\s+xa|"
    r"dieu\s+khien|lap\s+trinh|do\s+an|xoa\s+nham|hoat\s+dong\s+lai|chiu\s+trach\s+nhiem|mat\s+tien|"
    r"\d+k|\d+tr"
    r")\b"
)

# Token-abuse / off-topic cues that must be rejected immediately with 0 LLM tokens
_WEATHER_PATTERN = r"thoi\s+tiet|nhiet\s+do\s+hom\s+nay|troi\s+(?:\S+\s+){0,16}(?:bao\s+nhieu|may)\s+do"
_HARD_OFFTOPIC_RE = re.compile(
    r"\b("
    r"viet\s+code|viet\s+chuong\s+trinh|viet\s+ham|giai\s+thuat|thuat\s+toan|leetcode|"
    r"lam\s+bai\s+tap|giai\s+toan|phuong\s+trinh|dao\s+ham|tich\s+phan|hoa\s+hoc|vat\s+ly|"
    r"viet\s+van|lam\s+tho|ke\s+chuyen|truyen\s+cuoi|kich\s+ban|bai\s+luan|essay|"
    r"dich\s+tieng|translate|ngu\s+phap\s+tieng\s+anh|"
    rf"{_WEATHER_PATTERN}|"
    r"nau\s+an|cong\s+thuc\s+nau|mon\s+ngon|"
    r"bong\s+da|ty\s+so|world\s+cup|ngoai\s+hang\s+anh|xo\s+so|lo\s+de|ca\s+cuoc|"
    r"gia\s+vang|chung\s+khoan|bitcoin|crypto|coin|"
    r"xem\s+boi|tu\s+vi|cung\s+hoang\s+dao|tinh\s+yeu|du\s+lich|phuot|xem\s+phim|nghe\s+nhac|hat\s+mot\s+bai"
    r")\b"
)

_GREETING_OR_ACK_RE = re.compile(
    r"^(?:"
    r"(?:xin\s+chao|chao(?:\s+buoi\s+(?:sang|chieu|toi))?|hello|hi|hey|alo)"
    r"(?:\s+(?:ban|shop|ad|admin|bot|em|anh|chi|moi\s+nguoi))?"
    r"(?:\s+(?:a|nhe|nha|nhi|ban|shop|ad|oi)){0,3}|"
    r"(?:(?:(?:ok|oke|okay|vang|da|duoc|roi|uh|um|ukm)\s+){0,2}|"
    r"(?:(?:toi|minh|em|anh|chi)\s+)?(?:hieu\s+roi|da\s+hieu(?:\s+roi)?|ro\s+roi|duoc\s+roi)\s+)?"
    r"(?:cam\s+on(?:\s+(?:ban|shop|ad|admin|em|anh|chi))?(?:\s+(?:rat\s+nhieu|nhieu\s+lam|nhieu))?|"
    r"thanks(?:\s+(?:you|a\s+lot|ban|shop|ad))?|thank\s+you(?:\s+(?:very\s+much|so\s+much))?)"
    r"(?:\s+(?:rat\s+nhieu|nhieu\s+lam|nhieu|a|nhe|nha|ban|shop|ad|oi)){0,3}|"
    r"(?:(?:ok|oke|okay|vang|da|duoc|roi|uh|um|ukm)\s+){0,3}"
    r"(?:(?:toi|minh|em|anh|chi)\s+hieu\s+roi|da\s+hieu(?:\s+roi)?|ro\s+roi|hieu\s+roi|da\s+ro|duoc\s+roi|"
    r"ok|oke|okay|vang|da|uh|um|ukm)"
    r"(?:\s+(?:a|nhe|nha|nhi|ban|shop|ad|oi|di)){0,3}|"
    r"(?:co|co\s+a|co\s+nhe|duoc|dong\s+y|tu\s+van\s+di|cho\s+xem)"
    r"(?:\s+(?:a|nhe|nha|ban|shop|ad|oi|di|luon)){0,2}"
    r")$"
)

_CONTEXT_FOLLOWUP_RE = re.compile(
    r"\b("
    r"goi\s+do|goi\s+nay|goi\s+kia|cai\s+do|cai\s+nay|dich\s+vu\s+do|"
    r"the\s+con|con\s+goi|con\s+gia|gia\s+sao|nhu\s+vay|nhu\s+tren|"
    r"goi\s+dau|goi\s+thu|goi\s+\d+|so\s+\d+|chon\s+\d+|muc\s+\d+|"
    r"ha\s+noi|tp\s*hcm|tphcm|ho\s+chi\s+minh|sai\s+gon|binh\s+duong|mien\s+bac|mien\s+nam|"
    r"khong|khong\s+a|khong\s+can|thoi|chua\s+can"
    r")\b"
)

_CONTACT_RE = re.compile(r"(?:\+?84|0)(?:[\s.\-()]*\d){8,10}|[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}")


def _clean_ascii(text: str) -> str:
    stripped = "".join(ch for ch in (text or "") if unicodedata.category(ch) != "Cf")
    norm = strip_vietnamese_tones(stripped).lower()
    norm = re.sub(r"[^\w\s.+/-]", " ", norm)
    return re.sub(r"\s+", " ", norm).strip()


def check_domain_lock(
    message: str,
    history: list[dict] | None = None,
    active_service: str | None = None,
    has_pending_state: bool = False,
) -> tuple[bool, str]:
    """
    Hard-lock domain guardrail (<2ms, 0 LLM tokens).
    Returns `(allowed, reason)`:
    - `allowed=False` for off-topic, homework/coding/creative prompts, or long non-domain token-abuse.
    - `allowed=True` for legitimate IT service queries, greetings, contacts, and contextual follow-ups.
    """
    raw = (message or "").strip()
    if not raw:
        return False, "empty"

    if _CONTACT_RE.search(raw):
        return True, "contact"

    norm = _clean_ascii(raw)
    if not norm:
        return False, "empty"

    # Explicit off-topic / token-abuse check (even if user sprinkles a single word like "server" or "gia")
    has_domain = bool(_DOMAIN_ALLOW_RE.search(norm))
    has_hard_offtopic = bool(_HARD_OFFTOPIC_RE.search(norm))

    if has_hard_offtopic and not has_domain:
        return False, "offtopic_token_guard"

    # Reject finance/coding/essay/general-AI token-abuse prompts even if they loosely mention "gia"/"web"/"app"
    if has_hard_offtopic and re.search(
        rf"\b(gia\s+vang|co\s+phieu|chung\s+khoan|sjc|bitcoin|tien\s+ao|ty\s+gia\s+ngoai\s+te|viet\s+code|giai\s+toan|lam\s+tho|viet\s+van|ke\s+chuyen|bai\s+luan|leetcode|xo\s+so|bong\s+da|{_WEATHER_PATTERN})\b",
        norm,
    ):
        return False, "offtopic_token_abuse"

    # Excessively long prompt (> 700 chars) without IT domain cues = token abuse
    if len(raw) > 700 and not has_domain:
        return False, "long_non_domain_abuse"

    if has_domain:
        return True, "domain_match"

    greeting_norm = re.sub(r"\s+", " ", re.sub(r"[^\w\s]", " ", norm)).strip()
    if greeting_norm and _GREETING_OR_ACK_RE.match(greeting_norm):
        return True, "greeting_or_ack"

    # Allow genuine context-dependent follow-ups when session has active context or pending options
    has_active_ctx = (
        bool(active_service and active_service != "chưa xác định")
        or bool(history)
        or bool(has_pending_state)
    )
    if has_active_ctx and not has_hard_offtopic:
        if _CONTEXT_FOLLOWUP_RE.search(norm) or len(norm.split()) <= 18:
            return True, "context_followup"

    return False, "no_domain_signal"

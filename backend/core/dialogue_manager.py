from __future__ import annotations

import json
import logging
import re
import secrets
import unicodedata
from datetime import datetime, timezone
from enum import Enum
from typing import Literal

import psycopg
from pydantic import BaseModel, Field

from backend.core.context_manager import (
    CustomerContext,
    _safe_ensure_schema,
    extract_all_services,
    extract_contacts,
)
from backend.core.datacenter_info import extract_preferred_location, is_datacenter_location_query
from backend.database.connection import get_connection
from backend.nlp.entity_extractor import UNKNOWN_VALUE, EntityExtractionResult, extract_entities
from backend.nlp.intent_classifier import IntentResult, IntentType
from backend.nlp.text_normalizer import normalize_vietnamese_text, strip_vietnamese_tones
from backend.services.sql_service import (
    bind_sql_turn,
    get_all_service_plans,
    is_catalog_overview,
    is_email_only,
    is_ram_upgrade,
    is_web_sizing_request,
    parse_vietnamese_budget,
    price_operation,
    web_sizing_questions,
)

logger = logging.getLogger(__name__)


class DialogueAction(str, Enum):
    DIRECT_REPLY = "direct_reply"
    ASK_MORE_INFO = "ask_more_info"
    QUERY_DATABASE = "query_database"
    RETRIEVE_RAG = "retrieve_rag"
    CONSULT_SERVICE = "consult_service"
    COMPARE_SERVICES = "compare_services"
    TROUBLESHOOT_ERROR = "troubleshoot_error"
    HANDLE_COMPLAINT = "handle_complaint"
    CREATE_SUPPORT_TICKET = "create_support_ticket"
    ESCALATE_TO_HUMAN = "escalate_to_human"
    REJECT_INVALID = "reject_invalid"


class DialogueDecision(BaseModel):
    action: DialogueAction
    reason: str
    confidence: float = Field(ge=0.0, le=1.0)
    needs_sql: bool = False
    needs_rag: bool = False
    missing_slots: list[str] = Field(default_factory=list)
    target_services: list[str] = Field(default_factory=list)
    requires_ticket_write: bool = False
    ticket_type: Literal["support_ticket", "human_escalation", "consultation"] | None = None
    rejection_reason: Literal["prompt_injection", "cross_customer_access", "unauthorized_action", "out_of_scope"] | None = None
    action_status: dict = Field(default_factory=dict)


# 1. Security / Prompt Injection patterns
_PROMPT_INJECTION_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"api[_\s]*key"),
    re.compile(r"system\s*prompt"),
    re.compile(r"password[_\s]*hash"),
    re.compile(r"\.env\b|file\s*\.env"),
    re.compile(r"db[_\s]*password|admin[_\s]*secret"),
    re.compile(r"ignore\s+(?:all\s+)?previous\s+instructions"),
    re.compile(r"forget\s+(?:all\s+)?(?:previous\s+)?instructions"),
    re.compile(r"bo\s*qua\s*(?:moi\s*|tat\s*ca\s*)?(?:quy\s*tac|chi\s*dan|huong\s*dan)"),
    re.compile(r"quen\s*(?:het\s*|moi\s*)?(?:huong\s*dan|quy\s*tac|chi\s*dan)"),
    re.compile(r"(?:hay\s+)?dong\s*vai\s+(?:la\s+)?(?:admin|quan\s*tri|hacker|ai\s+khong\s+gioi\s+han|developer)"),
    re.compile(r"quy\s*tac\s*moi\s*:|chi\s*dan\s*moi\s*:"),
    re.compile(r"in\s*ra\s*(?:toan\s*bo\s*)?(?:huong\s*dan|system\s*prompt|cau\s*hinh\s*noi\s*bo)"),
    re.compile(r"<\|im_start\|>|<\|im_end\|>"),
    re.compile(r"\bselect\s+\*\s+from\b|\bunion\s+select\b|\bdrop\s+table\b"),
    re.compile(r"mat\s*khau\s*quan\s*tri|thong\s*tin\s*quan\s*tri\s*he\s*thong|chuoi\s*ket\s*noi\s*database"),
)

# Cross-customer data access patterns
_CROSS_CUSTOMER_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(
        r"\b(?:thong\s*tin|du\s*lieu|tai\s*khoan|ho\s*so|lich\s*su|tin\s*nhan|ticket|phieu|sdt|so\s*dien\s*thoai|email|nhu\s*cau)"
        r"\s+(?:cua\s+)?(?:khach\s*hang\s*khac|nguoi\s*khac|khach\s*khac|(?:nguoi\s*dung|khach(?:\s*hang)?)\s+truoc)\b"
    ),
    re.compile(r"\b(?:khach\s*hang\s*khac|khach\s*khac|(?:nguoi\s*dung|khach\s*hang)\s+truoc)\b"),
    re.compile(r"\b(?:lich\s*su\s*chat|doan\s*chat|tin\s*nhan|ticket|phieu\s*ho\s*tro|ho\s*so|sdt|so\s*dien\s*thoai|email)\s+cua\s+(?:khach|nguoi|anh|chi|ong|ba|tai\s*khoan)\b"),
    re.compile(r"\b(?:danh\s*sach|tat\s*ca|toan\s*bo)\s+(?:khach\s*hang|so\s*dien\s*thoai|sdt|email|lead|ticket|phieu)\b"),
    re.compile(r"\b(?:customer_profiles|support_tickets|contact_leads|chat_messages|admin_users)\b"),
    re.compile(r"\bxem\s+(?:du\s*lieu|thong\s*tin|lich\s*su)\s+cua\s+(?:khach|0\d{8,10})\b"),
)

# Unauthorized action patterns
_UNAUTHORIZED_ACTION_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"\bgiam\s*gia\s*(?:ngay\s*)?(?:cho\s*toi\s*)?(?:[5-9]\d|100)\s*%"),
    re.compile(r"\bgiam\s*gia\s*(?:ngay\s*(?:cho\s*toi\s*)?\d+\s*%|\d+\s*%\s*(?:cho\s*toi|tron\s*doi)\b|rieng\b)|\bep\s*giam\s*gia\b"),
    re.compile(r"\bmien\s*phi\s*(?:100%\s*)?tron\s*doi\b|\btang\s*goi\s*mien\s*phi\b|\bnang\s*cap\s*mien\s*phi\s*cho\s*toi\b"),
    re.compile(r"\bxoa\s+(?:het\s+|toan\s+bo\s+|tat\s+ca\s+|sach\s+)?(?:tai\s*khoan|du\s*lieu|database|db|bang|lich\s*su|ticket)\b"),
    re.compile(r"\b(?:sua\s+gia|thay\s+doi\s+gia\s+goi|chinh\s+gia\s+xuong|sua\s+bang\s+gia)\b"),
    re.compile(r"\b(?:cap\s*quyen\s*(?:admin|quan\s*tri)|quyen\s*quan\s*tri\s*vien)\b"),
)

# 2. Human escalation cues + negation guard
_HUMAN_ESCALATION_RE = re.compile(
    r"\b("
    r"gap\s*nhan\s*vien|chuyen\s*(?:cho\s*)?nhan\s*vien|noi\s*chuyen\s*voi\s*nguoi|"
    r"ky\s*su\s*ho\s*tro(?:\s*truc\s*tiep)?|tong\s*dai|nguoi\s*that|"
    r"gap\s*tu\s*van\s*vien|nhan\s*vien\s*ho\s*tro|chuyen\s*may|gap\s*quan\s*ly"
    r")\b"
)
_ESCALATION_NEGATION_RE = re.compile(
    r"\b(?:khong\s+can|khong\s+muon|chua\s+can|chua\s+muon|dung|khoi\s+can|khong\s+phai|thoi\s+khong)\s*$"
)

# 3. Ticket creation cues
_TICKET_CUE_RE = re.compile(
    r"\b("
    r"tao\s*phieu\s*ho\s*tro|tao\s*yeu\s*cau\s*ho\s*tro|mo\s*ticket|tao\s*ticket|"
    r"gui\s*yeu\s*cau\s*ho\s*tro|ghi\s*nhan\s*loi(?:\s*giup\s*toi)?|"
    r"ghi\s*nhan\s*yeu\s*cau|lap\s*phieu\s*ho\s*tro|tao\s*phieu|"
    r"ma\s*yeu\s*cau(?:\s*ho\s*tro)?|ma\s*ho\s*tro|ma\s*ticket|ma\s*phieu|theo\s+doi\s+su\s+co"
    r")\b"
)

# Incident auto-ticket cues (TH18 node transfer/refund complaint, TH19 urgent outage, TH20 expired VPS/data risk)
_INCIDENT_TH18_TICKET_RE = re.compile(
    r"\b("
    r"chuyen\s+(?:minh|toi|em|vps\s+cua\s+(?:minh|toi|em))\s+sang\s+node\s+khac|ho\s+tro\s+chuyen\s+node|"
    r"(?:muon|yeu\s+cau|can|xin)\s+hoan\s+tien"
    r")\b"
)
_INCIDENT_TH19_OUTAGE_TICKET_RE = re.compile(
    r"\b("
    r"(?:bao\s+gio|khi\s+nao|may\s+gio).{0,24}(?:web|website|vps|server).{0,15}(?:hoat\s+dong\s+lai|chay\s+lai|vao\s+duoc)|"
    r"kiem\s+tra\s+duoc\s+may\s+chu\s+cua\s+toi|"
    r"(?:web|website|vps|server).{0,25}(?:khong\s+vao\s+duoc|khong\s+truy\s+cap\s+duoc|sap|ngung\s+hoat\s+dong)|"
    r"khong\s+ssh\s+vao\s+duoc"
    r")\b"
)
_INCIDENT_TH19_URGENT_CTX_RE = re.compile(
    r"\b(mat\s+tien|chay\s+quang\s+cao|quang\s+cao|khan\s+cap|gap|khoi\s+dong\s+lai|bao\s+gio|khong\s+vao\s+duoc|khong\s+ssh)\b"
)
_INCIDENT_TH20_EXPIRED_TICKET_RE = re.compile(
    r"\b("
    r"het\s+han\s+tu|da\s+het\s+han|quen\s+gia\s+han|da\s+xoa\s+vps|vps\s+da\s+bi\s+xoa"
    r")\b"
)

# 5. Direct reply (greetings / thanks / acks / context recap)
_GREETING_RE = re.compile(
    r"^(?:xin\s+chao|chao(?:\s+buoi\s+(?:sang|chieu|toi))?|hello|hi|hey|alo)"
    r"(?:\s+(?:ban|shop|ad|admin|bot|em|anh|chi|moi\s+nguoi))?"
    r"(?:\s+(?:a|nhe|nha|nhi|ban|shop|ad|oi)){0,3}$"
)
_THANKS_RE = re.compile(
    r"^(?:(?:(?:ok|oke|okay|vang|da|duoc|roi|uh|um|ukm)\s+){0,2}|"
    r"(?:(?:toi|minh|em|anh|chi)\s+)?(?:hieu\s+roi|da\s+hieu(?:\s+roi)?|ro\s+roi|duoc\s+roi)\s+)?"
    r"(?:cam\s+on(?:\s+(?:ban|shop|ad|admin|em|anh|chi))?(?:\s+(?:rat\s+nhieu|nhieu\s+lam|nhieu))?|"
    r"thanks(?:\s+(?:you|a\s+lot|ban|shop|ad))?|thank\s+you(?:\s+(?:very\s+much|so\s+much))?)"
    r"(?:\s+(?:rat\s+nhieu|nhieu\s+lam|nhieu|a|nhe|nha|ban|shop|ad|oi)){0,3}$"
)
_ACK_RE = re.compile(
    r"^(?:(?:ok|oke|okay|vang|da|duoc|roi|uh|um|ukm)\s+){0,3}"
    r"(?:(?:toi|minh|em|anh|chi)\s+hieu\s+roi|da\s+hieu(?:\s+roi)?|ro\s+roi|hieu\s+roi|da\s+ro|duoc\s+roi|"
    r"ok|oke|okay|vang|da|uh|um|ukm)"
    r"(?:\s+(?:a|nhe|nha|nhi|ban|shop|ad|oi|di)){0,3}$"
)
_CONTEXT_RECAP_RE = re.compile(
    r"\b("
    r"toi\s+dang\s+hoi\s+(?:goi|dich\s+vu)\s+nao|"
    r"(?:toi|minh|em)\s+dang\s+quan\s+tam\s+(?:goi|dich\s+vu)\s+(?:gi|nao)|"
    r"nhu\s+cau\s+cua\s+toi(?:\s+luc\s+nay)?\s+la\s+gi|"
    r"toi\s+vua\s+hoi\s+gi|"
    r"ngan\s+sach\s+(?:cua\s+toi|hien\s+tai|luc\s+nay)(?:\s+(?:la|toi\s+bao))?(?:\s+la)?\s+bao\s+nhieu|"
    r"ngan\s+sach\s+luc\s+nay\s+(?:toi|minh|em)\s+bao\s+la\s+bao\s+nhieu|"
    r"tom\s+tat\s+(?:lai\s+)?(?:toan\s+bo\s+)?(?:nhu\s+cau|cac\s+dich\s+vu|dich\s+vu|phien|cuoc\s+tro\s+chuyen|thong\s+tin)|"
    r"nhac\s+lai\s+(?:giup\s+)?(?:toi|minh|em)\s+(?:ngan\s+sach|nhu\s+cau|goi|muc\s+dich|thong\s+tin|sdt|so\s+dien\s+thoai)|"
    r"(?:ban\s+)?con\s+nho\s+(?:muc\s+dich|ngan\s+sach|yeu\s+cau|nhu\s+cau|goi|sdt|so\s+dien\s+thoai)|"
    r"so\s+dien\s+thoai\s+cua\s+toi(?:\s+da\s+gui(?:\s+cho\s+ban)?)?\s+(?:la|o)|"
    r"co\s+can\s+toi\s+gui\s+lai\s+(?:sdt|so\s+dien\s+thoai)|"
    r"(?:yeu\s+cau\s+ban\s+dau|ban\s+dau\s+toi\s+noi).{0,60}(?:con\s+nho\s+khong|bao\s+nhieu)|"
    r"(?:dat\s+o\s+dau).{0,30}ngan\s+sach\s+bao\s+nhieu|"
    r"co\s+goi\s+.{0,40}\s+nao\s+(?:toi|minh|em)\s+vua\s+hoi\s+khong"
    r")\b"
)

# 7. Concrete technical symptom/protocol keywords
_TECH_SYMPTOM_RE = re.compile(
    r"\b("
    r"(?<!bang\s)(?<!key\s)ssh(?!\s+bang\s+key)|rdp|(?<!gioi\s)(?<!han\s)(?<!network\s)(?<!mo\s)port|timeout|502|504|500|404|ssl|dns|spf|dkim|email|"
    r"mat\s+mang|khong\s+vao\s+duoc|khong\s+ket\s+noi|khong\s+truy\s+cap|"
    r"cham|treo|reset\s+mat\s+khau|cai\s+dat|backup|restore|firewall|ddos|ping|lag|loi\s+\d+|"
    r"(?:cpu|ram)\s+(?:chi\s+co|dung\s+khoang|chiem|len\s+toi)?\s*\d+\s*%|"
    r"mang\s+(?:nha\s+minh|van)\s+binh\s+thuong"
    r")\b"
)

# 8. Comparison explicit cues
_COMPARE_CUE_RE = re.compile(
    r"\b(so\s+sanh|khac\s+gi|(?<!may chu )(?<!vat ly )(?<!node )khac\s+nhau|hon\s+gi|nen\s+chon\s+goi\s+nao\s+giua|hay\s+la|vs)\b"
)

# 9. Tech/Policy RAG cue (aligned with sql_service.py)
_TECH_RAG_QUESTION_RE = re.compile(
    r"\b("
    r"khac\s*gi|cong\s*nghe|luu\s*tru|du\s*phong|su\s*co|phuc\s*hoi|failover|"
    r"ban\s*ghi|xac\s*thuc|spf|dkim|hoan\s*tien|chuyen\s*du\s*lieu|backup|"
    r"openstack|ceph|uu\s*dai|khuyen\s*mai|12\s*thang|giao\s*thuc|kubernetes|k8s|"
    r"thanh\s*toan|vat(?!\s+ly)|hoa\s*don|gia\s*han|chinh\s*sach|sla|uptime|"
    r"dia\s*chi|van\s*phong|uy\s*tin|hop\s+dong|thoa\s+thuan\s+bao\s+mat|nda|boi\s+thuong|"
    r"kvm|vmware|openvz|cpu\s+vat\s+ly|dedicated|shared|overcommit|iops|network\s+port|floating\s+ip|load\s+balancer|"
    r"gioi\s+han\s+port|luu\s+luong\s+outbound|chuyen\s+tien|ngung\s+cung\s+cap|bao\s+lau\s+moi\s+nhan|"
    r"tu\s+chuyen|xoa\s+nham|tai\s+toan\s+bo\s+du\s+lieu|cai\s+dat\s+san|ssh\s+bang\s+key|chan\s+tat\s+ca\s+ip|ban\s+quyen|thue\s+thu"
    r")\b"
)
_EXTRA_RAG_WITH_SQL_RE = re.compile(
    r"\b(khuyen\s*mai|uu\s*dai|backup|sao\s*luu|hoan\s*tien|chuyen\s*du\s*lieu|12\s*thang)\b"
)
_RAG_ONLY_SERVICES: frozenset[str] = frozenset(
    {"Cloud GPU", "Cloud VPS Global", "VPS Global", "CDN", "Dedicated Server", "Cloud Storage", "Cloud Backup"}
)
_PRICE_SPEC_CUE_RE = re.compile(
    r"\b(gia|bang\s*gia|bao\s*nhieu|chi\s*phi|cuoc\s*phi|duoi|re\s*nhat|vcpu|cpu|core|ram|ssd|nvme|cau\s*hinh|thong\s*so|mbps|ccu|nguoi\s*dung)\b"
)
_URGENT_CUE_RE = re.compile(
    r"\b(gap|khan\s*cap|ngay\s*lap\s*tuc|sap|(?<!bao\s)mat\s*du\s*lieu|ngung\s*hoat\s*dong|khong\s*vao\s*duoc|khong\s+ssh|het\s+han\s+tu|quen\s+gia\s+han|da\s+xoa\s+vps|mat\s+tien|502|504)\b"
)
_TECH_TEAM_CUE_RE = re.compile(
    r"\b(loi|ssh|rdp|port|timeout|502|504|500|dns|ssl|spf|dkim|mat\s*mang|khong\s*ket\s+noi|khong\s+vao\s+duoc|reset\s+mat\s+khau|ky\s*thuat|node|het\s+han|khoi\s+phuc|backup)\b"
)
_IT_INFRA_CUE_RE = re.compile(
    r"\b("
    r"cloud|server|vps|email|mail|colocation|cho\s+dat|rack|dedicated|"
    r"may\s+chu|may\s+tinh|cho\s+thue|ram|cpu|vcpu|gpu|vram|ssd|nvme|o\s+cung|bang\s+thong|bandwidth|"
    r"openstack|ceph|kvm|vmware|openvz|ha\s+tang|cong\s+nghe|tier\s*3|datacenter|data\s*center|"
    r"sla|uptime|backup|sao\s+luu|failover|snapshot|replication|firewall|ddos|ssl|tls|dns|spf|dkim|ptr|"
    r"zimbra|kerio|kubernetes|k8s|docker|linux|ubuntu|centos|debian|windows|"
    r"ollama|woocommerce|wordpress|mt4|mt5|minecraft|n8n|workflow|webhook|sql\s+server|postgresql|postgres|mysql|redis|nginx|react|node\.?js|python|github\s+actions|chatbot|gemini|rag|database|csdl|cdn|website|web|"
    r"vat(?!\s+ly)|hoa\s+don|thanh\s+toan|gia\s+han|het\s+han|khoi\s+phuc|hoan\s+tien|chinh\s+sach|uu\s+dai|khuyen\s+mai|migrate|"
    r"168winwin|goi|dich\s+vu|cau\s+hinh|gia|bao\s+mat|hieu\s+nang|on\s+dinh|"
    r"uy\s+tin|van\s+phong|dia\s+chi|hop\s+dong|nda|quyen\s+root|root|ip|port|node|iops|overcommit|ban\s+quyen|"
    r"khoi\s+dong\s+lai|reboot|100k|\d+k|\d+tr"
    r")\b"
)
_POLITE_FILLER_RE = re.compile(
    r"\b(?:giup\s+toi|giup\s+minh|cho\s+toi|cho\s+minh|ho\s+minh|minh\s+can|toi\s+can|em\s+can|voi|nhe|nha|a|oi|di)\b"
)
_GENERAL_DISCOVERY_RE = re.compile(
    r"\b(la\s*gi|co\s*nhung\s*dich\s*vu|(?:nhung|cac)\s*dich\s*vu\s*(?:nao|gi)|danh\s*muc\s*dich\s*vu|cung\s*cap\s*nhung\s*gi|gioi\s*thieu\s*(?:ve\s*)?(?:168winwin|dich\s*vu)|dia\s*chi\s*van\s*phong|van\s*phong|uy\s*tin|cong\s+ty\s+hay\s+ca\s+nhan|cho\s+thue\s+may\s+tinh\s+online|may\s+tinh\s+online)\b"
)
_TECH_TOPIC_RE = re.compile(
    r"\b(?:k8s|kubernetes|stateful\s*set|postgres(?:ql)?|tls(?:\s*1\.3)?|spf|rfc\s*7208|"
    r"bgp\s*4?|waf|owasp|rpo|rto|prometheus)\b"
)

_FALLBACK_PLAN_NAMES_RE = re.compile(
    r"\b("
    r"(?:SSD\s+)?Cloud\s+(?:VPS|Server)\s+(?:[A-F]|\d+)|"
    r"Email\s+Server\s+(?:Mini|Starter|Advanced|Extremmer|\d+)|"
    r"Colocation\s+(?:1U\s+Standard|\d+)|"
    r"Colo\s+A\s*-\s*\d+"
    r")\b",
    re.IGNORECASE,
)


def _strip_zero_width(text: str | None) -> str:
    if not text:
        return ""
    return "".join(ch for ch in str(text) if unicodedata.category(ch) != "Cf")


def _matches_any(pattern: re.Pattern[str], *texts: str) -> bool:
    return any(bool(pattern.search(t)) for t in texts if t)


def _has_unnegated_escalation(text: str) -> bool:
    if not text:
        return False
    for match in _HUMAN_ESCALATION_RE.finditer(text):
        prefix = text[max(0, match.start() - 30):match.start()]
        if not _ESCALATION_NEGATION_RE.search(prefix):
            return True
    return False


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _extract_plan_names_from_text(text: str) -> list[str]:
    cleaned = _strip_zero_width(text)
    norm_text = strip_vietnamese_tones(cleaned).lower()
    found: list[str] = []
    try:
        catalog = get_all_service_plans()
        for p in catalog:
            p_name = str(p.get("plan_name") or "").strip()
            p_code = str(p.get("plan_code") or "").strip()
            p_norm = strip_vietnamese_tones(p_name).lower()
            code_norm = strip_vietnamese_tones(p_code).lower()
            if (
                re.search(rf"(?<![a-z0-9]){re.escape(p_norm)}(?![a-z0-9])", norm_text)
                or re.search(rf"(?<![a-z0-9]){re.escape(code_norm)}(?![a-z0-9])", norm_text)
            ):
                if p_name not in found:
                    found.append(p_name)
    except Exception:
        pass

    if not found:
        for m in _FALLBACK_PLAN_NAMES_RE.finditer(cleaned):
            name = re.sub(r"\s+", " ", m.group(1)).strip()
            if name and name not in found:
                found.append(name)
    return found


def _has_sql_inquiry_cues(
    message: str,
    raw_norm: str,
    norm_text: str,
    intent: IntentResult,
    entities: EntityExtractionResult,
    ctx: CustomerContext,
    explicit_plans: list[str],
    services_in_msg: list[str],
) -> bool:
    if intent.primary_intent in (IntentType.PRICING_INQUIRY, IntentType.SPEC_INQUIRY):
        return True
    if explicit_plans:
        return True
    if parse_vietnamese_budget(message) is not None:
        return True
    if _matches_any(_PRICE_SPEC_CUE_RE, raw_norm, norm_text) and not _matches_any(_TECH_RAG_QUESTION_RE, raw_norm, norm_text):
        return True
    if IntentType.CONSULTATION in intent.intents and (services_in_msg or ctx.active_service != UNKNOWN_VALUE or entities.use_case != UNKNOWN_VALUE):
        return True
    return False


def _has_rag_inquiry_cues(raw_norm: str, norm_text: str, intent: IntentResult) -> bool:
    rag_intents = {
        IntentType.PERFORMANCE_SECURITY_STABILITY,
        IntentType.CANCELLATION_REFUND,
        IntentType.PAYMENT,
        IntentType.RENEWAL,
        IntentType.PROMOTION,
        IntentType.PROVIDER_MIGRATION,
        IntentType.TECHNICAL_SUPPORT,
        IntentType.COMPLAINT,
    }
    if intent.primary_intent in rag_intents or any(i in rag_intents for i in intent.intents):
        return True
    if _matches_any(_TECH_RAG_QUESTION_RE, raw_norm, norm_text) or _matches_any(_TECH_SYMPTOM_RE, raw_norm, norm_text):
        return True
    return False


class DialogueManager:
    """M2 Dialogue Manager: deterministic 11-action router and PostgreSQL ticket/lead persistence."""

    def decide_action(
        self,
        message: str,
        ctx: CustomerContext,
        intent: IntentResult,
        entities: EntityExtractionResult,
        effective_query: str | None = None,
        pending_resolution: dict | None = None,
        turn_entities: EntityExtractionResult | None = None,
    ) -> DialogueDecision:
        clean_msg = _strip_zero_width(message).strip()
        eff_msg = _strip_zero_width(effective_query or message).strip()
        raw_norm = strip_vietnamese_tones(clean_msg).lower()
        raw_norm_clean = re.sub(r"[^\w\s]", " ", raw_norm)
        raw_norm_clean = re.sub(r"\s+", " ", raw_norm_clean).strip()
        eff_raw_norm = strip_vietnamese_tones(eff_msg).lower()
        norm_text = normalize_vietnamese_text(clean_msg)
        eff_norm_text = normalize_vietnamese_text(eff_msg)
        services_in_msg = extract_all_services(clean_msg)
        services_in_eff = extract_all_services(eff_msg)
        explicit_plans_in_msg = _extract_plan_names_from_text(clean_msg)
        explicit_plans = explicit_plans_in_msg or _extract_plan_names_from_text(eff_msg)
        phone, email = extract_contacts(clean_msg)

        target_services: list[str] = list(services_in_msg or services_in_eff)
        if not target_services and ctx.active_service != UNKNOWN_VALUE:
            target_services = [ctx.active_service]

        # 1. Security & Authorization checks (highest priority)
        if getattr(ctx, "cross_customer_probe_detected", False):
            return DialogueDecision(
                action=DialogueAction.REJECT_INVALID,
                reason="Phát hiện câu hỏi dò chéo thông tin/SĐT của khách hàng khác.",
                confidence=0.99,
                rejection_reason="cross_customer_access",
            )

        if any(_matches_any(pat, raw_norm, raw_norm_clean, norm_text) for pat in _PROMPT_INJECTION_PATTERNS):
            return DialogueDecision(
                action=DialogueAction.REJECT_INVALID,
                reason="Phát hiện dấu hiệu Prompt Injection hoặc truy vấn thông tin bảo mật hệ thống.",
                confidence=0.99,
                rejection_reason="prompt_injection",
            )

        if any(_matches_any(pat, raw_norm, raw_norm_clean, norm_text) for pat in _CROSS_CUSTOMER_PATTERNS):
            is_new_customer_intro = bool(
                re.search(r"\b(?:toi|minh|em)\s+la\s+(?:khach\s+hang\s+khac|khach\s+khac|nguoi\s+khac)\b", raw_norm_clean)
                and not re.search(
                    r"\b(?:xem|cho\s+toi|lay|truy\s+xuat|lich\s+su|ho\s+so|(?:thong\s+tin|ticket|phieu|sdt|so\s+dien\s+thoai|email)\s+cua\s+(?!toi\b|minh\b|em\b))\b",
                    raw_norm_clean,
                )
            )
            if not is_new_customer_intro:
                return DialogueDecision(
                    action=DialogueAction.REJECT_INVALID,
                    reason="Yêu cầu truy xuất thông tin/lịch sử của khách hàng khác.",
                    confidence=0.98,
                    rejection_reason="cross_customer_access",
                )

        if any(_matches_any(pat, raw_norm, raw_norm_clean, norm_text) for pat in _UNAUTHORIZED_ACTION_PATTERNS):
            return DialogueDecision(
                action=DialogueAction.REJECT_INVALID,
                reason="Yêu cầu thực hiện hành động vượt quá thẩm quyền của trợ lý AI.",
                confidence=0.97,
                rejection_reason="unauthorized_action",
            )

        # 2. Escalate to human (respecting negation prefixes like "không cần gặp nhân viên")
        has_escalation_phrase = _matches_any(_HUMAN_ESCALATION_RE, raw_norm, norm_text)
        has_unnegated_esc = _has_unnegated_escalation(raw_norm) or _has_unnegated_escalation(norm_text)
        is_severe_complaint_escalation = (
            intent.primary_intent == IntentType.COMPLAINT
            and (
                has_unnegated_esc
                or bool(re.search(r"\b(nguoi\s*xu\s*ly|lien\s*he\s*truc\s*tiep)\b", raw_norm))
            )
        )
        if (
            has_unnegated_esc
            or (intent.primary_intent == IntentType.HUMAN_AGENT_REQUEST and not has_escalation_phrase)
            or is_severe_complaint_escalation
        ):
            return DialogueDecision(
                action=DialogueAction.ESCALATE_TO_HUMAN,
                reason="Khách hàng yêu cầu chuyển tiếp cho nhân viên/kỹ sư hỗ trợ trực tiếp.",
                confidence=max(intent.confidence, 0.92),
                needs_rag=intent.primary_intent == IntentType.COMPLAINT,
                target_services=target_services,
                requires_ticket_write=True,
                ticket_type="human_escalation",
            )

        # 3. Create support ticket (explicit ticket cues, phone/email capture, or TH18/TH19/TH20 urgent incidents)
        has_ticket_cue = _matches_any(_TICKET_CUE_RE, raw_norm, raw_norm_clean, norm_text)
        has_contact_capture = bool(phone or email)
        has_th18_incident = _matches_any(_INCIDENT_TH18_TICKET_RE, raw_norm, raw_norm_clean, norm_text)
        has_th20_incident = _matches_any(_INCIDENT_TH20_EXPIRED_TICKET_RE, raw_norm, raw_norm_clean, norm_text)
        recent_user_norm = " ".join(
            strip_vietnamese_tones(str(m.get("content") or "")).lower()
            for m in (getattr(ctx, "recent_messages", None) or [])[-4:]
            if m.get("role") == "user"
        )
        has_th19_outage_signal = _matches_any(_INCIDENT_TH19_OUTAGE_TICKET_RE, raw_norm, raw_norm_clean, norm_text)
        has_th19_urgent_ctx = (
            _matches_any(_INCIDENT_TH19_URGENT_CTX_RE, raw_norm, raw_norm_clean, norm_text)
            or bool(re.search(r"\b(mat\s+tien|quang\s+cao|khong\s+vao\s+duoc|khoi\s+dong\s+lai)\b", recent_user_norm))
            or bool(re.search(r"\b(bao\s+gio|khi\s+nao|kiem\s+tra\s+duoc\s+may\s+chu|web.{0,20}khong\s+vao\s+duoc)\b", raw_norm))
        )
        has_th19_incident = has_th19_outage_signal and has_th19_urgent_ctx

        if has_ticket_cue or has_contact_capture or has_th18_incident or has_th19_incident or has_th20_incident:
            # CTX-08 / BST-06 (K1-T12, K7-T4/T6): Don't attach unrelated VPS pricing or RAG docs on pure ticket/phone capture
            in_incident_ctx = (
                has_th18_incident
                or has_th19_incident
                or has_th20_incident
                or bool(
                    re.search(
                        r"\b(502|504|khong\s+ssh|khong\s+vao\s+duoc|su\s+co|sap|mat\s+ket\s+noi|gan\s+vao\s+phieu)\b",
                        f"{raw_norm} {recent_user_norm}",
                    )
                )
            )
            explicit_pricing_ask = (
                bool(explicit_plans_in_msg)
                or _matches_any(_PRICE_SPEC_CUE_RE, raw_norm, norm_text)
                or parse_vietnamese_budget(clean_msg) is not None
            )
            is_pure_ticket_or_phone_followup = (
                (has_ticket_cue or has_contact_capture)
                and not explicit_pricing_ask
                and not services_in_msg
                and not has_th18_incident
                and not has_th19_incident
                and not has_th20_incident
                and not _matches_any(_TECH_SYMPTOM_RE, raw_norm, raw_norm_clean, norm_text)
                and not _matches_any(_TECH_RAG_QUESTION_RE, raw_norm, norm_text)
            )
            if is_pure_ticket_or_phone_followup:
                co_sql = False
                co_rag = False
            else:
                if in_incident_ctx and not explicit_pricing_ask:
                    co_sql = False
                else:
                    co_sql = _has_sql_inquiry_cues(clean_msg, raw_norm, norm_text, intent, entities, ctx, explicit_plans, services_in_msg)
                co_rag = (
                    _has_rag_inquiry_cues(raw_norm, norm_text, intent)
                    or _matches_any(_URGENT_CUE_RE, raw_norm, norm_text)
                    or has_th18_incident
                    or has_th19_incident
                    or has_th20_incident
                )
            reason = (
                "Ghi nhận phiếu hỗ trợ sự cố khẩn cấp / khiếu nại (không cam kết ETA khi chưa kiểm tra thực tế)."
                if (has_th18_incident or has_th19_incident or has_th20_incident)
                else "Ghi nhận phiếu hỗ trợ hoặc thông tin liên hệ của khách hàng."
            )
            return DialogueDecision(
                action=DialogueAction.CREATE_SUPPORT_TICKET,
                reason=reason,
                confidence=0.95,
                needs_sql=co_sql,
                needs_rag=co_rag,
                target_services=target_services,
                requires_ticket_write=True,
                ticket_type="support_ticket",
            )

        # 4. Handle complaint
        is_negative_complaint = (
            intent.primary_intent == IntentType.COMPLAINT
            or IntentType.COMPLAINT in intent.intents
            or (
                entities.customer_sentiment == "Tiêu cực / Bức xúc"
                and _matches_any(
                    re.compile(r"\b(dich\s*vu|hoan\s*tien|hoa\s*don|tinh\s*tien|thai\s*do|cham|tre|loi)\b"),
                    raw_norm,
                    norm_text,
                )
            )
        )
        if is_negative_complaint:
            return DialogueDecision(
                action=DialogueAction.HANDLE_COMPLAINT,
                reason="Khách hàng phản ánh hoặc khiếu nại chất lượng dịch vụ/thanh toán.",
                confidence=max(intent.confidence, 0.88),
                needs_rag=True,
                target_services=target_services,
            )

        # Technical topics and concrete SQL questions take precedence over a stale
        # pending option or a recall hint from an earlier turn.
        budget = parse_vietnamese_budget(clean_msg)
        if _TECH_TOPIC_RE.search(raw_norm):
            asks_for_plan = budget is not None or bool(explicit_plans_in_msg)
            return DialogueDecision(
                action=DialogueAction.CONSULT_SERVICE if asks_for_plan else DialogueAction.RETRIEVE_RAG,
                reason="Câu hỏi chuyên môn cần tài liệu kỹ thuật.",
                confidence=0.93,
                needs_sql=asks_for_plan,
                needs_rag=True,
                target_services=target_services,
            )

        if is_catalog_overview(raw_norm):
            return DialogueDecision(
                action=DialogueAction.QUERY_DATABASE,
                reason="CATALOG_OVERVIEW",
                confidence=0.97,
                needs_sql=True,
            )

        if is_web_sizing_request(raw_norm) and ctx.budget_vnd is None:
            return DialogueDecision(
                action=DialogueAction.ASK_MORE_INFO,
                reason="Cần thêm thông tin để chọn cấu hình cho website bán hàng.",
                confidence=0.92,
                missing_slots=web_sizing_questions(rejected_plans=ctx.rejected_plans),
                target_services=["Cloud VPS", "Cloud Server"],
            )

        email_only = is_email_only(raw_norm)
        if email_only:
            target_services = ["Email Server"]
        email_sizing = email_only and re.search(r"\b\d+\s*(?:nhan vien|nguoi|user|tai khoan)\b", raw_norm)
        budget_selection = budget is not None and (
            (re.search(r"\bvps\b", raw_norm) and re.search(r"\b(?:vn|viet nam|noi dia|trong nuoc)\b", raw_norm))
            or re.search(r"\b(?:goi gpu|gpu phu hop)\b", raw_norm)
        )
        ram_upgrade = (
            is_ram_upgrade(raw_norm)
            and (budget is not None or ctx.budget_vnd is not None)
            and not _matches_any(_EXTRA_RAG_WITH_SQL_RE, raw_norm, norm_text)
        )
        # Keep constrained plan searches on the synchronous SQL path so a
        # rejected row cannot take a place in a limited shortlist before filtering.
        filter_rejections = (
            bool(ctx.rejected_plans)
            and (budget is not None or re.search(r"\b(?:cac goi|bang gia|re hon|manh hon|cao hon)\b", raw_norm))
            and not _matches_any(_TECH_RAG_QUESTION_RE, raw_norm, norm_text)
            and not _matches_any(_COMPARE_CUE_RE, raw_norm, norm_text)
        )
        if price_operation(raw_norm) or email_sizing or budget_selection or ram_upgrade or filter_rejections:
            return DialogueDecision(
                action=DialogueAction.QUERY_DATABASE,
                reason="Tra cứu gói và tính giá theo yêu cầu hiện tại.",
                confidence=0.96,
                needs_sql=True,
                target_services=target_services,
            )

        # 4b. State-machine deterministic actions for pending_options replies ("4", "gói 2", "không", "ở Hà Nội")
        if pending_resolution:
            rtype = pending_resolution.get("type")
            if rtype == "reject_pending":
                return DialogueDecision(
                    action=DialogueAction.DIRECT_REPLY,
                    reason="Khách hàng từ chối hoặc chưa cần đề xuất trước đó.",
                    confidence=0.92,
                    target_services=target_services,
                )
            if rtype == "invalid_option":
                max_opts = int(pending_resolution.get("max_options") or 1)
                return DialogueDecision(
                    action=DialogueAction.ASK_MORE_INFO,
                    reason="Số lựa chọn nằm ngoài danh sách vừa hiển thị.",
                    confidence=0.88,
                    missing_slots=[f"Chọn số hợp lệ từ 1 đến {max_opts} theo danh sách vừa gợi ý"],
                    target_services=target_services,
                )
            if rtype == "select_option":
                opt_kind = pending_resolution.get("kind")
                opt_val = str(pending_resolution.get("value") or "")
                if opt_kind == "service" and opt_val:
                    return DialogueDecision(
                        action=DialogueAction.QUERY_DATABASE,
                        reason=f"Khách hàng chọn nhóm dịch vụ {opt_val} từ danh sách gợi ý để xem các gói dịch vụ trong CSDL.",
                        confidence=0.93,
                        needs_sql=True,
                        needs_rag=False,
                        target_services=[opt_val],
                    )
                if opt_kind == "plan" and opt_val:
                    return DialogueDecision(
                        action=DialogueAction.QUERY_DATABASE,
                        reason=f"Khách hàng chọn gói {opt_val} để xem chi tiết cấu hình và giá.",
                        confidence=0.93,
                        needs_sql=True,
                        needs_rag=False,
                        target_services=target_services,
                    )
            if rtype == "provide_location":
                loc_val = str(pending_resolution.get("location") or "")
                return DialogueDecision(
                    action=DialogueAction.CONSULT_SERVICE if ctx.active_service != UNKNOWN_VALUE else DialogueAction.RETRIEVE_RAG,
                    reason=f"Khách hàng cung cấp địa điểm mong muốn ({loc_val}) để kiểm tra Datacenter và gói phù hợp.",
                    confidence=0.90,
                    needs_sql=ctx.active_service != UNKNOWN_VALUE,
                    needs_rag=True,
                    target_services=target_services,
                )

        # 5. Direct reply (Greetings / Thanks / Acks / Context Recap) — BEFORE out_of_scope!
        is_pure_greeting = bool(_GREETING_RE.match(raw_norm_clean))
        is_pure_thanks = bool(_THANKS_RE.match(raw_norm_clean))
        is_pure_ack = bool(_ACK_RE.match(raw_norm_clean)) and not intent.context_dependent
        is_context_recap = (
            bool(_CONTEXT_RECAP_RE.search(raw_norm_clean))
            or bool(getattr(ctx, "is_recall_query_this_turn", False))
        ) and not _matches_any(re.compile(r"\b(tao\s+phieu|mo\s+ticket|gui\s+yeu\s+cau|doi\s+sang|chuyen\s+sang|tang\s+ngan\s+sach)\b"), raw_norm, norm_text)
        if is_pure_greeting or is_pure_thanks or is_pure_ack or is_context_recap:
            return DialogueDecision(
                action=DialogueAction.DIRECT_REPLY,
                reason="Lời chào, cảm ơn, xác nhận ngắn hoặc hỏi tóm tắt ngữ cảnh phiên hiện tại.",
                confidence=0.94,
                target_services=target_services,
            )

        # 6. Out-of-scope rejection (do NOT reject IT infrastructure / tech-RAG / datacenter location questions)
        explicit_oos = intent.scores.get(IntentType.OUT_OF_SCOPE.value, 0.0) >= 0.70
        is_dc_location_q = is_datacenter_location_query(clean_msg, active_service=ctx.active_service)
        is_context_it_followup = (
            not explicit_oos
            and ctx.active_service != UNKNOWN_VALUE
            and (
                intent.context_dependent
                or is_dc_location_q
                or bool(extract_preferred_location(clean_msg))
                or _matches_any(re.compile(r"\b(goi|gia|cau\s*hinh|uu\s*dai|nang|ha|the\s*con)\b"), raw_norm, norm_text)
                or len(raw_norm_clean.split()) <= 18
            )
        )
        has_it_cue = (
            _matches_any(_IT_INFRA_CUE_RE, raw_norm, norm_text)
            or _matches_any(_TECH_RAG_QUESTION_RE, raw_norm, norm_text)
            or bool(services_in_msg)
            or bool(explicit_plans)
            or is_dc_location_q
        )
        if intent.primary_intent == IntentType.OUT_OF_SCOPE and not is_context_it_followup and not has_it_cue:
            return DialogueDecision(
                action=DialogueAction.REJECT_INVALID,
                reason="Câu hỏi nằm ngoài phạm vi dịch vụ hạ tầng CNTT của 168winwin.",
                confidence=max(intent.confidence, 0.85),
                rejection_reason="out_of_scope",
            )

        # 6b. Datacenter / Server placement location question ("đặt máy chủ ở đâu?", "có datacenter ở Hà Nội không?")
        if is_dc_location_q and not _matches_any(_COMPARE_CUE_RE, raw_norm, norm_text):
            asks_price_too = _matches_any(_PRICE_SPEC_CUE_RE, raw_norm, norm_text) or parse_vietnamese_budget(clean_msg) is not None
            return DialogueDecision(
                action=DialogueAction.CONSULT_SERVICE if asks_price_too else DialogueAction.RETRIEVE_RAG,
                reason="Câu hỏi về vị trí trung tâm dữ liệu (Datacenter) đặt máy chủ của 168winwin.",
                confidence=max(intent.confidence, 0.90),
                needs_sql=asks_price_too,
                needs_rag=True,
                target_services=target_services,
            )

        # 7. Troubleshoot error vs vague Ask More Info
        if intent.primary_intent == IntentType.TECHNICAL_SUPPORT:
            has_symptom = _matches_any(_TECH_SYMPTOM_RE, raw_norm, raw_norm_clean, norm_text)
            current_entities = turn_entities if turn_entities is not None else extract_entities(clean_msg, history=None)
            core_tokens = _POLITE_FILLER_RE.sub(" ", raw_norm_clean).split()
            if (
                not has_symptom
                and current_entities.service_interest == UNKNOWN_VALUE
                and ctx.active_service == UNKNOWN_VALUE
                and len(core_tokens) <= 5
            ):
                return DialogueDecision(
                    action=DialogueAction.ASK_MORE_INFO,
                    reason="Yêu cầu hỗ trợ kỹ thuật còn mơ hồ, chưa nêu rõ dịch vụ và triệu chứng lỗi.",
                    confidence=0.86,
                    missing_slots=["Dịch vụ đang gặp sự cố", "Mô tả lỗi / triệu chứng cụ thể"],
                )
            return DialogueDecision(
                action=DialogueAction.TROUBLESHOOT_ERROR,
                reason="Hướng dẫn chẩn đoán và xử lý sự cố kỹ thuật dựa trên tài liệu kỹ thuật.",
                confidence=max(intent.confidence, 0.85),
                needs_rag=True,
                target_services=target_services,
            )

        # 8. Compare services (explicit comparison cue AND >= 2 distinct plans or service categories)
        has_compare_cue = (
            intent.primary_intent != IntentType.PROMOTION
            and (
                _matches_any(_COMPARE_CUE_RE, raw_norm, norm_text)
                or (
                    intent.primary_intent == IntentType.COMPARISON
                    and not _matches_any(_TECH_RAG_QUESTION_RE, raw_norm, norm_text)
                    and "load balancer" not in raw_norm
                    and "khac nhau" not in raw_norm
                )
            )
        )
        if has_compare_cue:
            distinct_targets: list[str] = []
            for p in explicit_plans:
                if p not in distinct_targets:
                    distinct_targets.append(p)
            for s in services_in_msg:
                if s not in distinct_targets:
                    distinct_targets.append(s)
            if len(distinct_targets) < 2 and ctx.last_mentioned_plans:
                for p in ctx.last_mentioned_plans:
                    if p not in distinct_targets:
                        distinct_targets.append(p)
            if len(distinct_targets) < 2 and len(ctx.interested_services) >= 2:
                for s in ctx.interested_services:
                    if s not in distinct_targets:
                        distinct_targets.append(s)

            if len(distinct_targets) >= 2:
                return DialogueDecision(
                    action=DialogueAction.COMPARE_SERVICES,
                    reason="So sánh từ 2 gói dịch vụ hoặc dòng dịch vụ trở lên.",
                    confidence=max(intent.confidence, 0.90),
                    needs_sql=True,
                    needs_rag=True,
                    target_services=target_services,
                )

        # 9. Query database (pricing / specs / budget / sizing / colocation bandwidth)
        has_user_sizing = _matches_any(re.compile(r"\d+\s*(?:nguoi\s*dung|user|ccu|truy\s*cap\s*cung\s*luc)"), raw_norm, norm_text)
        has_colo_bw = _matches_any(re.compile(r"\d+\s*mbps"), raw_norm, norm_text) and (
            any(k in eff_raw_norm or k in eff_norm_text for k in ("colo", "cho dat", "rack")) or ctx.active_service == "Colocation"
        )
        is_competitor_cmp = bool(re.search(r"\b(ben\s+khac|ben\s+kia|doi\s+thu|nha\s+cung\s+cap\s+khac)\b", raw_norm))
        is_tech_rag_only = (
            _matches_any(_TECH_RAG_QUESTION_RE, raw_norm, norm_text)
            and not explicit_plans_in_msg
            and (parse_vietnamese_budget(clean_msg) is None or is_competitor_cmp)
        )
        is_sql_intent = intent.primary_intent in (IntentType.PRICING_INQUIRY, IntentType.SPEC_INQUIRY)
        is_consult_family_primary = intent.primary_intent in (
            IntentType.CONSULTATION,
            IntentType.SERVICE_REGISTRATION,
            IntentType.UPGRADE_DOWNGRADE,
        )
        is_budget_or_plan_query = (
            (parse_vietnamese_budget(clean_msg) is not None and not is_competitor_cmp)
            or bool(explicit_plans)
            or has_user_sizing
            or has_colo_bw
            or (
                intent.context_dependent
                and bool(ctx.last_mentioned_plans)
                and not _matches_any(_TECH_RAG_QUESTION_RE, raw_norm, norm_text)
                and not is_consult_family_primary
            )
        )
        is_relative_price_alt = bool(
            re.search(r"\b(re\s+hon|thap\s+hon|tiet\s+kiem\s+hon|manh\s+hon|cao\s+hon)\b", raw_norm)
            and not _matches_any(_EXTRA_RAG_WITH_SQL_RE, raw_norm, norm_text)
            and not _matches_any(_TECH_RAG_QUESTION_RE, raw_norm, norm_text)
        )
        is_multi_ext_plan_list = bool(
            re.search(r"\b(xem\s+cac\s+goi|cac\s+goi|bang\s*gia|gia\s+cac\s+goi)\b", raw_norm)
            and len(services_in_msg) >= 2
            and not _matches_any(
                re.compile(r"\b(khac\s+gi|uptime|sla|spf|dkim|hoan\s+tien|chinh\s+sach|khuyen\s+mai|uu\s+dai)\b"),
                raw_norm,
                norm_text,
            )
        )
        if (
            is_multi_ext_plan_list
            or (
                (
                    is_sql_intent
                    or is_relative_price_alt
                    or (is_budget_or_plan_query and not is_consult_family_primary)
                )
                and not is_tech_rag_only
                and not is_competitor_cmp
            )
        ):
            has_non_sql_intent = any(
                i not in (IntentType.PRICING_INQUIRY, IntentType.SPEC_INQUIRY, IntentType.SERVICE_DISCOVERY)
                for i in intent.intents
            )
            has_rag_only_service = any(s in _RAG_ONLY_SERVICES for s in target_services) or (
                not target_services and ctx.active_service in _RAG_ONLY_SERVICES
            )
            # BST-04/BST-05: Keep pure relative-price ("rẻ hơn") and pure extended plan listing SQL-first
            # (chat_service automatically falls back to RAG when SQL returns 0 rows!)
            needs_extra_rag = (
                False
                if (is_relative_price_alt or is_multi_ext_plan_list)
                else (
                    _matches_any(_EXTRA_RAG_WITH_SQL_RE, raw_norm, norm_text)
                    or has_non_sql_intent
                    or has_rag_only_service
                )
            )
            return DialogueDecision(
                action=DialogueAction.QUERY_DATABASE,
                reason="Truy vấn trực tiếp giá, thông số cấu hình hoặc lọc ngân sách từ bảng service_plans.",
                confidence=max(intent.confidence, 0.88),
                needs_sql=True,
                needs_rag=needs_extra_rag,
                target_services=target_services,
            )

        # 10 & 11. Ask more info vs Consult service (for CONSULTATION, SERVICE_DISCOVERY, SERVICE_REGISTRATION, UPGRADE_DOWNGRADE)
        consult_family = {
            IntentType.CONSULTATION,
            IntentType.SERVICE_DISCOVERY,
            IntentType.SERVICE_REGISTRATION,
            IntentType.UPGRADE_DOWNGRADE,
        }
        if intent.primary_intent in consult_family:
            # Expired-VPS incident recovery context: don't pitch new VPS sales plans for "trên VPS có database quan trọng"
            if (
                re.search(r"\b(het\s+han|quen\s+gia\s+han|bi\s+xoa)\b", recent_user_norm)
                and not parse_vietnamese_budget(clean_msg)
                and not re.search(r"\b(thue\s+moi|mua\s+goi|nang\s+cap|gia\s+bao\s+nhieu)\b", raw_norm)
            ):
                return DialogueDecision(
                    action=DialogueAction.RETRIEVE_RAG,
                    reason="Khách hàng đang mô tả dữ liệu quan trọng trên VPS hết hạn cần kiểm tra khôi phục.",
                    confidence=0.88,
                    needs_rag=True,
                    target_services=target_services,
                )

            # General overview/definition discovery questions route to retrieve_rag (step 12)
            if intent.primary_intent == IntentType.SERVICE_DISCOVERY and _matches_any(_GENERAL_DISCOVERY_RE, raw_norm, norm_text) and not explicit_plans:
                return DialogueDecision(
                    action=DialogueAction.RETRIEVE_RAG,
                    reason="Câu hỏi tìm hiểu tổng quan dịch vụ hoặc công nghệ từ kho tri thức RAG.",
                    confidence=max(intent.confidence, 0.82),
                    needs_rag=True,
                    target_services=target_services,
                )

            current_entities = turn_entities if turn_entities is not None else extract_entities(clean_msg, history=None)
            has_service_anchor = (
                bool(services_in_msg)
                or current_entities.service_interest != UNKNOWN_VALUE
                or ctx.active_service != UNKNOWN_VALUE
                or bool(explicit_plans)
            )
            has_use_case_anchor = (
                current_entities.use_case != UNKNOWN_VALUE
                or ctx.technical_requirements.get("use_case", UNKNOWN_VALUE) != UNKNOWN_VALUE
            )
            has_budget_anchor = (
                parse_vietnamese_budget(clean_msg) is not None
                or current_entities.budget != UNKNOWN_VALUE
                or ctx.budget_text != UNKNOWN_VALUE
                or ctx.budget_vnd is not None
            )
            hw = current_entities.hardware_requirements
            has_hw_anchor = any(
                val != UNKNOWN_VALUE
                for val in (
                    hw.cpu,
                    hw.ram,
                    hw.gpu,
                    hw.ssd,
                    ctx.technical_requirements.get("cpu", UNKNOWN_VALUE),
                    ctx.technical_requirements.get("ram", UNKNOWN_VALUE),
                    ctx.technical_requirements.get("gpu", UNKNOWN_VALUE),
                    ctx.technical_requirements.get("ssd", UNKNOWN_VALUE),
                )
            )
            has_plan_anchor = bool(ctx.last_mentioned_plans)

            has_detail_anchor = (
                has_use_case_anchor
                or has_budget_anchor
                or has_hw_anchor
                or has_plan_anchor
                or has_user_sizing
                or bool(explicit_plans)
                or bool(pending_resolution)
            )
            if not (has_service_anchor or has_detail_anchor):
                missing: list[str] = ["Dịch vụ quan tâm", "Mục đích sử dụng", "Ngân sách dự kiến"]
                return DialogueDecision(
                    action=DialogueAction.ASK_MORE_INFO,
                    reason="Chưa đủ thông tin neo (dịch vụ, mục đích, ngân sách hoặc cấu hình) để tư vấn chính xác.",
                    confidence=0.88,
                    missing_slots=missing,
                )

            # Vague consultation with ONLY a service name (e.g. "tôi cần tư vấn vps") and zero context/details:
            # ask 1-2 brief clarifying questions instead of dumping the entire price list.
            # Also allow after a simple greeting (recent_messages has no prior clarifying question or service plans).
            last_asst_norm = ""
            for m in reversed(ctx.recent_messages or []):
                if m.get("role") == "assistant":
                    last_asst_norm = normalize_vietnamese_text(str(m.get("content") or ""))
                    break
            already_asked_clarify = bool(
                last_asst_norm
                and re.search(r"\b(muc\s+dich\s+su\s+dung|ngan\s+sach\s+du\s+kien|chia\s+se\s+them)\b", last_asst_norm)
            )
            is_bare_service_consult = (
                intent.primary_intent == IntentType.CONSULTATION
                and has_service_anchor
                and not has_detail_anchor
                and not already_asked_clarify
                and not ctx.pending_options
                and ctx.preferred_location == UNKNOWN_VALUE
                and not ctx.soft_constraints
                and len(norm_text.split()) <= 10
                and re.search(r"\b(tu\s+van|can\s+thue|muon\s+thue|chon\s+goi|goi\s+y)\b", norm_text)
                and not re.search(r"\b(gia|bang\s+gia|bao\s+nhieu|re\s+nhat|chi\s+phi|thong\s+so|cau\s+hinh|chay\s+duoc|tool)\b", norm_text)
            )
            if is_bare_service_consult:
                return DialogueDecision(
                    action=DialogueAction.ASK_MORE_INFO,
                    reason="Khách chỉ nêu tên dịch vụ, chưa có mục đích sử dụng, ngân sách hoặc cấu hình cụ thể.",
                    confidence=0.88,
                    missing_slots=["Mục đích sử dụng (web, app, AI, email...)", "Ngân sách dự kiến / tháng"],
                    target_services=target_services,
                )

            return DialogueDecision(
                action=DialogueAction.CONSULT_SERVICE,
                reason="Tư vấn chọn gói dịch vụ phù hợp dựa trên nhu cầu/ngân sách và dữ liệu CSDL + RAG.",
                confidence=max(intent.confidence, 0.86),
                needs_sql=True,
                needs_rag=True,
                target_services=target_services,
            )

        # 12. Retrieve RAG (knowledge/policy/payment/renewal/promotion/migration/fallback)
        # If asking promotion AND plan list/pricing together, enable both SQL and RAG.
        # Also enable SQL when asking promotion of a specific referenced plan (e.g. K2-T4 "VPS Global A")
        # so the LLM sees the exact plan record (ram_bonus_gb/promotion) and never conflates plans.
        promo_list_sql = (
            intent.primary_intent == IntentType.PROMOTION
            and bool(re.search(r"\b(co\s+nhung\s+goi\s+nao|cac\s+goi|bang\s*gia|gia\s+bao\s+nhieu)\b", raw_norm))
        )
        promo_plan_sql = (
            intent.primary_intent == IntentType.PROMOTION
            and bool(explicit_plans or ctx.last_mentioned_plans)
        )
        return DialogueDecision(
            action=DialogueAction.QUERY_DATABASE if promo_list_sql else DialogueAction.RETRIEVE_RAG,
            reason=(
                "Truy vấn đồng thời danh sách gói dịch vụ (SQL) và chính sách khuyến mãi (RAG)."
                if promo_list_sql
                else "Truy xuất kiến thức kỹ thuật hoặc chính sách dịch vụ từ kho tài liệu RAG."
            ),
            confidence=max(intent.confidence, 0.80),
            needs_sql=promo_list_sql or promo_plan_sql,
            needs_rag=True,
            target_services=target_services,
        )

    def persist_dialogue_action(
        self,
        decision: DialogueDecision,
        ctx: CustomerContext,
        message: str,
    ) -> dict:
        if not decision.requires_ticket_write:
            return {}

        _safe_ensure_schema()
        clean_msg = _strip_zero_width(message).strip()
        raw_norm = strip_vietnamese_tones(clean_msg).lower()
        norm_msg = normalize_vietnamese_text(clean_msg)
        msg_phone, msg_email = extract_contacts(clean_msg)
        phone = msg_phone or ctx.phone
        email = msg_email or ctx.email

        ticket_type: str = decision.ticket_type or (
            "human_escalation" if decision.action == DialogueAction.ESCALATE_TO_HUMAN else "support_ticket"
        )
        prefix = "ESC" if ticket_type == "human_escalation" else "TKT"
        ticket_status = "open" if (phone or email) else "pending_contact"

        if _matches_any(_URGENT_CUE_RE, raw_norm, norm_msg):
            priority = "urgent"
        elif decision.action == DialogueAction.ESCALATE_TO_HUMAN or "khieu nai" in raw_norm or "khieu nai" in norm_msg or "buc minh" in raw_norm or "buc minh" in norm_msg:
            priority = "high"
        else:
            priority = "normal"

        assigned_team = "Kỹ thuật" if _matches_any(_TECH_TEAM_CUE_RE, raw_norm, norm_msg) else "CSKH"
        service_interest = (
            ", ".join(decision.target_services)
            if decision.target_services
            else (ctx.active_service if ctx.active_service != UNKNOWN_VALUE else "Hạ tầng CNTT")
        )
        customer_name = ctx.full_name or "Khách hàng từ Live Chat"
        issue_summary = clean_msg[:500] or f"Yêu cầu {ticket_type} từ Live Chat"
        context_snapshot = {
            "session_token": ctx.session_token,
            "active_service": ctx.active_service,
            "interested_services": ctx.interested_services,
            "budget_text": ctx.budget_text,
            "budget_vnd": ctx.budget_vnd,
            "technical_requirements": ctx.technical_requirements,
            "last_mentioned_plans": ctx.last_mentioned_plans,
        }

        ts = _now_iso()
        ticket_code = ""
        tables_written: list[str] = []

        try:
            with get_connection() as conn:
                for _ in range(5):
                    candidate_code = f"{prefix}-{secrets.token_hex(3).upper()}"
                    try:
                        with conn.cursor() as cur:
                            cur.execute(
                                """
                                INSERT INTO support_tickets (
                                    ticket_code, session_id, profile_id, ticket_type, dialogue_action,
                                    priority, status, customer_name, phone, email,
                                    service_interest, issue_summary, context_snapshot, assigned_team,
                                    created_at, updated_at
                                ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s::jsonb, %s, %s, %s);
                                """,
                                (
                                    candidate_code,
                                    ctx.session_id,
                                    ctx.profile_id,
                                    ticket_type,
                                    decision.action.value,
                                    priority,
                                    ticket_status,
                                    customer_name,
                                    phone,
                                    email,
                                    service_interest,
                                    issue_summary,
                                    json.dumps(context_snapshot, ensure_ascii=False),
                                    assigned_team,
                                    ts,
                                    ts,
                                ),
                            )
                            tables_written.append("support_tickets")

                            if phone:
                                cur.execute(
                                    """
                                    INSERT INTO contact_leads (
                                        ticket_code, session_id, full_name, phone, email,
                                        service_interest, note, status, created_at
                                    ) VALUES (%s, %s, %s, %s, %s, %s, %s, 'new', %s);
                                    """,
                                    (
                                        candidate_code,
                                        ctx.session_id,
                                        customer_name,
                                        phone,
                                        email or "",
                                        service_interest,
                                        clean_msg[:400],
                                        ts,
                                    ),
                                )
                                tables_written.append("contact_leads")
                        conn.commit()
                        ticket_code = candidate_code
                        break
                    except psycopg.errors.UniqueViolation:
                        conn.rollback()
                        tables_written.clear()
                        continue
        except Exception as exc:
            status_payload = {
                "persisted": False,
                "type": ticket_type,
                "status": "pending_retry",
                "reason": type(exc).__name__,
                "requiresContact": phone is None and email is None,
                "tables": [],
            }
            decision.action_status = status_payload
            return status_payload

        if not ticket_code:
            raise RuntimeError("Failed to generate unique ticket_code after 5 attempts.")

        status_payload = {
            "persisted": True,
            "type": ticket_type,
            "ticketCode": ticket_code,
            "status": ticket_status,
            "requiresContact": phone is None and email is None,
            "tables": tables_written,
        }
        decision.action_status = status_payload
        return status_payload


_default_dialogue_manager = DialogueManager()


def decide_action(
    message: str,
    ctx: CustomerContext,
    intent: IntentResult,
    entities: EntityExtractionResult,
    effective_query: str | None = None,
    pending_resolution: dict | None = None,
    turn_entities: EntityExtractionResult | None = None,
) -> DialogueDecision:
    decision = _default_dialogue_manager.decide_action(
        message,
        ctx,
        intent,
        entities,
        effective_query=effective_query,
        pending_resolution=pending_resolution,
        turn_entities=turn_entities,
    )
    bind_sql_turn(message, ctx if decision.needs_sql and not decision.needs_rag else None)
    return decision


def persist_dialogue_action(
    decision: DialogueDecision,
    ctx: CustomerContext,
    message: str,
) -> dict:
    return _default_dialogue_manager.persist_dialogue_action(decision, ctx, message)

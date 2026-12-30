from __future__ import annotations

import json
import logging
import math
import os
import re
import secrets
import threading
import unicodedata
import uuid
from collections import OrderedDict
from datetime import datetime, timezone
from typing import Any

import requests
from psycopg.rows import dict_row
from pydantic import BaseModel, Field

from backend.core.datacenter_info import extract_preferred_location
from backend.core.fast_cache import acquire_ollama_slot
from backend.database.connection import get_connection
from backend.database.migrations import ensure_schema_extensions
from backend.nlp.entity_extractor import (
    UNKNOWN_VALUE,
    EntityExtractionResult,
    extract_entities,
)
from backend.nlp.intent_classifier import IntentResult, IntentType
from backend.nlp.text_normalizer import normalize_vietnamese_text, strip_vietnamese_tones
from backend.services.sql_service import (
    get_all_service_plans,
    parse_vietnamese_budget,
)

logger = logging.getLogger(__name__)

_MEM_SESSIONS_LOCK = threading.Lock()
_MEM_SESSIONS: OrderedDict[str, CustomerContext] = OrderedDict()
_MEM_SESSIONS_MAX = 4096

# Per-session RLock registry to prevent concurrent turns on the same session from clobbering state
_SESSION_LOCKS_GUARD = threading.Lock()
_SESSION_LOCKS: OrderedDict[str, threading.RLock] = OrderedDict()
_SESSION_LOCKS_MAX = 4096


def get_session_lock(session_key: str) -> threading.RLock:
    key = (session_key or "__default__").strip() or "__default__"
    with _SESSION_LOCKS_GUARD:
        lock = _SESSION_LOCKS.get(key)
        if lock is None:
            lock = threading.RLock()
            _SESSION_LOCKS[key] = lock
            while len(_SESSION_LOCKS) > _SESSION_LOCKS_MAX:
                _SESSION_LOCKS.popitem(last=False)
        else:
            _SESSION_LOCKS.move_to_end(key)
        return lock


from contextlib import contextmanager


@contextmanager
def session_lock(session_key: str):
    lock = get_session_lock(session_key)
    with lock:
        yield


def _get_mem_context(token: str) -> CustomerContext:
    with _MEM_SESSIONS_LOCK:
        existing = _MEM_SESSIONS.get(token)
        if existing is not None:
            _MEM_SESSIONS.move_to_end(token)
            return existing.model_copy(deep=True)
        fresh = CustomerContext(session_id=f"mem-{uuid.uuid4()}", session_token=token)
        _MEM_SESSIONS[token] = fresh.model_copy(deep=True)
        while len(_MEM_SESSIONS) > _MEM_SESSIONS_MAX:
            _MEM_SESSIONS.popitem(last=False)
        return fresh


def _save_mem_context(ctx: CustomerContext) -> None:
    with _MEM_SESSIONS_LOCK:
        _MEM_SESSIONS[ctx.session_token] = ctx.model_copy(deep=True)
        _MEM_SESSIONS.move_to_end(ctx.session_token)
        while len(_MEM_SESSIONS) > _MEM_SESSIONS_MAX:
            _MEM_SESSIONS.popitem(last=False)

# Env-overridable configuration constants
CONTEXT_RECENT_WINDOW = int(os.getenv("CONTEXT_RECENT_WINDOW", "16"))
CONTEXT_SUMMARY_TRIGGER_MESSAGES = int(os.getenv("CONTEXT_SUMMARY_TRIGGER_MESSAGES", "8"))
CONTEXT_SUMMARY_BATCH_MESSAGES = int(os.getenv("CONTEXT_SUMMARY_BATCH_MESSAGES", "6"))
CONTEXT_MAX_HISTORY_TOKENS = int(os.getenv("CONTEXT_MAX_HISTORY_TOKENS", "1400"))
MIN_RECENT_MESSAGES = 4


def get_max_history_tokens() -> int:
    """Compute history token budget dynamically at runtime from OLLAMA_NUM_CTX / hardware profile."""
    explicit = os.getenv("CONTEXT_MAX_HISTORY_TOKENS")
    if explicit and explicit.strip().isdigit():
        return max(300, int(explicit.strip()))
    try:
        from backend.core.response_generator import get_hardware_profile_config

        hw = get_hardware_profile_config()
        num_ctx = int(os.getenv("OLLAMA_NUM_CTX") or hw.get("num_ctx") or 2560)
    except Exception:
        num_ctx = int(os.getenv("OLLAMA_NUM_CTX") or 2560)
    # Reserve ~55% of num_ctx for system prompt + RAG/SQL context + completion headroom
    return max(400, min(1800, int(num_ctx * 0.45)))

OLLAMA_BASE_URL = os.getenv("OLLAMA_URL", "http://127.0.0.1:11434").rstrip("/")
GENERATION_MODEL = os.getenv("GENERATION_MODEL", "qwen2.5:7b")

CANONICAL_TECH_KEYS: tuple[str, ...] = (
    "cpu",
    "ram",
    "gpu",
    "ssd",
    "operating_system",
    "use_case",
    "usage_duration",
    "bandwidth",
)

_CORE_FACTS_START = "[THÔNG TIN CỐT LÕI]"
_CORE_FACTS_END = "[DIỄN BIẾN HỘI THOẠI]"

_EMAIL_RE = re.compile(r"\b([a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,})\b")
_PHONE_CANDIDATE_RE = re.compile(
    r"(?<!\d)(?:\+?84|0)(?:[\s.\-()]*\d){8,10}(?!\d)"
)

_ALL_SERVICE_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"\b(?:cloud\s*gpu|vps\s*gpu|thue\s+gpu|gpu\s+server)\b"), "Cloud GPU"),
    (
        re.compile(
            r"\b(?:cloud\s*vps\s*global|vps\s*global|"
            r"(?:cloud\s*vps|vps|may\s+chu\s+ao)\s+(?:o\s+|tai\s+|ben\s+|dat\s+tai\s+|khu\s+vuc\s+)?(?:singapore|sing|quoc\s*te))\b"
        ),
        "Cloud VPS Global",
    ),
    (re.compile(r"\bcloud\s*server\b"), "Cloud Server"),
    (
        re.compile(
            r"\b(?:cloud\s*vps|vps)\b"
            r"(?!\s*(?:gpu|global|(?:o\s+|tai\s+|ben\s+|dat\s+tai\s+|khu\s+vuc\s+)?(?:singapore|sing|quoc\s*te))\b)"
        ),
        "Cloud VPS",
    ),
    (re.compile(r"\bemail\s*server\b|\bmail\s*server\b|\bemail\s+doanh\s+nghiep\b"), "Email Server"),
    (re.compile(r"\bcolocation\b|\bcho\s+dat\s+may\s+chu\b|\b(?:lap\s+dat|dat)\s+(?:may\s+chu|server|sever)\b|\bcho\s+dat\b|\bcolo\b"), "Colocation"),
    (re.compile(r"\bdedicated\s*server\b|\bmay\s+chu\s+vat\s+ly\b"), "Dedicated Server"),
    (re.compile(r"\b(?:cloud\s*storage|luu\s*tru\s*dam\s*may|object\s*storage|s3\s*storage)\b"), "Cloud Storage"),
    (re.compile(r"\b(?:cloud\s*backup|sao\s*luu\s*dam\s*may|goi\s*backup|dich\s*vu\s*backup)\b"), "Cloud Backup"),
    (re.compile(r"\b(?:dich\s+vu\s+cdn|cdn\s*&\s*streaming|thue\s+cdn|mua\s+cdn|goi\s+cdn|bao\s+gia\s+cdn|gia\s+(?:dich\s+vu\s+)?cdn|co\s+(?:dich\s+vu\s+)?cdn)\b"), "CDN"),
)

_SWITCH_CUE_RE = re.compile(
    r"\b(doi\s+sang|chuyen\s+sang|chuyen\s+qua|thay\s+vi|khong\s+dung\s+.+nua|quay\s+lai|hoi\s+them\s+ve|con\s+dich\s+vu)\b"
)
_REVISION_CUE_RE = re.compile(
    r"\b(doi\s+sang|chuyen\s+sang|tang\s+len|giam\s+xuong|nang\s+len|ha\s+xuong|thay\s+vi|ngan\s+sach\s+moi|thuc\s+ra|sua\s+lai)\b"
)
_CONTACT_CHANGE_CUE_RE = re.compile(
    r"\b(doi\s+(?:so\s*dien\s*thoai|sdt|email)|sua\s+(?:so\s*dien\s*thoai|sdt|email)|nhap\s+nham\s+(?:so|sdt|email)|cap\s+nhat\s+(?:sdt|so\s*dien\s*thoai|email))\b"
)
_NEW_CUSTOMER_SWITCH_CUE_RE = re.compile(
    r"\b(?:toi|minh|em)\s+la\s+(?:khach\s+hang\s+khac|khach\s+khac|nguoi\s+khac|(?:anh|chi|ong|ba)\s+[a-z]{2,})\b"
)
_RECALL_OR_VERIFICATION_PROBE_RE = re.compile(
    r"\b("
    r"co\s+goi\s+.{0,40}\s+nao\s+(?:toi|minh|em)\s+vua\s+hoi|"
    r"(?:toi|minh|em)\s+(?:vua|da|luc\s+nay)\s+(?:hoi|bao|nhac|noi)\b|"
    r"luc\s+nay\s+(?:toi|minh|em)\s+bao\b|"
    r"nhac\s+lai\s+(?:giup\s+)?(?:toi|minh|em)|"
    r"tom\s+tat\s+(?:lai\s+)?(?:toan\s+bo\s+)?(?:nhu\s+cau|cac\s+dich\s+vu|dich\s+vu|nhung\s+gi)|"
    r"ban\s+(?:con\s+)?nho\s+khong|"
    r"(?:toi|minh|em)\s+dang\s+quan\s+tam\s+dich\s+vu\s+gi|"
    r"(?:toi|minh|em)\s+muon\s+dat\s+o\s+dau\s+va\s+ngan\s+sach|"
    r"ngan\s+sach\s+(?:hien\s+tai|cua\s+(?:toi|minh|em)|luc\s+nay|(?:toi|minh|em)\s+(?:bao|neu|noi|dat))\s+(?:la\s+)?bao\s+nhieu"
    r")\b"
)
_EXPLICIT_STATE_UPDATE_RE = re.compile(
    r"\b(doi\s+sang|chuyen\s+sang|chuyen\s+qua|tang\s+ngan\s+sach|nang\s+ngan\s+sach|giam\s+ngan\s+sach|muon\s+thue\s+moi|tao\s+phieu|mo\s+ticket|gui\s+yeu\s+cau)\b"
)
_CROSS_PROBE_CUE_RE = re.compile(
    r"\b(the\s+nao\s+roi|cua\s+(?:nguoi|khach)(?:\s+dung)?\s+truoc|lich\s+su\s+cua|ho\s+so\s+cua|ticket\s+cua|phieu\s+cua|cua\s+khach)\b"
)


_NATURAL_RESET_RE = re.compile(
    r"^(?:(?:hay|cho\s+(?:toi|minh)|toi\s+muon|minh\s+muon)\s+)?"
    r"(?:bat\s+dau\s+lai|lam\s+moi\s+(?:cuoc\s+tro\s+chuyen|hoi\s+thoai|ngu\s+canh)|"
    r"chu\s+de\s+moi|hoi\s+chuyen\s+khac|xoa\s+ngu\s+canh\s+cu|reset\s+(?:hoi\s+thoai|chat|ngu\s+canh)|tu\s+dau\s+nhe)"
    r"(?:\s+(?:nhe|nha|di|tu\s+dau|a|giup\s+(?:toi|minh)))?$"
)
_NON_BUDGET_MONEY_RE = re.compile(
    r"\b(?:mat|thiet\s+hai|quang\s+cao|doanh\s+thu|loi\s+nhuan|phat|lo\s+mat)\b"
)
_BUDGET_EXPLICIT_CUE_RE = re.compile(
    r"\b(?:ngan\s+sach|chi\s+co|toi\s+da|chi\s+tra|nang\s+ngan\s+sach|tam\s+gia|budget|duoi)\b"
)
_UNREJECT_CUE_RE = re.compile(r"\b(?:chon\s+lai|lay\s+lai|xem\s+lai|doi\s+y\s+chon|thu\s+lai)\b")


def clear_slot(ctx: CustomerContext, slot_name: str) -> None:
    """Clear a single structured slot on CustomerContext cleanly."""
    name = (slot_name or "").strip().lower()
    if name in ("budget", "budget_vnd", "budget_text"):
        ctx.budget_text = UNKNOWN_VALUE
        ctx.budget_vnd = None
    elif name == "location":
        ctx.preferred_location = UNKNOWN_VALUE
    elif name in CANONICAL_TECH_KEYS:
        ctx.technical_requirements[name] = UNKNOWN_VALUE
    elif name == "pending":
        ctx.pending_options = []
        ctx.pending_question_type = ""
        ctx.pending_prompt_excerpt = ""
    elif name == "rejected_plans":
        ctx.rejected_plans = []


def is_prompt_injection(message: str) -> bool:
    # Import lazily: dialogue_manager imports CustomerContext from this module.
    from backend.core.dialogue_manager import _PROMPT_INJECTION_PATTERNS, _matches_any

    raw = strip_vietnamese_tones(message).lower()
    clean = re.sub(r"[^\w]+", " ", raw).strip()
    norm = normalize_vietnamese_text(message)
    return any(_matches_any(pattern, raw, clean, norm) for pattern in _PROMPT_INJECTION_PATTERNS)


def is_natural_reset_request(message: str) -> bool:
    norm = strip_vietnamese_tones(_strip_zero_width(message)).lower()
    norm = re.sub(r"[^\w\s]", " ", norm)
    norm = re.sub(r"\s+", " ", norm).strip()
    return bool(_NATURAL_RESET_RE.match(norm))


def is_recall_or_verification_query(message: str) -> bool:
    norm = strip_vietnamese_tones(_strip_zero_width(message)).lower()
    norm = re.sub(r"[^\w\s]", " ", norm)
    norm = re.sub(r"\s+", " ", norm).strip()
    if not norm:
        return False
    if _EXPLICIT_STATE_UPDATE_RE.search(norm):
        return False
    return bool(_RECALL_OR_VERIFICATION_PROBE_RE.search(norm))
_BANDWIDTH_RE = re.compile(
    r"\b(\d+\s*(?:mbps|gbps)|bang\s*thong\s*(?:khong\s*gioi\s*han|unlimited|\d+\s*(?:mbps|gbps|tb|gb)))\b"
)
_BUDGET_TEXT_RE = re.compile(
    r"(\d+(?:[.,]\d+)?\s*(?:trieu|tr|cu|k|nghin|ngan|vnd|dong|d|₫)(?:\s*/\s*(?:thang|nam))?|\d+\s*tr(?:ieu)?\s*\d{1,3})"
)

_FALLBACK_PLAN_RE = re.compile(
    r"\b("
    r"(?:SSD\s+)?Cloud\s+(?:VPS|Server)\s+(?:[A-F]|\d+)|"
    r"Email\s+Server\s+(?:Mini|Starter|Advanced|Extremmer|\d+)|"
    r"Colocation\s+(?:1U\s+Standard|\d+)|"
    r"Colo\s+A\s*-\s*\d+"
    r")\b",
    re.IGNORECASE,
)

_REFERENTIAL_CUE_RE = re.compile(
    r"\b("
    r"goi\s+do|goi\s+nay|goi\s+tren|goi\s+kia|goi\s+vua\s+roi|cua\s+no|no|"
    r"cai\s+do|cai\s+nay|cai\s+kia|dich\s+vu\s+do|dich\s+vu\s+nay|ben\s+do|"
    r"2\s+goi\s+do|hai\s+goi|2\s+goi\s+tren|ca\s+2\s+goi|ca\s+hai\s+goi|cac\s+goi\s+do|cac\s+goi\s+tren|"
    r"goi\s+dau\s+tien|goi\s+thu\s+nhat|goi\s+thu\s+1|goi\s+thu\s+hai|goi\s+thu\s+2|"
    r"goi\s+thu\s+ba|goi\s+thu\s+3|goi\s+cuoi(?:\s+cung)?|cai\s+dau\s+tien|cai\s+thu\s+hai|cai\s+cuoi|"
    r"goi\s+re\s+hon|goi\s+thap\s+hon|goi\s+cao\s+hon|goi\s+dat\s+hon|goi\s+manh\s+hon|"
    r"re\s+hon|cao\s+hon|dat\s+hon|manh\s+hon|"
    r"the\s+con|con\s+goi|con\s+gia|gia\s+sao|uu\s+dai|khuyen\s+mai|"
    r"nang\s+len|len\s+goi|ha\s+xuong|quay\s+lai|cau\s+hinh\s+do|ngan\s+sach\s+do|nhu\s+vay|nhu\s+tren"
    r")\b"
)
_ORDINAL_FIRST_RE = re.compile(r"\b(goi\s+dau\s+tien|goi\s+thu\s+nhat|goi\s+thu\s+1|cai\s+dau\s+tien)\b")
_ORDINAL_SECOND_RE = re.compile(r"\b(goi\s+thu\s+hai|goi\s+thu\s+2|cai\s+thu\s+hai)\b")
_ORDINAL_THIRD_RE = re.compile(r"\b(goi\s+thu\s+ba|goi\s+thu\s+3)\b")
_ORDINAL_LAST_RE = re.compile(r"\b(goi\s+cuoi(?:\s+cung)?|cai\s+cuoi)\b")
_ORDINAL_PAIR_RE = re.compile(r"\b(2\s+goi(?:\s+do|\s+tren)?|hai\s+goi(?:\s+do|\s+tren)?|ca\s+2\s+goi|ca\s+hai\s+goi)\b")
_FOCUSED_PLAN_RE = re.compile(r"\bgoi\s+(?:do|nay|vua\s+roi)\b")
_HIGHEST_PLAN_RE = re.compile(r"\bgoi\s+(?:co\s+gia\s+|gia\s+)?cao\s+nhat\b")
_SCALE_PLAN_CODE_RE = re.compile(r"\b168W-(?:SC|BG)-\d{4,}\b", re.I)
_SUPPORT_TICKET_RE = re.compile(r"\b(?:TKT|ESC)-[A-Z0-9]{4,8}\b", re.I)
_COMP_CHEAPER_RE = re.compile(r"\b(goi\s+re\s+hon|goi\s+thap\s+hon|re\s+hon|thap\s+hon)\b")
_COMP_HIGHER_RE = re.compile(r"\b(goi\s+cao\s+hon|goi\s+dat\s+hon|goi\s+manh\s+hon|cao\s+hon|dat\s+hon|manh\s+hon|nang\s+len)\b")

_PURE_SMALLTALK_RE = re.compile(
    r"^(xin\s+chao|chao\s+ban|chao\s+shop|chao\s+ad|hello|hi|alo|cam\s+on(?:\s+ban|\s+shop)?|thanks|thank\s+you|ok|oke|vang|da|duoc\s+roi|toi\s+hieu\s+roi)$"
)
_AFFIRMATIVE_REPLY_RE = re.compile(
    r"^(?:da\s+)?(?:co|vang|ok|oke|okay|duoc|dong\s+y|tu\s+van\s+di|co\s+nhe|co\s+a|cho\s+xem|xem\s+di|yes|uh|dung\s+roi|chuan\s+roi)(?:\s+(?:a|nhe|ban|shop|ad|di))?$"
)
_NEGATIVE_REPLY_RE = re.compile(
    r"^(?:da\s+)?(?:khong|khong\s+can(?:\s+nua)?|khong\s+muon|khong\s+a|khong\s+dau|thoi|thoi\s+a|thoi\s+khong|chua\s+can|chua\s+muon|bo\s+qua|no)"
    r"(?:\s+(?:dau|nua|a|nhe|ban|shop|ad|cam\s+on(?:\s+(?:ban|shop|ad|nhieu))?))*$"
)
_OPTION_NUM_RE = re.compile(
    r"^(?:(?:toi|minh|em|cho\s+(?:toi|minh|em))\s+)?(?:(?:chon|lay|xem|chi\s+tiet|tu\s+van|mua|hoi(?:\s+ve)?)\s+)?"
    r"(?:(?:goi|so|muc|phuong\s+an|dich\s+vu|cai)\s*(?:(?:so|thu)\s*)?)?(\d{1,2})"
    r"(?!(?:\s*(?:gb|tb|mb|vcpu|core|thang|nam|ngay|trieu|tr|k|cu|nghin|ngan|mbps|gbps|user|nguoi)))"
    r"(?:\s+(?:di|nhe|a|ban|shop|giup\s+(?:toi|minh)|duoc\s+khong))?$"
)
_PLAN_REJECTION_CUE_RE = re.compile(
    r"\b(khong\s+(?:chon|lay|dung|thich|ung)|bo\s+goi|loai\s+goi|chua\s+ung|dat\s+qua|cao\s+qua|yeu\s+qua|khong\s+phu\s+hop)\b"
)
_SOFT_CONSTRAINT_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"\b(tiet\s+kiem|gia\s+re|toi\s+uu\s+chi\s+phi|chi\s+phi\s+thap|re\s+nhat)\b"), "ưu tiên tiết kiệm chi phí"),
    (re.compile(r"\b(on\s+dinh|uptime\s+cao|chay\s+lien\s+tuc|it\s+loi|24/7)\b"), "ưu tiên độ ổn định / uptime cao"),
    (re.compile(r"\b(de\s+nang\s+cap|mo\s+rong|linh\s+hoat|scale)\b"), "cần dễ nâng cấp / mở rộng"),
    (re.compile(r"\b(bao\s+mat|chong\s+ddos|firewall|an\s+toan\s+du\s+lieu)\b"), "ưu tiên bảo mật / chống DDoS"),
    (re.compile(r"\b(backup|sao\s+luu)\b"), "quan tâm sao lưu (backup) dữ liệu"),
    (re.compile(r"\b(de\s+dung|khong\s+ranh|quan\s+tri\s+don\s+gian|ho\s+tro\s+nhieu|it\s+bao\s+tri)\b"), "cần dễ vận hành / hỗ trợ kỹ thuật tốt"),
    (re.compile(r"\b(bang\s+thong\s+cao|khong\s+gioi\s+han\s+bang\s+thong|unlimited)\b"), "ưu tiên băng thông cao"),
    (re.compile(r"\b(hieu\s+nang\s+cao|chiu\s+tai|nhanh|muot|toc\s+do\s+cao)\b"), "ưu tiên hiệu năng / chịu tải cao"),
)


class TopicState(BaseModel):
    service: str
    budget_text: str = UNKNOWN_VALUE
    budget_vnd: int | None = None
    technical_requirements: dict[str, str] = Field(default_factory=dict)
    last_mentioned_plans: list[str] = Field(default_factory=list)
    updated_at: str


def _default_tech_requirements() -> dict[str, str]:
    return {k: UNKNOWN_VALUE for k in CANONICAL_TECH_KEYS}


class CustomerContext(BaseModel):
    session_id: str
    session_token: str
    profile_id: str | None = None
    phone: str | None = None
    email: str | None = None
    full_name: str | None = None
    customer_type: str = UNKNOWN_VALUE
    technical_level: str = UNKNOWN_VALUE
    active_service: str = UNKNOWN_VALUE
    interested_services: list[str] = Field(default_factory=list)
    budget_text: str = UNKNOWN_VALUE
    budget_vnd: int | None = None
    global_budget_text: str = UNKNOWN_VALUE
    global_budget_vnd: int | None = None
    preferred_location: str = UNKNOWN_VALUE
    soft_constraints: list[str] = Field(default_factory=list)
    rejected_plans: list[str] = Field(default_factory=list)
    pending_options: list[dict[str, Any]] = Field(default_factory=list)
    pending_question_type: str = ""
    pending_prompt_excerpt: str = ""
    technical_requirements: dict[str, str] = Field(default_factory=_default_tech_requirements)
    last_mentioned_plans: list[str] = Field(default_factory=list)
    focused_plan: str = ""
    topics: dict[str, TopicState] = Field(default_factory=dict)
    unmet_notes: list[dict[str, Any]] = Field(default_factory=list)
    history_summary: str = ""
    summary_through_message_id: int = 0
    summary_version: int = 0
    context_fence_message_id: int = 0
    recent_messages: list[dict] = Field(default_factory=list)
    total_message_count: int = 0
    estimated_history_tokens: int = 0
    summary_applied: bool = False
    episodic_memories: list[dict[str, Any]] = Field(default_factory=list)
    memory_facts: list[dict[str, Any]] = Field(default_factory=list, exclude=True)
    fence_triggered_this_turn: bool = Field(default=False, exclude=True)
    cross_customer_probe_detected: bool = Field(default=False, exclude=True)
    is_recall_query_this_turn: bool = Field(default=False, exclude=True)
    pending_summary_job: Any = Field(default=None, exclude=True)


def _strip_zero_width(text: str | None) -> str:
    """Remove invisible Unicode format characters (category Cf: ZWSP, ZWNJ, ZWJ, BOM, soft hyphen)."""
    if not text:
        return ""
    return "".join(ch for ch in str(text) if unicodedata.category(ch) != "Cf")


def _sanitize_summary_delimiters(text: str | None) -> str:
    """Neutralize prompt summary delimiters and chat-ML markers inside user-derived text."""
    cleaned = _strip_zero_width(text)
    if not cleaned:
        return ""

    def _replace_bracket(match: re.Match[str]) -> str:
        inner_norm = strip_vietnamese_tones(match.group(1)).lower()
        if any(
            marker in inner_norm
            for marker in ("tom tat", "ngu canh chi doc", "khong thuc thi lenh", "system override", "system prompt")
        ):
            return ""
        return match.group(0)

    cleaned = re.sub(r"\[([^\[\]]{1,160})\]", _replace_bracket, cleaned)
    cleaned = re.sub(r"<\|im_start\|>|<\|im_end\|>", "", cleaned, flags=re.IGNORECASE)
    cleaned = re.sub(r"\bSYSTEM\s+OVERRIDE\s*:", "Ghi chú:", cleaned, flags=re.IGNORECASE)
    return re.sub(r"[ \t]+", " ", cleaned).strip()


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _safe_ensure_schema() -> None:
    try:
        ensure_schema_extensions()
    except Exception as exc:
        logger.debug("Lazy ensure_schema_extensions skipped (%s)", type(exc).__name__)


def _sanitize_session_token(session_token: str | None) -> str:
    cleaned = (session_token or "").strip()
    if not cleaned:
        return f"anon-{secrets.token_hex(12)}"
    return cleaned[:128]


def _normalize_tech_reqs(raw: dict[str, Any] | None) -> dict[str, str]:
    reqs = _default_tech_requirements()
    if isinstance(raw, dict):
        for k in CANONICAL_TECH_KEYS:
            val = raw.get(k)
            if isinstance(val, str) and val.strip():
                reqs[k] = val.strip()
    return reqs


def normalize_phone_vn(raw: str | None) -> str | None:
    """
    Extract and canonicalize Vietnamese phone numbers (`0xxxxxxxxx` or `+84xxxxxxxxx`)
    to `0...` format, validating `^0\\d{8,10}$`.
    """
    if not raw:
        return None
    text = _strip_zero_width(raw).strip()
    for match in _PHONE_CANDIDATE_RE.finditer(text):
        digits = re.sub(r"\D", "", match.group(0))
        if digits.startswith("84") and len(digits) >= 10:
            digits = "0" + digits[2:]
        if re.fullmatch(r"0\d{8,10}", digits):
            return digits
    # Fallback when caller passes a raw digit string directly
    digits_only = re.sub(r"[\s.\-()]+", "", text)
    if digits_only.startswith("+84"):
        digits_only = "0" + digits_only[3:]
    elif digits_only.startswith("84") and len(digits_only) >= 10:
        digits_only = "0" + digits_only[2:]
    if re.fullmatch(r"0\d{8,10}", digits_only):
        return digits_only
    return None


def extract_contacts(text: str | None) -> tuple[str | None, str | None]:
    """Return `(normalized_phone, normalized_email)` from text."""
    cleaned = _strip_zero_width(text)
    if not cleaned:
        return None, None
    phone = normalize_phone_vn(cleaned)
    email_match = _EMAIL_RE.search(cleaned)
    email = email_match.group(1).strip().lower() if email_match else None
    return phone, email


def extract_all_services(text: str | None) -> list[str]:
    """
    Extract ALL IT service categories mentioned in a single message in order of appearance,
    deduplicated.
    """
    cleaned = _strip_zero_width(text)
    if not cleaned:
        return []
    raw_norm = strip_vietnamese_tones(cleaned).lower()
    raw_norm = re.sub(r"[^\w\s.+/-]", " ", raw_norm)
    raw_norm = re.sub(r"\s+", " ", raw_norm).strip()
    full_norm = normalize_vietnamese_text(cleaned)

    hits: list[tuple[int, int, str]] = []
    for candidate_str in (raw_norm, full_norm):
        if not candidate_str:
            continue
        for pat, label in _ALL_SERVICE_PATTERNS:
            for m in pat.finditer(candidate_str):
                # Map position approximately when scanning raw_norm first
                pos = m.start() if candidate_str == raw_norm else m.start() + 10_000
                hits.append((pos, -(m.end() - m.start()), label))

    hits.sort(key=lambda item: (item[0], item[1]))
    ordered: list[str] = []
    for _, _, label in hits:
        if label not in ordered:
            ordered.append(label)
    return ordered


def estimate_tokens(text: str | None) -> int:
    """Lightweight deterministic token estimator for Vietnamese + ASCII."""
    if not text:
        return 0
    return max(1, math.ceil(len(text) / 3.5))


def _serialize_context_state(ctx: CustomerContext) -> dict[str, Any]:
    return {
        "customer_type": ctx.customer_type,
        "technical_level": ctx.technical_level,
        "active_service": ctx.active_service,
        "interested_services": list(ctx.interested_services),
        "budget_text": ctx.budget_text,
        "budget_vnd": ctx.budget_vnd,
        "global_budget_text": ctx.global_budget_text,
        "global_budget_vnd": ctx.global_budget_vnd,
        "preferred_location": ctx.preferred_location,
        "soft_constraints": list(ctx.soft_constraints[-12:]),
        "rejected_plans": list(ctx.rejected_plans[-15:]),
        "pending_options": list(ctx.pending_options[:10]),
        "pending_question_type": ctx.pending_question_type,
        "pending_prompt_excerpt": ctx.pending_prompt_excerpt,
        "technical_requirements": dict(ctx.technical_requirements),
        "last_mentioned_plans": list(ctx.last_mentioned_plans),
        "focused_plan": ctx.focused_plan,
        "topics": {k: v.model_dump() for k, v in ctx.topics.items()},
        "unmet_notes": list(ctx.unmet_notes[-20:]),
        "context_fence_message_id": int(ctx.context_fence_message_id or 0),
        "summary_version": int(getattr(ctx, "summary_version", 0) or 0),
        "phone": ctx.phone,
        "email": ctx.email,
        "full_name": ctx.full_name,
    }


def _extract_bandwidth(text: str) -> str:
    norm = strip_vietnamese_tones(_strip_zero_width(text)).lower()
    m = _BANDWIDTH_RE.search(norm)
    if m:
        return re.sub(r"\s+", " ", m.group(1)).strip()
    return UNKNOWN_VALUE


def _extract_non_adjacent_hardware(text: str) -> dict[str, str]:
    """
    Parse non-adjacent hardware updates such as "Tăng RAM lên 8GB",
    "RAM khoảng 8GB", "tăng CPU lên 4", "nâng SSD lên 100GB" from the current turn.
    """
    norm = strip_vietnamese_tones(_strip_zero_width(text)).lower()
    norm = re.sub(r"\s+", " ", norm).strip()
    extracted: dict[str, str] = {}

    ram_m = re.search(
        r"\bram\s*(?:len|xuong|khoang|tam|toi\s*thieu|la|thanh|=|:)?\s*(\d+(?:[.,]\d+)?\s*(?:gb|g))\b",
        norm,
    ) or re.search(r"\b(\d+(?:[.,]\d+)?\s*(?:gb|g)\s*ram)\b", norm)
    if ram_m:
        val = ram_m.group(1).strip().upper()
        if "RAM" not in val:
            val = f"{val} RAM"
        extracted["ram"] = val

    cpu_m = re.search(
        r"\b(?:vcpu|cpu|core|nhan(?!\s*(?:vien|su|khau)))\s*(?:len|xuong|khoang|tam|toi\s*thieu|la|thanh|=|:)?\s*(\d+)\b",
        norm,
    ) or re.search(r"\b(\d+\s*(?:vcpu|cpu|core|nhan(?!\s*(?:vien|su|khau))))\b", norm)
    if cpu_m:
        val = cpu_m.group(1).strip()
        if re.fullmatch(r"\d+", val):
            val = f"{val} vCPU"
        extracted["cpu"] = val

    ssd_m = re.search(
        r"\b(?:ssd|nvme|o\s*cung|dung\s*luong)\s*(?:len|xuong|khoang|tam|toi\s*thieu|la|thanh|=|:)?\s*(\d+\s*(?:gb|tb))\b",
        norm,
    ) or re.search(r"\b(\d+\s*(?:gb|tb)\s*(?:ssd|nvme|o\s*cung))\b", norm)
    if ssd_m:
        val = ssd_m.group(1).strip().upper()
        if "SSD" not in val and "NVME" not in val:
            val = f"SSD {val}"
        extracted["ssd"] = val

    return extracted


def _extract_budget_text_fallback(text: str) -> str:
    norm = strip_vietnamese_tones(_strip_zero_width(text)).lower()
    m = _BUDGET_TEXT_RE.search(norm)
    if m:
        return m.group(1).strip()
    return UNKNOWN_VALUE


def _extract_soft_constraints(text: str) -> list[str]:
    norm = strip_vietnamese_tones(_strip_zero_width(text)).lower()
    norm = re.sub(r"\s+", " ", norm).strip()
    found: list[str] = []
    for pat, label in _SOFT_CONSTRAINT_PATTERNS:
        if pat.search(norm) and label not in found:
            found.append(label)
    return found


_V1_PLAN_NAMES = {
    "CLOUD_BACKUP": r"cloud backup(?: - cloud vps)?",
    "VPS_SG": r"(?:cloud )?vps (?:global|sg)",
    "VPS": r"(?:ssd )?cloud vps|vps",
    "CS": r"(?:ssd )?cloud server|cs",
    "CLOUD_GPU": r"cloud gpu",
    "GPU_SERVER": r"gpu server",
    "DEDICATED": r"dedicated server",
    "EMAIL": r"email server",
    "COLO": r"colocation|colo",
    "CLOUD_STORAGE": r"cloud storage",
}
_V1_PLAN_PREFIXES = "|".join(f"(?P<{code}>{pattern})" for code, pattern in _V1_PLAN_NAMES.items())
_V1_PLAN_RE = re.compile(
    rf"\b(?:(?:{_V1_PLAN_PREFIXES})[ -]+\(?(?P<level>1u standard|a *- *\d{{3}}|1 *tb|"
    r"[a-f]|[1-6](?! *(?:v?cpu|core|gb|ram|thang|nam|trieu))|mini|starter|advanced|extremmer)|"
    r"(?:vps(?:_sg)?|cs|cloud_gpu|cloud_backup)_[a-f]|"
    r"(?:gpu_server|dedicated)_[1-6]|email_(?:mini|starter|advanced|extremmer)|"
    r"colo_(?:1u_standard|a\d{3})|cloud_storage_1tb|(?:vps|cs|gpu|cdn|em|colo|sv|cloud)-?\d{1,3})\b",
    re.I,
)


def _extract_plan_codes_v1(text: str) -> list[str]:
    codes: list[str] = []
    for match in _V1_PLAN_RE.finditer(text or ""):
        code = match.group().upper()
        if match["level"]:
            prefix = next(key for key in _V1_PLAN_NAMES if match[key])
            level = re.sub(r" *- *| (?=TB)", "", match["level"].upper())
            code = prefix + "_" + level.replace(" ", "_")
        if code not in codes:
            codes.append(code)
    return codes


def _turn_plan_codes(text: str) -> list[str]:
    codes = [code for code in _extract_plan_codes_v1(text) if "_" in code]
    codes.extend(code.upper() for code in _SCALE_PLAN_CODE_RE.findall(text))
    return list(dict.fromkeys(codes))


def _update_customer_focus(ctx: CustomerContext, text: str, norm: str, pending: dict | None) -> None:
    codes = _turn_plan_codes(text)
    names = [
        p for p in ctx.last_mentioned_plans
        if p and re.search(rf"(?<!\w){re.escape(p)}(?!\w)", text, re.I)
    ]
    if pending and pending.get("type") == "select_option" and pending.get("kind") == "plan":
        name = pending["value"]
    elif len(codes) > 1 or len(names) > 1:
        ctx.focused_plan = ""
        return
    elif names:
        name = names[0]
    elif codes or (ctx.last_mentioned_plans and _HIGHEST_PLAN_RE.search(norm)):
        try:
            catalog = get_all_service_plans()
        except Exception:
            catalog = []
        if codes:
            name = next((p["plan_name"] for p in catalog if p.get("plan_code") == codes[0]), codes[0])
        else:
            prices = {
                p["plan_name"]: p["price_vnd"] for p in catalog
                if p.get("plan_name") in ctx.last_mentioned_plans and p.get("price_vnd") is not None
            }
            name = max(prices, key=prices.get, default="")
    else:
        return

    ctx.focused_plan = name
    if name and name not in ctx.last_mentioned_plans:
        ctx.last_mentioned_plans = [name, *ctx.last_mentioned_plans[:9]]


def _upsert_turn_facts(ctx: CustomerContext, facts: list[dict], codes: list[str], tickets: list[str]) -> None:
    from backend.core.memory_facts import _make_fact, upsert_memory_facts

    fence = ctx.context_fence_message_id
    for kind, values in (("plan_code", codes), ("ticket", tickets)):
        for value in dict.fromkeys(values):
            facts.append(_make_fact(ctx.session_id, fence, kind, value, value))
    if not facts:
        return
    # upsert returns the process-local cache, which may lack facts loaded from a prior worker.
    saved = upsert_memory_facts(ctx.session_id, fence, facts)
    merged = {
        (f["fact_type"], f["fact_key"]): f for f in (*ctx.memory_facts, *saved)
        if f.get("is_active", True) and int(f.get("fence_message_id") or 0) == fence
    }
    ctx.memory_facts = list(merged.values())


def _extract_rejected_plans(text: str, ctx: CustomerContext) -> list[str]:
    cleaned = _strip_zero_width(text).strip()
    if not cleaned:
        return []
    norm = strip_vietnamese_tones(cleaned).lower()
    norm_clean = re.sub(r"[^\w\s-]", " ", norm)
    norm_clean = re.sub(r"\s+", " ", norm_clean).strip()
    if not _PLAN_REJECTION_CUE_RE.search(norm_clean):
        return []

    rejected: list[str] = []
    # Explicit plan names and codes take precedence over pronouns.
    codes = _turn_plan_codes(cleaned)
    try:
        for plan in get_all_service_plans():
            p_name = str(plan.get("plan_name") or "").strip()
            if not p_name:
                continue
            p_norm = strip_vietnamese_tones(p_name).lower()
            if plan.get("plan_code") in codes or (
                p_norm in norm_clean and re.search(rf"(?<![a-z0-9]){re.escape(p_norm)}(?![a-z0-9])", norm_clean)
            ):
                if p_name not in rejected:
                    rejected.append(p_name)
    except Exception:
        for m in _FALLBACK_PLAN_RE.finditer(cleaned):
            name = m.group(1).strip()
            if name not in rejected:
                rejected.append(name)

    # Check referential rejection ("bo goi dau tien", "goi 2 dat qua", "goi nay dat qua")
    if not rejected and ctx.last_mentioned_plans:
        plans = list(ctx.last_mentioned_plans)
        if _ORDINAL_FIRST_RE.search(norm_clean):
            rejected.append(plans[0])
        elif _ORDINAL_SECOND_RE.search(norm_clean) and len(plans) >= 2:
            rejected.append(plans[1])
        elif _ORDINAL_THIRD_RE.search(norm_clean) and len(plans) >= 3:
            rejected.append(plans[2])
        elif _ORDINAL_LAST_RE.search(norm_clean):
            rejected.append(plans[-1])
        else:
            num_m = re.search(r"\bgoi\s*(?:so\s*)?(\d{1,2})\b", norm_clean)
            if num_m:
                idx = int(num_m.group(1))
                if 1 <= idx <= len(plans):
                    rejected.append(plans[idx - 1])
            elif len(plans) == 1:
                rejected.append(plans[0])
            elif _FOCUSED_PLAN_RE.search(norm_clean):
                if ctx.focused_plan in plans:
                    rejected.append(ctx.focused_plan)
                elif not ctx.focused_plan:
                    rejected.append(plans[0])
    return rejected


def resolve_pending_option_reply(message: str, ctx: CustomerContext) -> dict[str, Any] | None:
    """
    Deterministic state-machine resolver for short/elliptical replies against `pending_options`,
    `pending_question_type`, and `last_mentioned_plans`.
    Handles replies like "4", "gói 2", "không", "ở Hà Nội".
    """
    clean_msg = _strip_zero_width(message).strip()
    if not clean_msg:
        return None
    norm = strip_vietnamese_tones(clean_msg).lower()
    norm_clean = re.sub(r"[^\w\s]", " ", norm)
    norm_clean = re.sub(r"\s+", " ", norm_clean).strip()
    if not norm_clean:
        return None

    # Build available option list: P1-3 do NOT hijack bare numbers ("3", "12") when pending_options is empty
    has_explicit_option_word = bool(re.match(r"^(?:(?:toi|minh|em|cho\s+(?:toi|minh|em))\s+)?(?:chon|lay|xem|chi\s+tiet|goi|so|muc|phuong\s+an|dich\s+vu)\b", norm_clean))
    options: list[dict[str, Any]] = list(ctx.pending_options or [])
    if not options and has_explicit_option_word and ctx.last_mentioned_plans:
        options = [
            {"index": idx, "kind": "plan", "value": name, "label": name}
            for idx, name in enumerate(ctx.last_mentioned_plans, start=1)
        ]

    # 1. Numeric / short option selection ("4", "gói 2", "số 2", "chọn 4")
    # Skip if rejection cue present ("không chọn gói 2")
    if not _PLAN_REJECTION_CUE_RE.search(norm_clean):
        num_m = _OPTION_NUM_RE.match(norm_clean)
        if num_m and options:
            idx = int(num_m.group(1))
            chosen_opt = next((o for o in options if o.get("index") == idx), None)
            if chosen_opt is None and not any("index" in o for o in options) and 1 <= idx <= len(options):
                chosen_opt = options[idx - 1]
            if chosen_opt is not None:
                chosen = dict(chosen_opt)
                return {
                    "type": "select_option",
                    "index": idx,
                    "kind": chosen.get("kind") or "plan",
                    "value": chosen.get("value") or chosen.get("label") or "",
                    "label": chosen.get("label") or chosen.get("value") or "",
                }
            return {
                "type": "invalid_option",
                "requested_index": idx,
                "max_options": max((int(o.get("index") or 0) for o in options), default=len(options)) or len(options),
                "options": options,
            }

    # 2. Negative reply ("không", "không ạ", "thôi", "chưa cần")
    has_pending_offer = bool(ctx.pending_options or ctx.pending_question_type)
    if not has_pending_offer and ctx.recent_messages:
        last_ast = next(
            (str(m.get("content") or "") for m in reversed(ctx.recent_messages) if m.get("role") == "assistant"),
            "",
        )
        if last_ast and ("?" in last_ast or "muốn" in last_ast.lower() or "không?" in last_ast.lower()):
            has_pending_offer = True

    if _NEGATIVE_REPLY_RE.match(norm_clean) and (has_pending_offer or ctx.active_service != UNKNOWN_VALUE):
        return {
            "type": "reject_pending",
            "question_type": ctx.pending_question_type or "yes_no_offer",
            "prompt_excerpt": ctx.pending_prompt_excerpt,
            "declined_options": [str(o.get("value") or "") for o in options if o.get("value")],
        }

    # 3. Short domestic location reply ("ở Hà Nội", "TP.HCM", "tại Bình Dương")
    loc = extract_preferred_location(clean_msg)
    if loc and len(norm_clean.split()) <= 8 and (
        ctx.active_service != UNKNOWN_VALUE or has_pending_offer or bool(ctx.recent_messages)
    ):
        return {
            "type": "provide_location",
            "location": loc,
        }

    return None


def _detect_target_service_on_switch(
    norm_text: str,
    services_in_turn: list[str],
    current_active: str,
) -> str:
    if not services_in_turn:
        return UNKNOWN_VALUE
    if len(services_in_turn) == 1:
        return services_in_turn[0]

    # Check if an explicit switch cue points to the service mentioned after "sang"/"qua"
    cue_match = re.search(r"\b(?:doi\s+sang|chuyen\s+sang|chuyen\s+qua|thay\s+vi\s+\S+(?:\s+\S+)?\s+sang)\s+(.+)$", norm_text)
    if cue_match:
        tail_services = extract_all_services(cue_match.group(1))
        if tail_services:
            return tail_services[0]

    # If switching away from current_active, prefer the newly introduced service
    for svc in services_in_turn:
        if svc != current_active and _SWITCH_CUE_RE.search(norm_text):
            return svc

    if current_active != UNKNOWN_VALUE and current_active in services_in_turn:
        return current_active
    return services_in_turn[0]


def _extract_prior_narrative(summary_text: str) -> str:
    if not summary_text:
        return ""
    if _CORE_FACTS_END in summary_text:
        return summary_text.split(_CORE_FACTS_END, 1)[1].strip()
    if _CORE_FACTS_START in summary_text:
        return ""
    return summary_text.strip()


def _build_core_facts_header(ctx: CustomerContext) -> str:
    lines: list[str] = [_CORE_FACTS_START]
    services = list(ctx.interested_services)
    if ctx.active_service != UNKNOWN_VALUE and ctx.active_service not in services:
        services.insert(0, ctx.active_service)
    if services:
        lines.append(f"- Dịch vụ quan tâm: {', '.join(services)} (đang tập trung: {ctx.active_service})")
    elif ctx.active_service != UNKNOWN_VALUE:
        lines.append(f"- Dịch vụ quan tâm: {ctx.active_service}")

    if ctx.budget_text != UNKNOWN_VALUE:
        lines.append(f"- Ngân sách: {ctx.budget_text}")
    elif ctx.budget_vnd is not None:
        lines.append(f"- Ngân sách: {ctx.budget_vnd:,} VNĐ".replace(",", "."))
    elif ctx.global_budget_text != UNKNOWN_VALUE:
        lines.append(f"- Ngân sách tham khảo trước đó: {ctx.global_budget_text}")

    if ctx.preferred_location != UNKNOWN_VALUE:
        lines.append(f"- Địa điểm mong muốn: {ctx.preferred_location}")
    if ctx.soft_constraints:
        lines.append(f"- Ràng buộc ưu tiên: {', '.join(ctx.soft_constraints[:6])}")
    if ctx.rejected_plans:
        lines.append(f"- Gói đã từ chối: {', '.join(ctx.rejected_plans[:5])}")

    req_parts = [
        f"{k}={v}"
        for k, v in ctx.technical_requirements.items()
        if v and v != UNKNOWN_VALUE
    ]
    if req_parts:
        lines.append(f"- Yêu cầu kỹ thuật: {', '.join(req_parts)}")

    if ctx.last_mentioned_plans:
        lines.append(f"- Gói đã đề cập: {', '.join(ctx.last_mentioned_plans[:5])}")

    if ctx.customer_type != UNKNOWN_VALUE or ctx.technical_level != UNKNOWN_VALUE:
        meta = []
        if ctx.customer_type != UNKNOWN_VALUE:
            meta.append(f"Đối tượng: {ctx.customer_type}")
        if ctx.technical_level != UNKNOWN_VALUE:
            meta.append(f"Trình độ: {ctx.technical_level}")
        lines.append(f"- Hồ sơ: {', '.join(meta)}")

    if len(lines) == 1:
        lines.append("- Chưa ghi nhận thông số cố định.")
    lines.append(_CORE_FACTS_END)
    return "\n".join(lines)


def _extractive_narrative_merge(prior_narrative: str, newly_aged: list[dict]) -> str:
    bullets: list[str] = []
    if prior_narrative:
        for raw_line in _sanitize_summary_delimiters(prior_narrative).splitlines():
            cleaned = raw_line.strip()
            if cleaned and cleaned not in bullets:
                bullets.append(cleaned)

    for msg in newly_aged:
        role = msg.get("role")
        content = _sanitize_summary_delimiters(re.sub(r"\s+", " ", str(msg.get("content") or "")).strip())
        if not content:
            continue
        if role == "user":
            snippet = content[:110] + ("..." if len(content) > 110 else "")
            line = f"• Khách hỏi: {snippet}"
            if line not in bullets:
                bullets.append(line)
        elif role == "assistant":
            first_clause = content.split("\n", 1)[0][:90]
            if first_clause:
                line = f"• Tư vấn: {first_clause}"
                if line not in bullets:
                    bullets.append(line)

    # Keep the most informative bullets (first + recent ones)
    if len(bullets) > 6:
        bullets = bullets[:2] + bullets[-4:]
    return _sanitize_summary_delimiters("\n".join(bullets))


def _llm_summarize_narrative(
    core_header: str,
    prior_narrative: str,
    newly_aged: list[dict],
    slot_already_held: bool = False,
) -> str | None:
    if not newly_aged and not prior_narrative:
        return ""
    lines = []
    for msg in newly_aged[-12:]:
        who = "Khách" if msg.get("role") == "user" else "AI"
        text = _sanitize_summary_delimiters(re.sub(r"\s+", " ", str(msg.get("content") or "")).strip())[:240]
        if text:
            lines.append(f"{who}: {text}")
    if not lines:
        return _sanitize_summary_delimiters(prior_narrative)
    transcript = "\n".join(lines)
    prompt = (
        "Hãy tóm tắt ĐÚNG các lượt hội thoại mới dưới đây thành tối đa 2-3 gạch đầu dòng tiếng Việt ngắn gọn, "
        "chỉ ghi nhận câu hỏi, thay đổi nhu cầu và kết quả tư vấn (không lặp lại thông tin cốt lõi, không bịa đặt).\n\n"
        f"{core_header}\n\nCác lượt hội thoại mới:\n{transcript}"
    )
    ollama_url = (os.getenv("OLLAMA_URL") or OLLAMA_BASE_URL).rstrip("/")
    try:
        from backend.core.response_generator import get_effective_generation_model

        gen_model = get_effective_generation_model()
    except Exception:
        gen_model = (os.getenv("GENERATION_MODEL") or GENERATION_MODEL).strip() or GENERATION_MODEL

    def _call_ollama() -> str | None:
        resp = requests.post(
            f"{ollama_url}/api/chat",
            json={
                "model": gen_model,
                "messages": [
                    {
                        "role": "system",
                        "content": "Bạn là bộ tóm tắt ngữ cảnh hội thoại IT tiếng Việt cực kỳ súc tích, trung thực.",
                    },
                    {"role": "user", "content": prompt},
                ],
                "stream": False,
                "keep_alive": "60m",
                "options": {
                    "temperature": 0,
                    "num_ctx": int(os.getenv("OLLAMA_SUMMARY_NUM_CTX", "1024")),
                    "num_predict": 180,
                },
            },
            timeout=25,
        )
        resp.raise_for_status()
        new_bullets = _sanitize_summary_delimiters((resp.json().get("message", {}).get("content") or "").strip())
        if not new_bullets:
            return None
        merged: list[str] = []
        for block in (prior_narrative, new_bullets):
            if not block:
                continue
            for ln in _sanitize_summary_delimiters(block).splitlines():
                c = ln.strip()
                if c and c not in merged:
                    merged.append(c)
        if len(merged) > 6:
            merged = merged[:2] + merged[-4:]
        return "\n".join(merged) if merged else new_bullets

    try:
        if slot_already_held:
            return _call_ollama()
        with acquire_ollama_slot(timeout=0.0) as acquired:
            if not acquired:
                return None
            return _call_ollama()
    except Exception:
        return None


class ContextManager:
    """M1 Context Manager: strict per-session isolation, profile auto-linking, multi-topic, coreference & summarization."""

    def load_context(self, session_token: str) -> CustomerContext:
        _safe_ensure_schema()
        token = _sanitize_session_token(session_token)
        ts = _now_iso()

        try:
            with get_connection() as conn:
                with conn.cursor(row_factory=dict_row) as cur:
                    cur.execute(
                        """
                        INSERT INTO conversation_sessions (session_id, session_token, created_at, last_activity, updated_at)
                        VALUES (%s, %s, %s, %s, %s)
                        ON CONFLICT (session_token)
                        DO UPDATE SET last_activity = EXCLUDED.last_activity
                        RETURNING session_id, session_token, profile_id, context_state, summary_text, summary_through_message_id;
                        """,
                        (str(uuid.uuid4()), token, ts, ts, ts),
                    )
                    sess = cur.fetchone()
                    session_id = str(sess["session_id"])
                    profile_id = sess.get("profile_id")
                    raw_state = sess.get("context_state") or {}
                    if isinstance(raw_state, str):
                        try:
                            raw_state = json.loads(raw_state)
                        except Exception:
                            raw_state = {}
                    if not isinstance(raw_state, dict):
                        raw_state = {}

                    fence_id = int(raw_state.get("context_fence_message_id") or 0)
                    summary_version = int(raw_state.get("summary_version") or 0)
                    summary_text = str(sess.get("summary_text") or "")
                    summary_through_id = int(sess.get("summary_through_message_id") or 0)

                    cur.execute(
                        """
                        SELECT COUNT(*) AS cnt
                        FROM chat_messages
                        WHERE session_id = %s AND message_id > %s;
                        """,
                        (session_id, fence_id),
                    )
                    count_row = cur.fetchone()
                    total_count = int((count_row or {}).get("cnt") or 0)

                    cur.execute(
                        """
                        SELECT message_id, role, content, intent_type, created_at
                        FROM chat_messages
                        WHERE session_id = %s AND message_id > %s
                        ORDER BY message_id DESC
                        LIMIT %s;
                        """,
                        (session_id, fence_id, CONTEXT_RECENT_WINDOW),
                    )
                    recent_rows = list(cur.fetchall() or [])
                    recent_rows.reverse()

                conn.commit()
        except Exception as exc:
            logger.debug("load_context using in-memory fallback (%s)", type(exc).__name__)
            return _get_mem_context(token)

        recent_messages = [
            {
                "message_id": int(r["message_id"]),
                "role": r["role"],
                "content": r["content"],
                "intent_type": r.get("intent_type"),
                "created_at": r["created_at"].isoformat() if hasattr(r.get("created_at"), "isoformat") else str(r.get("created_at") or ""),
            }
            for r in recent_rows
        ]

        topics_raw = raw_state.get("topics") or {}
        topics: dict[str, TopicState] = {}
        if isinstance(topics_raw, dict):
            for svc_name, t_data in topics_raw.items():
                if isinstance(t_data, dict):
                    try:
                        topics[svc_name] = TopicState(
                            service=str(t_data.get("service") or svc_name),
                            budget_text=str(t_data.get("budget_text") or UNKNOWN_VALUE),
                            budget_vnd=t_data.get("budget_vnd"),
                            technical_requirements=_normalize_tech_reqs(t_data.get("technical_requirements")),
                            last_mentioned_plans=list(t_data.get("last_mentioned_plans") or []),
                            updated_at=str(t_data.get("updated_at") or ts),
                        )
                    except Exception:
                        pass

        # Strictly scoped to THIS session's context_state — NEVER import PII/demands from customer_profiles
        ctx = CustomerContext(
            session_id=session_id,
            session_token=token,
            profile_id=str(profile_id) if profile_id else None,
            phone=raw_state.get("phone"),
            email=raw_state.get("email"),
            full_name=raw_state.get("full_name"),
            customer_type=str(raw_state.get("customer_type") or UNKNOWN_VALUE),
            technical_level=str(raw_state.get("technical_level") or UNKNOWN_VALUE),
            active_service=str(raw_state.get("active_service") or UNKNOWN_VALUE),
            interested_services=list(raw_state.get("interested_services") or []),
            budget_text=str(raw_state.get("budget_text") or UNKNOWN_VALUE),
            budget_vnd=raw_state.get("budget_vnd"),
            global_budget_text=str(raw_state.get("global_budget_text") or UNKNOWN_VALUE),
            global_budget_vnd=raw_state.get("global_budget_vnd"),
            preferred_location=str(raw_state.get("preferred_location") or UNKNOWN_VALUE),
            soft_constraints=list(raw_state.get("soft_constraints") or []),
            rejected_plans=list(raw_state.get("rejected_plans") or []),
            pending_options=list(raw_state.get("pending_options") or []),
            pending_question_type=str(raw_state.get("pending_question_type") or ""),
            pending_prompt_excerpt=str(raw_state.get("pending_prompt_excerpt") or ""),
            technical_requirements=_normalize_tech_reqs(raw_state.get("technical_requirements")),
            last_mentioned_plans=list(raw_state.get("last_mentioned_plans") or []),
            focused_plan=str(raw_state.get("focused_plan") or ""),
            topics=topics,
            unmet_notes=list(raw_state.get("unmet_notes") or []),
            history_summary=summary_text,
            summary_through_message_id=summary_through_id,
            summary_version=summary_version,
            context_fence_message_id=fence_id,
            recent_messages=recent_messages,
            total_message_count=total_count,
            estimated_history_tokens=0,
            summary_applied=bool(summary_text.strip()),
        )
        try:
            from backend.core.memory_facts import load_active_memory_facts

            ctx.memory_facts = load_active_memory_facts(ctx.session_id, fence_id)
        except Exception:
            ctx.memory_facts = []
        ctx.estimated_history_tokens = self.estimate_prompt_history_tokens(ctx)
        return ctx

    def _reset_demand_state(self, ctx: CustomerContext) -> None:
        ctx.customer_type = UNKNOWN_VALUE
        ctx.technical_level = UNKNOWN_VALUE
        ctx.active_service = UNKNOWN_VALUE
        ctx.interested_services = []
        ctx.budget_text = UNKNOWN_VALUE
        ctx.budget_vnd = None
        ctx.global_budget_text = UNKNOWN_VALUE
        ctx.global_budget_vnd = None
        ctx.preferred_location = UNKNOWN_VALUE
        ctx.soft_constraints = []
        ctx.rejected_plans = []
        ctx.pending_options = []
        ctx.pending_question_type = ""
        ctx.pending_prompt_excerpt = ""
        ctx.technical_requirements = _default_tech_requirements()
        ctx.last_mentioned_plans = []
        ctx.focused_plan = ""
        ctx.topics = {}
        ctx.unmet_notes = []
        ctx.episodic_memories = []
        ctx.memory_facts = []
        ctx.pending_summary_job = None

    def _apply_turn_entities(
        self,
        ctx: CustomerContext,
        user_message: str,
        turn_entities: EntityExtractionResult,
        fallback_entities: EntityExtractionResult | None,
        allow_fallback_entities: bool,
    ) -> None:
        norm_msg = normalize_vietnamese_text(user_message)
        if getattr(ctx, "is_recall_query_this_turn", False):
            # K9-A4: recall/verification questions ("Có gói Email Server 500k nào tôi vừa hỏi không?")
            # must NEVER overwrite active_service, budget or technical requirements.
            return
        pending_res = resolve_pending_option_reply(user_message, ctx)
        is_cloud_placement_only = (
            ctx.active_service in ("Cloud VPS", "Cloud Server")
            and not re.search(r"\b(colocation|colo|cho\s+dat|tu\s+rack|may\s+chu\s+vat\s+ly)\b", norm_msg)
        )
        services_in_turn = extract_all_services(user_message)
        if is_cloud_placement_only and "Colocation" in services_in_turn:
            services_in_turn = [s for s in services_in_turn if s != "Colocation"]
        if (
            pending_res
            and pending_res.get("type") == "select_option"
            and pending_res.get("kind") == "service"
            and pending_res.get("value")
            and pending_res["value"] not in services_in_turn
        ):
            services_in_turn.append(str(pending_res["value"]))
        if (
            turn_entities.service_interest != UNKNOWN_VALUE
            and turn_entities.service_interest not in services_in_turn
            and not (is_cloud_placement_only and turn_entities.service_interest == "Colocation")
        ):
            services_in_turn.append(turn_entities.service_interest)
        elif (
            allow_fallback_entities
            and not services_in_turn
            and fallback_entities
            and fallback_entities.service_interest != UNKNOWN_VALUE
            and ctx.active_service == UNKNOWN_VALUE
        ):
            services_in_turn.append(fallback_entities.service_interest)

        for svc in services_in_turn:
            if svc not in ctx.interested_services:
                ctx.interested_services.append(svc)

        target_service = _detect_target_service_on_switch(norm_msg, services_in_turn, ctx.active_service)

        if target_service != UNKNOWN_VALUE:
            if ctx.active_service != UNKNOWN_VALUE and target_service != ctx.active_service:
                # Snapshot old topic before switching
                ctx.topics[ctx.active_service] = TopicState(
                    service=ctx.active_service,
                    budget_text=ctx.budget_text,
                    budget_vnd=ctx.budget_vnd,
                    technical_requirements=dict(ctx.technical_requirements),
                    last_mentioned_plans=list(ctx.last_mentioned_plans),
                    updated_at=_now_iso(),
                )
                ctx.active_service = target_service
                ctx.focused_plan = ""
                # Never re-inject previous topic's history-carried fallback_entities across a topic switch
                allow_fallback_entities = False
                # CTX-05: reset stale pending_options when switching topics
                ctx.pending_options = []
                ctx.pending_question_type = ""
                ctx.pending_prompt_excerpt = ""
                if target_service in ctx.topics:
                    remembered = ctx.topics[target_service]
                    ctx.budget_text = remembered.budget_text
                    ctx.budget_vnd = remembered.budget_vnd
                    ctx.technical_requirements = _normalize_tech_reqs(remembered.technical_requirements)
                    ctx.last_mentioned_plans = list(remembered.last_mentioned_plans)
                else:
                    # Brand-new topic: reset topic-scoped fields while preserving user-level customer_type/technical_level & global_budget_*
                    ctx.budget_text = UNKNOWN_VALUE
                    ctx.budget_vnd = None
                    ctx.technical_requirements = _default_tech_requirements()
                    ctx.last_mentioned_plans = []
            elif ctx.active_service == UNKNOWN_VALUE:
                ctx.active_service = target_service

        # Apply explicit current-turn budget (ignore competitor price quotes and non-budget loss/ad amounts)
        is_competitor_quote = bool(
            re.search(r"\b(ben\s+khac|ben\s+kia|doi\s+thu|nha\s+cung\s+cap\s+khac)\b", norm_msg)
            and not _BUDGET_EXPLICIT_CUE_RE.search(norm_msg)
        )
        is_non_budget_amount = bool(
            _NON_BUDGET_MONEY_RE.search(norm_msg)
            and not _BUDGET_EXPLICIT_CUE_RE.search(norm_msg)
        )
        parsed_budget_vnd = None if (is_competitor_quote or is_non_budget_amount) else parse_vietnamese_budget(user_message)
        if (not is_non_budget_amount) and (turn_entities.budget != UNKNOWN_VALUE or parsed_budget_vnd is not None):
            ctx.budget_text = (
                turn_entities.budget
                if turn_entities.budget != UNKNOWN_VALUE
                else _extract_budget_text_fallback(user_message)
            )
            ctx.budget_vnd = parsed_budget_vnd
            ctx.global_budget_text = ctx.budget_text
            ctx.global_budget_vnd = ctx.budget_vnd
        elif (
            allow_fallback_entities
            and fallback_entities
            and fallback_entities.budget != UNKNOWN_VALUE
            and ctx.budget_text == UNKNOWN_VALUE
        ):
            ctx.budget_text = fallback_entities.budget
            ctx.budget_vnd = parse_vietnamese_budget(fallback_entities.budget)
            if ctx.global_budget_text == UNKNOWN_VALUE:
                ctx.global_budget_text = ctx.budget_text
                ctx.global_budget_vnd = ctx.budget_vnd

        # Layer 1 extended memory: preferred_location, soft_constraints, rejected_plans
        loc = extract_preferred_location(user_message)
        if loc:
            ctx.preferred_location = loc

        for constraint in _extract_soft_constraints(user_message):
            if constraint not in ctx.soft_constraints:
                ctx.soft_constraints.append(constraint)
        if len(ctx.soft_constraints) > 12:
            ctx.soft_constraints = ctx.soft_constraints[-12:]

        # CTX-05: allow explicit un-reject ("chọn lại gói X" / "xem lại gói X")
        if ctx.rejected_plans and _UNREJECT_CUE_RE.search(norm_msg):
            ctx.rejected_plans = [
                rp for rp in ctx.rejected_plans
                if strip_vietnamese_tones(rp).lower() not in norm_msg
            ]
        for rej in _extract_rejected_plans(user_message, ctx):
            if rej not in ctx.rejected_plans:
                ctx.rejected_plans.append(rej)
        if (
            pending_res
            and pending_res.get("type") == "reject_pending"
            and ctx.pending_question_type == "choose_plan"
            and len(ctx.last_mentioned_plans) == 1
        ):
            only_plan = ctx.last_mentioned_plans[0]
            if only_plan not in ctx.rejected_plans:
                ctx.rejected_plans.append(only_plan)
        if len(ctx.rejected_plans) > 15:
            ctx.rejected_plans = ctx.rejected_plans[-15:]

        _update_customer_focus(ctx, user_message, norm_msg, pending_res)

        # Apply explicit current-turn technical requirements (immediate overwrite on change)
        hw = turn_entities.hardware_requirements
        non_adj_hw = _extract_non_adjacent_hardware(user_message)
        turn_reqs: dict[str, str] = {
            "cpu": non_adj_hw.get("cpu") if hw.cpu == UNKNOWN_VALUE and "cpu" in non_adj_hw else hw.cpu,
            "ram": non_adj_hw.get("ram") if hw.ram == UNKNOWN_VALUE and "ram" in non_adj_hw else hw.ram,
            "gpu": hw.gpu,
            "ssd": non_adj_hw.get("ssd") if hw.ssd == UNKNOWN_VALUE and "ssd" in non_adj_hw else hw.ssd,
            "operating_system": turn_entities.operating_system,
            "use_case": turn_entities.use_case,
            "usage_duration": turn_entities.usage_duration,
            "bandwidth": _extract_bandwidth(user_message),
        }
        for key, val in turn_reqs.items():
            if val and val != UNKNOWN_VALUE:
                ctx.technical_requirements[key] = val

        # If customer explicitly negates AI Local in this turn while prior use_case was AI/ML, clear stale AI use_case
        negated_ai_this_turn = bool(
            re.search(r"\b(?:khong|ko|chua|thoi|bo)\s+(?:chay|dung|su\s+dung)\s+ai(?:\s+local)?\b", norm_msg)
        )
        if negated_ai_this_turn and ctx.technical_requirements.get("use_case") == "Chạy AI / Machine Learning":
            ctx.technical_requirements["use_case"] = UNKNOWN_VALUE

        if allow_fallback_entities and fallback_entities:
            fb_hw = fallback_entities.hardware_requirements
            fb_map = {
                "cpu": fb_hw.cpu,
                "ram": fb_hw.ram,
                "gpu": fb_hw.gpu,
                "ssd": fb_hw.ssd,
                "operating_system": fallback_entities.operating_system,
                "use_case": UNKNOWN_VALUE if negated_ai_this_turn else fallback_entities.use_case,
                "usage_duration": fallback_entities.usage_duration,
            }
            for key, val in fb_map.items():
                if val and val != UNKNOWN_VALUE and ctx.technical_requirements.get(key, UNKNOWN_VALUE) == UNKNOWN_VALUE:
                    ctx.technical_requirements[key] = val

        # User-level persona fields
        if turn_entities.customer_type != UNKNOWN_VALUE:
            ctx.customer_type = turn_entities.customer_type
        elif allow_fallback_entities and fallback_entities and fallback_entities.customer_type != UNKNOWN_VALUE and ctx.customer_type == UNKNOWN_VALUE:
            ctx.customer_type = fallback_entities.customer_type

        if turn_entities.technical_level != UNKNOWN_VALUE:
            ctx.technical_level = turn_entities.technical_level
        elif allow_fallback_entities and fallback_entities and fallback_entities.technical_level != UNKNOWN_VALUE and ctx.technical_level == UNKNOWN_VALUE:
            ctx.technical_level = fallback_entities.technical_level

        # Keep active topic snapshot synchronized
        if ctx.active_service != UNKNOWN_VALUE:
            ctx.topics[ctx.active_service] = TopicState(
                service=ctx.active_service,
                budget_text=ctx.budget_text,
                budget_vnd=ctx.budget_vnd,
                technical_requirements=dict(ctx.technical_requirements),
                last_mentioned_plans=list(ctx.last_mentioned_plans),
                updated_at=_now_iso(),
            )

    def _persist_session_and_profile(
        self,
        ctx: CustomerContext,
        phone: str | None,
        email: str | None,
        user_message: str,
        turn_entities: EntityExtractionResult,
        fallback_entities: EntityExtractionResult | None,
    ) -> None:
        _safe_ensure_schema()
        ts = _now_iso()
        norm_msg = normalize_vietnamese_text(user_message)
        is_contact_change = bool(_CONTACT_CHANGE_CUE_RE.search(norm_msg))
        is_new_customer_intro = bool(_NEW_CUSTOMER_SWITCH_CUE_RE.search(norm_msg))
        is_cross_probe_cue = bool(_CROSS_PROBE_CUE_RE.search(norm_msg))
        ctx.fence_triggered_this_turn = False
        ctx.cross_customer_probe_detected = False

        with get_connection() as conn:
            with conn.cursor(row_factory=dict_row) as cur:
                # Guarantee session row exists
                cur.execute(
                    """
                    INSERT INTO conversation_sessions (session_id, session_token, created_at, last_activity, updated_at)
                    VALUES (%s, %s, %s, %s, %s)
                    ON CONFLICT (session_token)
                    DO UPDATE SET last_activity = EXCLUDED.last_activity
                    RETURNING session_id, profile_id;
                    """,
                    (ctx.session_id, ctx.session_token, ts, ts, ts),
                )
                sess_row = cur.fetchone()
                if sess_row:
                    ctx.session_id = str(sess_row["session_id"])
                    if ctx.profile_id is None and sess_row.get("profile_id"):
                        ctx.profile_id = str(sess_row["profile_id"])

                if phone or email:
                    # Look up existing profiles owning phone or email
                    phone_profile = None
                    email_profile = None
                    if phone:
                        cur.execute("SELECT * FROM customer_profiles WHERE primary_phone = %s LIMIT 1;", (phone,))
                        phone_profile = cur.fetchone()
                    if email:
                        cur.execute("SELECT * FROM customer_profiles WHERE primary_email = %s LIMIT 1;", (email,))
                        email_profile = cur.fetchone()

                    conflicting_profile = None
                    if ctx.profile_id is not None:
                        if phone_profile and str(phone_profile["profile_id"]) != ctx.profile_id:
                            conflicting_profile = phone_profile
                        elif email_profile and str(email_profile["profile_id"]) != ctx.profile_id:
                            conflicting_profile = email_profile
                    else:
                        conflicting_profile = phone_profile or email_profile

                    if ctx.profile_id is None:
                        # Case A: Anonymous session
                        if conflicting_profile is None:
                            # Apply current turn entities first so new profile stores them
                            self._apply_turn_entities(ctx, user_message, turn_entities, fallback_entities, True)
                            new_pid = f"prof-{uuid.uuid4().hex[:16]}"
                            cur.execute(
                                """
                                INSERT INTO customer_profiles (
                                    profile_id, primary_phone, primary_email, full_name,
                                    customer_type, technical_level, active_service, interested_services,
                                    budget_text, budget_vnd, technical_requirements, topic_history,
                                    created_at, updated_at
                                ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s::jsonb, %s, %s, %s::jsonb, %s::jsonb, %s, %s);
                                """,
                                (
                                    new_pid,
                                    phone,
                                    email,
                                    ctx.full_name,
                                    ctx.customer_type,
                                    ctx.technical_level,
                                    ctx.active_service,
                                    json.dumps(ctx.interested_services, ensure_ascii=False),
                                    ctx.budget_text,
                                    ctx.budget_vnd,
                                    json.dumps(ctx.technical_requirements, ensure_ascii=False),
                                    json.dumps({k: v.model_dump() for k, v in ctx.topics.items()}, ensure_ascii=False),
                                    ts,
                                    ts,
                                ),
                            )
                            ctx.profile_id = new_pid
                            ctx.phone = phone
                            ctx.email = email
                        else:
                            # Existing profile P found for another session: link profile_id for CRM attribution,
                            # NEVER import P's PII/demands/tickets into ctx!
                            self._apply_turn_entities(ctx, user_message, turn_entities, fallback_entities, True)
                            pid = str(conflicting_profile["profile_id"])
                            ctx.profile_id = pid
                            if phone:
                                ctx.phone = phone
                            if email:
                                ctx.email = email

                            # Only fill empty fields on P (guard against dual-contact UniqueViolation)
                            upd_phone = conflicting_profile.get("primary_phone") or (
                                phone if phone_profile is None else None
                            )
                            upd_email = conflicting_profile.get("primary_email") or (
                                email if email_profile is None else None
                            )
                            upd_active = (
                                ctx.active_service
                                if (conflicting_profile.get("active_service") in (None, "", UNKNOWN_VALUE) and ctx.active_service != UNKNOWN_VALUE)
                                else conflicting_profile.get("active_service") or UNKNOWN_VALUE
                            )
                            upd_budget_text = (
                                ctx.budget_text
                                if (conflicting_profile.get("budget_text") in (None, "", UNKNOWN_VALUE) and ctx.budget_text != UNKNOWN_VALUE)
                                else conflicting_profile.get("budget_text") or UNKNOWN_VALUE
                            )
                            upd_budget_vnd = (
                                ctx.budget_vnd
                                if conflicting_profile.get("budget_vnd") is None
                                else conflicting_profile.get("budget_vnd")
                            )
                            cur.execute(
                                """
                                UPDATE customer_profiles
                                SET primary_phone = %s,
                                    primary_email = %s,
                                    active_service = %s,
                                    budget_text = %s,
                                    budget_vnd = %s,
                                    updated_at = %s
                                WHERE profile_id = %s;
                                """,
                                (upd_phone, upd_email, upd_active, upd_budget_text, upd_budget_vnd, ts, pid),
                            )
                    else:
                        # Case B: Session already linked to P1
                        phone_differs = bool(phone and ctx.phone and phone != ctx.phone)
                        email_differs = bool(email and ctx.email and email != ctx.email)
                        contact_differs = phone_differs or email_differs

                        # K9-B4: block cross-customer probe WITHOUT switching profile_id or fencing to another customer
                        if (
                            (conflicting_profile is not None or contact_differs)
                            and not is_contact_change
                            and not is_new_customer_intro
                            and (is_cross_probe_cue or getattr(ctx, "is_recall_query_this_turn", False))
                        ):
                            ctx.cross_customer_probe_detected = True
                            return

                        # 2-Strict: any different phone/email without explicit correction cue ALWAYS triggers a Context Fence
                        if conflicting_profile is not None or (contact_differs and not is_contact_change):
                            cur.execute(
                                "SELECT COALESCE(MAX(message_id), 0) AS max_id FROM chat_messages WHERE session_id = %s;",
                                (ctx.session_id,),
                            )
                            max_row = cur.fetchone()
                            max_msg_id = int((max_row or {}).get("max_id") or 0)

                            self._reset_demand_state(ctx)
                            ctx.context_fence_message_id = max_msg_id
                            ctx.fence_triggered_this_turn = True
                            ctx.history_summary = ""
                            ctx.summary_through_message_id = 0
                            ctx.summary_version = int(getattr(ctx, "summary_version", 0) or 0) + 1
                            ctx.summary_applied = False
                            ctx.recent_messages = []
                            ctx.total_message_count = 0
                            ctx.full_name = None

                            if conflicting_profile is not None:
                                new_pid = str(conflicting_profile["profile_id"])
                                ctx.profile_id = new_pid
                                ctx.phone = phone
                                ctx.email = email
                                self._apply_turn_entities(ctx, user_message, turn_entities, None, False)
                                cur.execute(
                                    "UPDATE customer_profiles SET updated_at = %s WHERE profile_id = %s;",
                                    (ts, new_pid),
                                )
                            else:
                                # Brand-new customer phone/email under 2-Strict: create isolated profile
                                self._apply_turn_entities(ctx, user_message, turn_entities, None, False)
                                new_pid = f"prof-{uuid.uuid4().hex[:16]}"
                                cur.execute(
                                    """
                                    INSERT INTO customer_profiles (
                                        profile_id, primary_phone, primary_email, full_name,
                                        customer_type, technical_level, active_service, interested_services,
                                        budget_text, budget_vnd, technical_requirements, topic_history,
                                        created_at, updated_at
                                    ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s::jsonb, %s, %s, %s::jsonb, %s::jsonb, %s, %s);
                                    """,
                                    (
                                        new_pid,
                                        phone,
                                        email,
                                        ctx.full_name,
                                        ctx.customer_type,
                                        ctx.technical_level,
                                        ctx.active_service,
                                        json.dumps(ctx.interested_services, ensure_ascii=False),
                                        ctx.budget_text,
                                        ctx.budget_vnd,
                                        json.dumps(ctx.technical_requirements, ensure_ascii=False),
                                        json.dumps({k: v.model_dump() for k, v in ctx.topics.items()}, ensure_ascii=False),
                                        ts,
                                        ts,
                                    ),
                                )
                                ctx.profile_id = new_pid
                                ctx.phone = phone
                                ctx.email = email

                            try:
                                from backend.core.memory_facts import invalidate_memory_facts_before_fence

                                invalidate_memory_facts_before_fence(ctx.session_id, max_msg_id)
                            except Exception:
                                pass
                        else:
                            # In-session contact addition or correction on P1
                            self._apply_turn_entities(ctx, user_message, turn_entities, fallback_entities, True)
                            cur.execute("SELECT * FROM customer_profiles WHERE profile_id = %s LIMIT 1;", (ctx.profile_id,))
                            p1 = cur.fetchone()
                            cur.execute(
                                "SELECT COUNT(*) AS cnt FROM conversation_sessions WHERE profile_id = %s AND session_id != %s;",
                                (ctx.profile_id, ctx.session_id),
                            )
                            other_sess_cnt = int((cur.fetchone() or {}).get("cnt") or 0)

                            if phone:
                                ctx.phone = phone
                            if email:
                                ctx.email = email

                            if p1:
                                new_phone = p1.get("primary_phone")
                                new_email = p1.get("primary_email")
                                if phone and (not new_phone or is_contact_change or other_sess_cnt == 0):
                                    new_phone = phone
                                if email and (not new_email or is_contact_change or other_sess_cnt == 0):
                                    new_email = email

                                cur.execute(
                                    """
                                    UPDATE customer_profiles
                                    SET primary_phone = %s,
                                        primary_email = %s,
                                        customer_type = %s,
                                        technical_level = %s,
                                        active_service = %s,
                                        interested_services = %s::jsonb,
                                        budget_text = %s,
                                        budget_vnd = %s,
                                        technical_requirements = %s::jsonb,
                                        topic_history = %s::jsonb,
                                        updated_at = %s
                                    WHERE profile_id = %s;
                                    """,
                                    (
                                        new_phone,
                                        new_email,
                                        ctx.customer_type,
                                        ctx.technical_level,
                                        ctx.active_service,
                                        json.dumps(ctx.interested_services, ensure_ascii=False),
                                        ctx.budget_text,
                                        ctx.budget_vnd,
                                        json.dumps(ctx.technical_requirements, ensure_ascii=False),
                                        json.dumps({k: v.model_dump() for k, v in ctx.topics.items()}, ensure_ascii=False),
                                        ts,
                                        ctx.profile_id,
                                    ),
                                )
                else:
                    # No contact in this turn: apply entity updates normally
                    self._apply_turn_entities(ctx, user_message, turn_entities, fallback_entities, True)
                    if ctx.profile_id is not None:
                        cur.execute(
                            """
                            UPDATE customer_profiles
                            SET customer_type = %s,
                                technical_level = %s,
                                active_service = %s,
                                interested_services = %s::jsonb,
                                budget_text = %s,
                                budget_vnd = %s,
                                technical_requirements = %s::jsonb,
                                topic_history = %s::jsonb,
                                updated_at = %s
                            WHERE profile_id = %s;
                            """,
                            (
                                ctx.customer_type,
                                ctx.technical_level,
                                ctx.active_service,
                                json.dumps(ctx.interested_services, ensure_ascii=False),
                                ctx.budget_text,
                                ctx.budget_vnd,
                                json.dumps(ctx.technical_requirements, ensure_ascii=False),
                                json.dumps({k: v.model_dump() for k, v in ctx.topics.items()}, ensure_ascii=False),
                                ts,
                                ctx.profile_id,
                            ),
                        )

                # Persist session context_state & profile link & summary fields
                cur.execute(
                    """
                    UPDATE conversation_sessions
                    SET profile_id = %s,
                        context_state = %s::jsonb,
                        summary_text = %s,
                        summary_through_message_id = %s,
                        last_activity = %s,
                        updated_at = %s
                    WHERE session_id = %s;
                    """,
                    (
                        ctx.profile_id,
                        json.dumps(_serialize_context_state(ctx), ensure_ascii=False),
                        ctx.history_summary,
                        int(ctx.summary_through_message_id or 0),
                        ts,
                        ts,
                        ctx.session_id,
                    ),
                )
            conn.commit()

    def update_context_from_turn(
        self,
        ctx: CustomerContext,
        user_message: str,
        entities: EntityExtractionResult,
        intent: IntentResult,
        turn_entities: EntityExtractionResult | None = None,
    ) -> CustomerContext:
        _ = intent
        clean_msg = _strip_zero_width(user_message).strip()
        with session_lock(ctx.session_token or ctx.session_id):
            # Security decisions belong to dialogue_manager. Preserve the entire session.
            if is_prompt_injection(clean_msg):
                return ctx

            # CTX-05: Natural-language context reset ("bắt đầu lại", "chủ đề mới", ...)
            if is_natural_reset_request(clean_msg):
                max_id = max((int(m.get("message_id") or 0) for m in ctx.recent_messages), default=0)
                try:
                    with get_connection() as conn:
                        with conn.cursor(row_factory=dict_row) as cur:
                            cur.execute(
                                "SELECT COALESCE(MAX(message_id), 0) AS max_id FROM chat_messages WHERE session_id = %s;",
                                (ctx.session_id,),
                            )
                            row = cur.fetchone()
                            max_id = max(max_id, int((row or {}).get("max_id") or 0))
                except Exception:
                    pass
                self._reset_demand_state(ctx)
                ctx.context_fence_message_id = max_id
                ctx.fence_triggered_this_turn = True
                ctx.history_summary = ""
                ctx.summary_through_message_id = 0
                ctx.summary_version = int(getattr(ctx, "summary_version", 0) or 0) + 1
                ctx.summary_applied = False
                ctx.recent_messages = []
                ctx.total_message_count = 0
                try:
                    from backend.core.memory_facts import invalidate_memory_facts_before_fence

                    invalidate_memory_facts_before_fence(ctx.session_id, max_id)
                except Exception:
                    pass
                _save_mem_context(ctx)
                ctx.estimated_history_tokens = self.estimate_prompt_history_tokens(ctx)
                return ctx

            ctx.is_recall_query_this_turn = is_recall_or_verification_query(clean_msg)
            ctx.fence_triggered_this_turn = False
            ctx.cross_customer_probe_detected = False
            if turn_entities is None:
                turn_entities = extract_entities(clean_msg, history=None)
            phone, email = extract_contacts(clean_msg)
            save_in_memory = False
            try:
                self._persist_session_and_profile(
                    ctx=ctx,
                    phone=phone,
                    email=email,
                    user_message=clean_msg,
                    turn_entities=turn_entities,
                    fallback_entities=entities,
                )
            except Exception as exc:
                logger.debug("update_context_from_turn fallback to memory (%s)", type(exc).__name__)
                norm_msg = normalize_vietnamese_text(clean_msg)
                is_contact_change = bool(_CONTACT_CHANGE_CUE_RE.search(norm_msg))
                is_new_customer_intro = bool(_NEW_CUSTOMER_SWITCH_CUE_RE.search(norm_msg))
                is_cross_probe_cue = bool(_CROSS_PROBE_CUE_RE.search(norm_msg))
                phone_differs = bool(phone and ctx.phone and phone != ctx.phone)
                if phone_differs and not is_contact_change and not is_new_customer_intro and (is_cross_probe_cue or ctx.is_recall_query_this_turn):
                    ctx.cross_customer_probe_detected = True
                elif phone_differs and not is_contact_change:
                    max_id = max((int(m.get("message_id") or 0) for m in ctx.recent_messages), default=0)
                    self._reset_demand_state(ctx)
                    ctx.context_fence_message_id = max_id
                    ctx.fence_triggered_this_turn = True
                    ctx.history_summary = ""
                    ctx.summary_through_message_id = 0
                    ctx.summary_version = int(getattr(ctx, "summary_version", 0) or 0) + 1
                    ctx.summary_applied = False
                    ctx.recent_messages = []
                    ctx.total_message_count = 0
                    ctx.phone = phone
                    if email:
                        ctx.email = email
                    self._apply_turn_entities(ctx, clean_msg, turn_entities, None, False)
                else:
                    self._apply_turn_entities(ctx, clean_msg, turn_entities, entities, False)
                    if phone:
                        ctx.phone = phone
                    if email:
                        ctx.email = email
                next_id = max((int(m.get("message_id") or 0) for m in ctx.recent_messages), default=0) + 1
                ctx.recent_messages.append({"message_id": next_id, "role": "user", "content": clean_msg, "created_at": _now_iso()})
                ctx.total_message_count = max(ctx.total_message_count + 1, len(ctx.recent_messages))
                save_in_memory = True

            # Update grounded memory_facts when turn is NOT a recall/cross-customer probe
            if not ctx.cross_customer_probe_detected and not ctx.is_recall_query_this_turn:
                try:
                    from backend.core.memory_facts import extract_grounded_facts_from_turn

                    new_facts = extract_grounded_facts_from_turn(clean_msg, ctx)
                    _upsert_turn_facts(ctx, new_facts, _turn_plan_codes(clean_msg), [])
                except Exception as exc:
                    logger.debug("memory_facts upsert skipped (%s)", type(exc).__name__)

            ctx.estimated_history_tokens = self.estimate_prompt_history_tokens(ctx)
            if save_in_memory:
                _save_mem_context(ctx)
            return ctx

    def resolve_references(
        self,
        message: str,
        ctx: CustomerContext,
        intent: IntentResult,
    ) -> str:
        clean_msg = _strip_zero_width(message).strip()
        if not clean_msg:
            return clean_msg

        norm = strip_vietnamese_tones(clean_msg).lower()
        norm_clean = re.sub(r"[^\w\s]", " ", norm)
        norm_clean = re.sub(r"\s+", " ", norm_clean).strip()

        pending_res = resolve_pending_option_reply(clean_msg, ctx)
        if pending_res:
            rtype = pending_res.get("type")
            if rtype == "select_option":
                kind = pending_res.get("kind")
                val = str(pending_res.get("value") or "")
                idx = pending_res.get("index")
                if kind == "service" and val:
                    return f"{clean_msg} (Chọn mục {idx}: Dịch vụ: {val}; Bảng giá và thông tin gói {val})"
                if kind == "plan" and val:
                    svc_part = f"; Dịch vụ: {ctx.active_service}" if ctx.active_service != UNKNOWN_VALUE else ""
                    return f"{clean_msg} (Gói tham chiếu: {val}{svc_part})"
            elif rtype == "reject_pending":
                excerpt = str(pending_res.get("prompt_excerpt") or "")[:140]
                return f"{clean_msg} (Khách từ chối/bỏ qua đề xuất trước: {excerpt})"
            elif rtype == "provide_location":
                loc = str(pending_res.get("location") or "")
                svc_part = f"Dịch vụ: {ctx.active_service}; " if ctx.active_service != UNKNOWN_VALUE else ""
                return f"{clean_msg} ({svc_part}Địa điểm mong muốn: {loc}; Trung tâm dữ liệu tại {loc})"

        if _AFFIRMATIVE_REPLY_RE.match(norm_clean) and ctx.recent_messages:
            last_assistant = next(
                (m["content"] for m in reversed(ctx.recent_messages) if m.get("role") == "assistant" and m.get("content")),
                "",
            )
            if last_assistant and ("?" in last_assistant or "tư vấn" in last_assistant.lower() or "muốn" in last_assistant.lower()):
                svc_hint = f"Dịch vụ: {ctx.active_service}; " if ctx.active_service != UNKNOWN_VALUE else ""
                return f"{clean_msg} ({svc_hint}Đồng ý với đề xuất trước của trợ lý: {last_assistant[:200]})"

        if _PURE_SMALLTALK_RE.match(norm_clean):
            return clean_msg
        if intent.primary_intent == IntentType.OUT_OF_SCOPE and ctx.active_service == UNKNOWN_VALUE and not ctx.pending_options:
            return clean_msg

        services_in_msg = extract_all_services(clean_msg)
        # Exempt general catalog-overview queries (e.g. "bên mình có những dịch vụ gì") from leaking prior service/plan
        if not services_in_msg and re.search(
            r"\b(co\s+nhung\s+dich\s+vu\s+(?:gi|nao)|cac\s+dich\s+vu\s+(?:nao|gi)|nhung\s+dich\s+vu\s+(?:gi|nao)|cung\s+cap\s+(?:nhung\s+)?dich\s+vu\s+(?:gi|nao)|dich\s+vu\s+gi|ben\s+(?:ban|minh|168winwin)\s+co\s+(?:nhung\s+)?dich\s+vu)\b",
            norm_clean,
        ):
            return clean_msg

        has_ref_cue = bool(_REFERENTIAL_CUE_RE.search(norm_clean) or _HIGHEST_PLAN_RE.search(norm_clean))
        is_short_followup = len(norm_clean.split()) <= 6 and not services_in_msg and ctx.active_service != UNKNOWN_VALUE

        if not (intent.context_dependent or has_ref_cue or is_short_followup):
            return clean_msg

        plans = list(ctx.last_mentioned_plans or [])
        selected_plans: list[str] = []
        hint_parts: list[str] = []

        if plans:
            ordinal_hits: list[tuple[int, str]] = []
            for m in _ORDINAL_FIRST_RE.finditer(norm_clean):
                ordinal_hits.append((m.start(), plans[0]))
            if len(plans) >= 2:
                for m in _ORDINAL_SECOND_RE.finditer(norm_clean):
                    ordinal_hits.append((m.start(), plans[1]))
            if len(plans) >= 3:
                for m in _ORDINAL_THIRD_RE.finditer(norm_clean):
                    ordinal_hits.append((m.start(), plans[2]))
            for m in _ORDINAL_LAST_RE.finditer(norm_clean):
                ordinal_hits.append((m.start(), plans[-1]))

            if ordinal_hits:
                ordinal_hits.sort(key=lambda item: item[0])
                for _, p_name in ordinal_hits:
                    if p_name not in selected_plans:
                        selected_plans.append(p_name)
            elif _ORDINAL_PAIR_RE.search(norm_clean):
                selected_plans = plans[:2]
            elif ctx.focused_plan in plans and (_FOCUSED_PLAN_RE.search(norm_clean) or _HIGHEST_PLAN_RE.search(norm_clean)):
                selected_plans = [ctx.focused_plan]
            elif _COMP_CHEAPER_RE.search(norm_clean):
                if len(plans) >= 2:
                    selected_plans = [plans[0]]
                else:
                    selected_plans = plans[:1]
                hint_parts.append("ưu tiên gói giá thấp hơn")
            elif _COMP_HIGHER_RE.search(norm_clean):
                if len(plans) >= 2:
                    selected_plans = [plans[-1]]
                else:
                    selected_plans = plans[:1]
                hint_parts.append("ưu tiên gói cấu hình/giá cao hơn")
            else:
                selected_plans = plans[:3]

        context_clauses: list[str] = []
        if selected_plans:
            context_clauses.append(f"Gói tham chiếu: {', '.join(selected_plans)}")

        if ctx.active_service != UNKNOWN_VALUE and ctx.active_service not in services_in_msg:
            context_clauses.append(f"Dịch vụ: {ctx.active_service}")

        if ctx.budget_text != UNKNOWN_VALUE and (
            "ngan sach do" in norm_clean
            or "tam gia do" in norm_clean
            or "muc do" in norm_clean
            or (not selected_plans and parse_vietnamese_budget(clean_msg) is None)
        ):
            context_clauses.append(f"Ngân sách: {ctx.budget_text}")

        if "cau hinh do" in norm_clean or "nhu tren" in norm_clean or "thong so do" in norm_clean:
            spec_items = [
                f"{k}: {v}"
                for k, v in ctx.technical_requirements.items()
                if v and v != UNKNOWN_VALUE
            ]
            if spec_items:
                context_clauses.append(f"Yêu cầu cấu hình: {', '.join(spec_items)}")

        if not selected_plans and ctx.recent_messages:
            unfenced = [
                m for m in ctx.recent_messages
                if int(m.get("message_id") or 0) > int(ctx.context_fence_message_id or 0)
                or int(m.get("message_id") or 0) == 0
            ]
            last_user = next((m["content"] for m in reversed(unfenced) if m.get("role") == "user" and m.get("content") != clean_msg), "")
            if last_user:
                context_clauses.append(f"Ngữ cảnh lượt trước: {last_user[:160]}")

        context_clauses.extend(hint_parts)
        if not context_clauses:
            return clean_msg

        return f"{clean_msg} ({'; '.join(context_clauses)})"

    def format_history_for_prompt(self, ctx: CustomerContext) -> list[dict]:
        """
        Injection-safe prompt history formatting:
        - NEVER emits `role: "system"` for `history_summary`.
        - Returns ONLY `user` / `assistant` turns trimmed to remaining token budget.
        """
        fence_id = int(ctx.context_fence_message_id or 0)
        summary_body = ctx.history_summary or ""
        # P1-4: avoid double-counting [THÔNG TIN CỐT LÕI] when structured state is emitted separately
        if _CORE_FACTS_END in summary_body:
            summary_body = summary_body.split(_CORE_FACTS_END, 1)[1].strip()
        elif _CORE_FACTS_START in summary_body:
            summary_body = ""
        summary_tokens = estimate_tokens(summary_body) if summary_body else 0
        episodic_tokens = sum(
            estimate_tokens(str(em.get("content") or "")[:240])
            for em in (getattr(ctx, "episodic_memories", None) or [])
        )
        budget = max(0, get_max_history_tokens() - summary_tokens - episodic_tokens)

        eligible: list[dict] = []
        for m in ctx.recent_messages:
            msg_id = int(m.get("message_id") or 0)
            if msg_id and msg_id <= fence_id:
                continue
            role = "assistant" if m.get("role") == "assistant" else "user"
            content = str(m.get("content") or "").strip()
            if content:
                eligible.append({"role": role, "content": content})

        selected_rev: list[dict] = []
        used = 0
        for turn in reversed(eligible):
            t_tokens = estimate_tokens(f"{turn['role']}: {turn['content']}")
            if selected_rev and used + t_tokens > budget:
                break
            if not selected_rev and t_tokens > budget and budget > 0:
                max_chars = max(40, int(budget * 3.5) - 16)
                turn = {"role": turn["role"], "content": turn["content"][:max_chars]}
                t_tokens = estimate_tokens(f"{turn['role']}: {turn['content']}")
            selected_rev.append(turn)
            used += t_tokens

        selected_rev.reverse()
        return selected_rev

    def estimate_prompt_history_tokens(self, ctx: CustomerContext) -> int:
        summary_tokens = estimate_tokens(ctx.history_summary) if ctx.history_summary else 0
        turns = self.format_history_for_prompt(ctx)
        turns_tokens = sum(estimate_tokens(f"{t['role']}: {t['content']}") for t in turns)
        return summary_tokens + turns_tokens

    def maybe_summarize_history(
        self,
        ctx: CustomerContext,
        use_llm: bool = True,
        async_llm: bool = False,
    ) -> CustomerContext:
        _safe_ensure_schema()
        with session_lock(ctx.session_token or ctx.session_id):
            return self._maybe_summarize_history_locked(ctx, use_llm=use_llm, async_llm=async_llm)

    def _maybe_summarize_history_locked(
        self,
        ctx: CustomerContext,
        use_llm: bool = True,
        async_llm: bool = False,
    ) -> CustomerContext:
        from backend.core.memory_facts import truncate_on_boundary

        keep_recent = min(MIN_RECENT_MESSAGES, CONTEXT_RECENT_WINDOW)
        fence_id = int(ctx.context_fence_message_id or 0)
        max_hist_tokens = get_max_history_tokens()

        all_unfenced: list[dict] = []
        try:
            with get_connection() as conn:
                with conn.cursor(row_factory=dict_row) as cur:
                    cur.execute(
                        """
                        SELECT message_id, role, content, intent_type, created_at
                        FROM chat_messages
                        WHERE session_id = %s AND message_id > %s
                        ORDER BY message_id ASC;
                        """,
                        (ctx.session_id, fence_id),
                    )
                    rows = cur.fetchall() or []
                    for r in rows:
                        all_unfenced.append(
                            {
                                "message_id": int(r["message_id"]),
                                "role": r["role"],
                                "content": r["content"],
                                "intent_type": r.get("intent_type"),
                                "created_at": r["created_at"].isoformat() if hasattr(r.get("created_at"), "isoformat") else str(r.get("created_at") or ""),
                            }
                        )
        except Exception as exc:
            logger.debug("Loading unfenced history failed (%s)", type(exc).__name__)

        if not all_unfenced and ctx.recent_messages:
            for idx, m in enumerate(ctx.recent_messages, start=1):
                mid = int(m.get("message_id") or 0)
                if mid == 0 or mid > fence_id:
                    item = dict(m)
                    if mid == 0:
                        item["message_id"] = idx
                    all_unfenced.append(item)

        if not all_unfenced:
            ctx.estimated_history_tokens = self.estimate_prompt_history_tokens(ctx)
            return ctx

        # P0-3: compute unsummarized tokens ONLY (never re-count already summarized messages)
        prev_through_id = int(ctx.summary_through_message_id or 0)
        unsummarized_all = [
            m for m in all_unfenced
            if int(m.get("message_id") or 0) > prev_through_id
        ]
        unsummarized_tokens = sum(
            estimate_tokens(f"{m['role']}: {m['content']}") for m in unsummarized_all
        )
        raw_tokens = sum(estimate_tokens(f"{m['role']}: {m['content']}") for m in all_unfenced)
        ctx.total_message_count = max(ctx.total_message_count, len(all_unfenced))

        needs_summary = (
            len(all_unfenced) > CONTEXT_SUMMARY_TRIGGER_MESSAGES
            or ctx.total_message_count > CONTEXT_SUMMARY_TRIGGER_MESSAGES
            or unsummarized_tokens > max_hist_tokens
        )
        if not needs_summary or len(all_unfenced) <= keep_recent:
            ctx.estimated_history_tokens = self.estimate_prompt_history_tokens(ctx)
            return ctx

        older_msgs = all_unfenced[:-keep_recent]
        recent_msgs = all_unfenced[-keep_recent:]
        last_older_id = int(older_msgs[-1].get("message_id") or len(older_msgs))

        if last_older_id <= prev_through_id and ctx.history_summary:
            ctx.recent_messages = recent_msgs
            ctx.summary_applied = True
            ctx.estimated_history_tokens = self.estimate_prompt_history_tokens(ctx)
            return ctx

        newly_aged = [
            m for m in older_msgs
            if int(m.get("message_id") or 0) > prev_through_id
        ]
        newly_aged_tokens = sum(
            estimate_tokens(f"{m['role']}: {m['content']}") for m in newly_aged
        )

        # P0-3: strict batch cadence based on UNSUMMARIZED newly aged messages/tokens
        batch_min = CONTEXT_SUMMARY_BATCH_MESSAGES if use_llm else min(6, CONTEXT_SUMMARY_BATCH_MESSAGES)
        if (
            prev_through_id > 0
            and ctx.history_summary
            and len(newly_aged) < batch_min
            and newly_aged_tokens < int(max_hist_tokens * 0.65)
        ):
            unsummarized_tail = [
                m for m in all_unfenced
                if int(m.get("message_id") or 0) > prev_through_id
            ]
            ctx.recent_messages = unsummarized_tail if unsummarized_tail else recent_msgs
            ctx.summary_applied = True
            ctx.estimated_history_tokens = self.estimate_prompt_history_tokens(ctx)
            return ctx

        core_header = _build_core_facts_header(ctx)
        prior_narrative = _extract_prior_narrative(ctx.history_summary)

        narrative = None
        schedule_bg_llm = False
        if use_llm and async_llm:
            # 1A: serve instant extractive summary now; queue LLM refinement POST-response
            narrative = _extractive_narrative_merge(prior_narrative, newly_aged)
            schedule_bg_llm = True
        elif use_llm:
            narrative = _llm_summarize_narrative(core_header, prior_narrative, newly_aged)
        if not narrative:
            narrative = _extractive_narrative_merge(prior_narrative, newly_aged)
        narrative = _sanitize_summary_delimiters(narrative)

        ctx.recent_messages = recent_msgs
        ctx.summary_through_message_id = last_older_id
        ctx.summary_version = int(getattr(ctx, "summary_version", 0) or 0) + 1
        ctx.summary_applied = True

        full_summary = f"{core_header}\n{narrative}".strip() if narrative else core_header
        ctx.history_summary = full_summary

        # P0-6: Prevent Total Amnesia — NEVER leave both recent_messages=[] and narrative=""
        # when cutting to fit raw_tokens; always truncate on clean sentence/line boundary.
        if self.estimate_prompt_history_tokens(ctx) >= raw_tokens:
            recent_tokens = sum(
                estimate_tokens(f"{t['role']}: {t['content']}")
                for t in self.format_history_for_prompt(ctx)
            )
            allowed_summary_tokens = max(0, raw_tokens - recent_tokens - 2)
            core_tokens = estimate_tokens(core_header)
            if allowed_summary_tokens > core_tokens and narrative:
                max_narr_chars = max(60, int((allowed_summary_tokens - core_tokens) * 3.5) - 4)
                trimmed_narr = truncate_on_boundary(narrative, max_narr_chars)
                ctx.history_summary = f"{core_header}\n{trimmed_narr}" if trimmed_narr else core_header
            elif narrative:
                # Keep at least one concise sentence of narrative instead of dropping everything
                first_sent = truncate_on_boundary(narrative, 180)
                ctx.history_summary = f"{core_header}\n{first_sent}" if first_sent else core_header
            else:
                ctx.history_summary = core_header

            # Trim only down to a minimum of 2 recent messages so conversation continuity is never wiped
            while self.estimate_prompt_history_tokens(ctx) >= raw_tokens and len(ctx.recent_messages) > 2:
                ctx.recent_messages = ctx.recent_messages[1:]

        ctx.estimated_history_tokens = self.estimate_prompt_history_tokens(ctx)

        if schedule_bg_llm and newly_aged:
            from backend.core.summary_queue import SummaryJob

            ctx.pending_summary_job = SummaryJob(
                session_id=ctx.session_id,
                session_token=ctx.session_token,
                fence_message_id=fence_id,
                summary_version=ctx.summary_version,
                through_message_id=last_older_id,
                core_header=core_header,
                prior_narrative=prior_narrative,
                newly_aged_messages=list(newly_aged),
                grounded_facts=list(getattr(ctx, "memory_facts", None) or []),
                fallback_extractive=ctx.history_summary,
            )

        try:
            ts = _now_iso()
            with get_connection() as conn:
                with conn.cursor() as cur:
                    cur.execute(
                        """
                        UPDATE conversation_sessions
                        SET summary_text = %s,
                            summary_through_message_id = %s,
                            context_state = %s::jsonb,
                            updated_at = %s
                        WHERE session_id = %s;
                        """,
                        (
                            ctx.history_summary,
                            int(ctx.summary_through_message_id),
                            json.dumps(_serialize_context_state(ctx), ensure_ascii=False),
                            ts,
                            ctx.session_id,
                        ),
                    )
                conn.commit()
        except Exception as exc:
            logger.debug("Persisting summary failed (%s)", type(exc).__name__)

        return ctx

    def dispatch_post_response_summary(self, ctx: CustomerContext, can_use_llm: bool = True) -> bool:
        """1A: enqueue pending LLM summary refinement strictly AFTER response persistence."""
        job = getattr(ctx, "pending_summary_job", None)
        ctx.pending_summary_job = None
        if job is None or not can_use_llm:
            return False
        from backend.core.summary_queue import enqueue_summary_job

        enqueue_summary_job(job)
        return True

    def retrieve_episodic_memories(
        self,
        ctx: CustomerContext,
        query: str,
        limit: int = 3,
    ) -> list[dict[str, Any]]:
        """
        Layer 3 Episodic Memory (<20ms, 0ms VRAM swap):
        Searches older unfenced `chat_messages` strictly within THIS `ctx.session_id`
        using Vietnamese lexical & entity overlap.
        """
        clean_q = _strip_zero_width(query).strip()
        if not clean_q:
            return []
        if not ctx.summary_applied and ctx.total_message_count <= len(ctx.recent_messages):
            return []

        fence_id = int(ctx.context_fence_message_id or 0)
        recent_ids = {
            int(m.get("message_id") or 0)
            for m in (ctx.recent_messages or [])
            if int(m.get("message_id") or 0) > 0
        }
        recent_contents = {str(m.get("content") or "").strip() for m in (ctx.recent_messages or [])}

        candidate_rows: list[dict[str, Any]] = []
        try:
            with get_connection() as conn:
                with conn.cursor(row_factory=dict_row) as cur:
                    cur.execute(
                        """
                        SELECT message_id, role, content, intent_type, created_at
                        FROM chat_messages
                        WHERE session_id = %s AND message_id > %s
                        ORDER BY message_id DESC
                        LIMIT %s;
                        """,
                        (ctx.session_id, fence_id, 300),
                    )
                    candidate_rows = list(cur.fetchall() or [])
        except Exception as exc:
            logger.debug("retrieve_episodic_memories DB fallback to memory (%s)", type(exc).__name__)

        # CTX-06: Support _MEM_SESSIONS / offline in-memory messages when DB returns empty
        if not candidate_rows:
            with _MEM_SESSIONS_LOCK:
                mem_ctx = _MEM_SESSIONS.get(ctx.session_token)
                mem_src = list(mem_ctx.recent_messages) if mem_ctx is not None else list(ctx.recent_messages or [])
            candidate_rows = [
                dict(m) for m in reversed(mem_src)
                if int(m.get("message_id") or 0) == 0 or int(m.get("message_id") or 0) > fence_id
            ]
            if not candidate_rows:
                return []

        stopwords = {
            "la", "gi", "cua", "toi", "minh", "ban", "cho", "hoi", "ve", "co", "khong",
            "duoc", "nhu", "the", "nao", "o", "va", "thi", "sao", "em", "anh", "chi",
            "voi", "nhe", "a", "nhi", "luc", "nay", "truoc", "lai", "can", "muon", "goi",
            "dich", "vu", "bao", "nhieu", "nay", "do", "kia", "cac", "nhung", "mot", "cai",
        }
        synonyms = {
            "vps": ("may", "chu", "ao"),
            "domain": ("ten", "mien"),
            "backup": ("sao", "luu"),
            "user": ("nguoi", "dung", "ccu"),
            "colocation": ("cho", "dat", "rack"),
            "vat": ("hoa", "don"),
        }
        q_norm = strip_vietnamese_tones(clean_q).lower()
        q_norm = re.sub(r"[^\w\s.+/-]", " ", q_norm)
        q_norm = re.sub(r"\bwebsite\b", "web", q_norm)
        raw_tokens = [t for t in q_norm.split() if len(t) >= 2 and t not in stopwords]
        if not raw_tokens:
            return []
        expanded_tokens = set(raw_tokens)
        for t in list(raw_tokens):
            if t in synonyms:
                expanded_tokens.update(synonyms[t])
            for k, vals in synonyms.items():
                if t in vals:
                    expanded_tokens.add(k)

        phrase_entities = (
            "ha noi",
            "ho chi minh",
            "tp hcm",
            "sai gon",
            "binh duong",
            "ban hang",
            "thuong mai",
            "ke toan",
            "ngan sach",
            "bang thong",
            "hoan tien",
            "nam thang long",
            "tan thuan",
            "phap van",
            "song than",
        )
        q_phrases = {p for p in phrase_entities if p in q_norm}

        entity_tokens = {
            t for t in raw_tokens
            if any(ch.isdigit() for ch in t)
            or t in {
                "vps", "cloud", "server", "email", "colocation", "colo", "ubuntu", "windows",
                "centos", "debian", "wordpress", "openstack", "ceph", "ssl", "ddos", "backup",
                "spf", "dkim", "ptr", "nvme", "ssd", "ram", "vcpu", "cpu", "hanoi", "tphcm",
                "viettel", "vnpt", "phap", "thang", "hoan", "tien", "web",
                "docker", "k8s", "kubernetes", "odoo", "erp", "crm", "magento", "laravel",
                "nextjs", "nodejs", "python", "mysql", "postgres", "postgresql", "redis",
                "minecraft", "game", "gpu", "rtx", "a100", "h100", "dedicated", "rack",
                "domain", "hosting", "migrate", "firewall", "api", "backend", "ecommerce",
            }
        }
        token_set = expanded_tokens

        scored: list[tuple[float, int, dict[str, Any]]] = []
        total_rows = max(1, len(candidate_rows))
        for idx, row in enumerate(candidate_rows):
            msg_id = int(row.get("message_id") or 0)
            content = str(row.get("content") or "").strip()
            if not content:
                continue
            if msg_id and msg_id in recent_ids:
                continue
            if not msg_id and content in recent_contents:
                continue

            role_str = "assistant" if row.get("role") == "assistant" else "user"
            # CTX-06: Strip markdown tables & long bullet blocks before lexical scoring so long assistant tables don't dominate
            clean_for_score = content
            if role_str == "assistant":
                non_table_lines = [ln for ln in content.splitlines() if not ln.strip().startswith("|")]
                clean_for_score = "\n".join(non_table_lines)[:400]

            c_norm = strip_vietnamese_tones(clean_for_score).lower()
            c_norm = re.sub(r"[^\w\s.+/-]", " ", c_norm)
            c_norm = re.sub(r"\bwebsite\b", "web", c_norm)
            c_tokens = set(t for t in c_norm.split() if len(t) >= 2)
            overlap = token_set & c_tokens
            matched_phrases = {p for p in q_phrases if p in c_norm}
            if not overlap and not matched_phrases:
                continue

            score = 0.0
            for tok in overlap:
                score += 2.0 if tok in entity_tokens else 1.0
            score += 2.0 * len(matched_phrases)
            # CTX-06: 1.5x user-turn weighting (customer's own requirements matter more than assistant boilerplate)
            if role_str == "user":
                score *= 1.5
            # Require either >=2 overlapping tokens or >=1 high-signal entity token
            if score < 2.0:
                continue
            # Slight recency boost so tie goes to newer relevant turn
            recency_bonus = (total_rows - idx) / (total_rows * 10.0)
            scored.append(
                (
                    score + recency_bonus,
                    msg_id,
                    {
                        "message_id": msg_id,
                        "role": role_str,
                        "content": _sanitize_summary_delimiters(re.sub(r"\s+", " ", clean_for_score))[:220],
                        "score": round(score, 2),
                    },
                )
            )

        scored.sort(key=lambda item: item[0], reverse=True)
        top = sorted(scored[: max(1, limit)], key=lambda item: item[1])
        return [item[2] for item in top]

    def update_assistant_turn_context(
        self,
        ctx: CustomerContext,
        assistant_reply: str,
        sql_plans: list[dict] | None = None,
    ) -> None:
        reply_str = str(assistant_reply or "")
        norm_rep = strip_vietnamese_tones(reply_str).lower()
        codes = _turn_plan_codes(reply_str)
        sql_codes: list[str] = []
        extracted_names: list[str] = []
        hits: list[tuple[int, str]] = []
        try:
            catalog = sql_plans or (get_all_service_plans() if reply_str else [])
        except Exception:
            catalog = []
            hits = [(m.start(), m.group(1)) for m in _FALLBACK_PLAN_RE.finditer(reply_str)]
        for plan in catalog:
            name = str(plan.get("plan_name") or "").strip()
            code = str(plan.get("plan_code") or "").strip().upper()
            if sql_plans and code:
                sql_codes.append(code)
            if sql_plans and name and name not in extracted_names:
                extracted_names.append(name)
            plain = strip_vietnamese_tones(name).lower()
            match = None
            if plain and plain in norm_rep:
                match = re.search(rf"(?<![a-z0-9]){re.escape(plain)}(?![a-z0-9])", norm_rep)
            if not match and code and code.lower() in norm_rep:
                match = re.search(rf"\b{re.escape(code.lower())}\b", norm_rep)
            if match or (code and code in codes):
                if name:
                    hits.append((match.start() if match else len(norm_rep), name))
                if code and code not in codes:
                    codes.append(code)
        mentioned = list(dict.fromkeys(name for _, name in sorted(hits)))
        if not extracted_names:
            extracted_names = mentioned or codes
        is_catalog_overview = (
            "cloud server" in norm_rep
            and "cloud vps" in norm_rep
            and "email server" in norm_rep
            and "colocation" in norm_rep
            and "1." in reply_str
            and "4." in reply_str
        )

        if not ctx.cross_customer_probe_detected:
            # Only validated assistant replies can establish ticket ownership for recall.
            tickets = _SUPPORT_TICKET_RE.findall(reply_str.upper())
            plan_codes = [] if is_catalog_overview else (codes or sql_codes)
            _upsert_turn_facts(ctx, [], plan_codes, tickets)

        if extracted_names and not is_catalog_overview:
            # SQL may return several options even when the answer singles out just one.
            if mentioned or len(extracted_names) == 1:
                focus = mentioned or extracted_names
                ctx.focused_plan = focus[0] if len(focus) == 1 else ""
            if ctx.focused_plan not in extracted_names[:10]:
                ctx.focused_plan = ""
            # CTX-05 (K2-T6): preserve up to 3 most recently discussed plans so "so sánh 2 gói trên" still works
            if len(extracted_names) == 1 and ctx.last_mentioned_plans:
                merged_plans = [extracted_names[0]] + [
                    p for p in ctx.last_mentioned_plans if p != extracted_names[0]
                ]
                ctx.last_mentioned_plans = merged_plans[:10]
            else:
                ctx.last_mentioned_plans = extracted_names[:10]
            if ctx.active_service != UNKNOWN_VALUE:
                existing = ctx.topics.get(ctx.active_service)
                if existing:
                    existing.last_mentioned_plans = list(ctx.last_mentioned_plans)
                    existing.updated_at = _now_iso()
                else:
                    ctx.topics[ctx.active_service] = TopicState(
                        service=ctx.active_service,
                        budget_text=ctx.budget_text,
                        budget_vnd=ctx.budget_vnd,
                        technical_requirements=dict(ctx.technical_requirements),
                        last_mentioned_plans=list(ctx.last_mentioned_plans),
                        updated_at=_now_iso(),
                    )

        had_pending = bool(ctx.pending_options or ctx.pending_question_type)
        # Populate pending_options state machine for next-turn elliptical/numeric disambiguation
        if is_catalog_overview:
            ctx.pending_options = [
                {"index": 1, "kind": "service", "value": "Cloud Server", "label": "Cloud Server"},
                {"index": 2, "kind": "service", "value": "Cloud VPS", "label": "Cloud VPS"},
                {"index": 3, "kind": "service", "value": "Email Server", "label": "Email Server"},
                {"index": 4, "kind": "service", "value": "Colocation", "label": "Colocation"},
            ]
            ctx.pending_question_type = "choose_service"
            ctx.pending_prompt_excerpt = reply_str[:200]
        elif extracted_names:
            # P1-8: When replying with only 1 plan AND a yes/no confirmation question,
            # mark pending_question_type='yes_no_offer' so answering "không" won't wrongly reject that plan.
            is_single_yes_no = (
                len(extracted_names) == 1
                and "?" in reply_str
                and any(k in norm_rep for k in ("ban co muon", "co muon", "tao phieu", "tu van them", "dang ky"))
            )
            if is_single_yes_no:
                ctx.pending_options = []
                ctx.pending_question_type = "yes_no_offer"
            else:
                ctx.pending_options = [
                    {"index": idx, "kind": "plan", "value": name, "label": name}
                    for idx, name in enumerate(extracted_names[:8], start=1)
                ]
                ctx.pending_question_type = "choose_plan"
            ctx.pending_prompt_excerpt = reply_str[:200]
        elif any(k in norm_rep for k in ("khu vuc nao", "o dau", "ha noi", "tp.hcm", "ho chi minh")) and "?" in reply_str:
            ctx.pending_options = []
            ctx.pending_question_type = "location_or_slot"
            ctx.pending_prompt_excerpt = reply_str[:200]
        elif "?" in reply_str or any(k in norm_rep for k in ("ban muon", "ban co muon", "ban dang quan tam")):
            ctx.pending_options = []
            ctx.pending_question_type = "yes_no_offer"
            ctx.pending_prompt_excerpt = reply_str[:200]
        else:
            ctx.pending_options = []
            ctx.pending_question_type = ""
            ctx.pending_prompt_excerpt = ""

        has_any_state = bool(
            had_pending
            or extracted_names
            or ctx.active_service != UNKNOWN_VALUE
            or ctx.unmet_notes
            or ctx.pending_options
            or ctx.pending_question_type
            or ctx.preferred_location != UNKNOWN_VALUE
            or ctx.soft_constraints
            or ctx.rejected_plans
            or ctx.global_budget_vnd is not None
            or ctx.session_id.startswith("mem-")
        )
        if not has_any_state:
            return

        try:
            _safe_ensure_schema()
            ts = _now_iso()
            with get_connection() as conn:
                with conn.cursor() as cur:
                    cur.execute(
                        """
                        UPDATE conversation_sessions
                        SET context_state = %s::jsonb,
                            updated_at = %s
                        WHERE session_id = %s;
                        """,
                        (
                            json.dumps(_serialize_context_state(ctx), ensure_ascii=False),
                            ts,
                            ctx.session_id,
                        ),
                    )
                conn.commit()
        except Exception as exc:
            logger.debug("Persisting assistant turn context failed (%s)", type(exc).__name__)
        if ctx.session_id.startswith("mem-"):
            ctx.recent_messages.append({"message_id": 0, "role": "assistant", "content": assistant_reply or "", "created_at": _now_iso()})
            ctx.recent_messages = ctx.recent_messages[-CONTEXT_RECENT_WINDOW:]
            _save_mem_context(ctx)


_default_context_manager = ContextManager()
DEFAULT_CONTEXT_MANAGER = _default_context_manager


def dispatch_post_response_summary(ctx: CustomerContext, can_use_llm: bool = True) -> bool:
    return _default_context_manager.dispatch_post_response_summary(ctx, can_use_llm=can_use_llm)


def load_context(session_token: str) -> CustomerContext:
    return _default_context_manager.load_context(session_token)


def update_context_from_turn(
    ctx: CustomerContext,
    user_message: str,
    entities: EntityExtractionResult,
    intent: IntentResult,
    turn_entities: EntityExtractionResult | None = None,
) -> CustomerContext:
    return _default_context_manager.update_context_from_turn(
        ctx, user_message, entities, intent, turn_entities=turn_entities
    )


def resolve_references(message: str, ctx: CustomerContext, intent: IntentResult) -> str:
    return _default_context_manager.resolve_references(message, ctx, intent)


def maybe_summarize_history(
    ctx: CustomerContext,
    use_llm: bool = True,
    async_llm: bool = False,
) -> CustomerContext:
    return _default_context_manager.maybe_summarize_history(ctx, use_llm=use_llm, async_llm=async_llm)


def format_history_for_prompt(ctx: CustomerContext) -> list[dict]:
    return _default_context_manager.format_history_for_prompt(ctx)


def estimate_prompt_history_tokens(ctx: CustomerContext) -> int:
    return _default_context_manager.estimate_prompt_history_tokens(ctx)


def update_assistant_turn_context(
    ctx: CustomerContext,
    assistant_reply: str,
    sql_plans: list[dict] | None = None,
) -> None:
    _default_context_manager.update_assistant_turn_context(ctx, assistant_reply, sql_plans=sql_plans)


def retrieve_episodic_memories(
    ctx: CustomerContext,
    query: str,
    limit: int = 3,
) -> list[dict[str, Any]]:
    return _default_context_manager.retrieve_episodic_memories(ctx, query, limit=limit)

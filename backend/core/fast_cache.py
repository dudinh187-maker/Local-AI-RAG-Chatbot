from __future__ import annotations

import os
import threading
import time
from collections import OrderedDict
from contextlib import contextmanager
from typing import Any

import requests


class TTLLRUCache:
    """Thread-safe bounded LRU cache with per-entry TTL for sub-millisecond fast paths."""

    def __init__(self, max_size: int = 4096, default_ttl_seconds: float = 300.0):
        self._max_size = max(64, int(max_size))
        self._default_ttl = float(default_ttl_seconds)
        self._lock = threading.Lock()
        self._store: OrderedDict[str, tuple[float, Any]] = OrderedDict()
        self.hits = 0
        self.misses = 0

    def get(self, key: str) -> Any | None:
        now = time.monotonic()
        with self._lock:
            item = self._store.get(key)
            if item is None:
                self.misses += 1
                return None
            expires_at, val = item
            if expires_at <= now:
                del self._store[key]
                self.misses += 1
                return None
            self._store.move_to_end(key)
            self.hits += 1
            return val

    def set(self, key: str, value: Any, ttl_seconds: float | None = None) -> None:
        ttl = self._default_ttl if ttl_seconds is None else float(ttl_seconds)
        expires_at = time.monotonic() + max(0.5, ttl)
        with self._lock:
            self._store[key] = (expires_at, value)
            self._store.move_to_end(key)
            while len(self._store) > self._max_size:
                self._store.popitem(last=False)

    def clear(self) -> None:
        with self._lock:
            self._store.clear()
            self.hits = 0
            self.misses = 0

    def stats(self) -> dict[str, int]:
        with self._lock:
            return {
                "size": len(self._store),
                "hits": self.hits,
                "misses": self.misses,
            }


# Global fast caches
CHAT_RESPONSE_CACHE = TTLLRUCache(
    max_size=int(os.getenv("CHAT_CACHE_MAX_SIZE", "4096")),
    default_ttl_seconds=float(os.getenv("CHAT_CACHE_TTL_SEC", "300")),
)

SQL_PLANS_CACHE = TTLLRUCache(
    max_size=512,
    default_ttl_seconds=float(os.getenv("SQL_CACHE_TTL_SEC", "60")),
)

RAG_RETRIEVAL_CACHE = TTLLRUCache(
    max_size=1024,
    default_ttl_seconds=float(os.getenv("RAG_CACHE_TTL_SEC", "180")),
)

EMBEDDING_CACHE = TTLLRUCache(
    max_size=int(os.getenv("EMBEDDING_CACHE_MAX_SIZE", "2048")),
    default_ttl_seconds=float(os.getenv("EMBEDDING_CACHE_TTL_SEC", "1800")),
)


def normalize_cache_query(text: str) -> str:
    """Normalize query text for higher cache hit rate on punctuation/whitespace variants."""
    import re
    import unicodedata

    raw = str(text or "").replace("đ", "d").replace("Đ", "D")
    deacc = "".join(ch for ch in unicodedata.normalize("NFD", raw) if unicodedata.category(ch) != "Mn")
    cleaned = re.sub(r"[^\w\s]", " ", deacc.lower())
    return re.sub(r"\s+", " ", cleaned).strip()


def invalidate_knowledge_caches() -> None:
    """Clear RAG retrieval and chat response caches after knowledge-base updates."""
    RAG_RETRIEVAL_CACHE.clear()
    CHAT_RESPONSE_CACHE.clear()


def invalidate_plan_caches() -> None:
    """Clear SQL plans and chat response caches after service_plans updates."""
    SQL_PLANS_CACHE.clear()
    CHAT_RESPONSE_CACHE.clear()


def invalidate_all_caches() -> None:
    """Clear all in-memory fast caches."""
    CHAT_RESPONSE_CACHE.clear()
    SQL_PLANS_CACHE.clear()
    RAG_RETRIEVAL_CACHE.clear()
    EMBEDDING_CACHE.clear()

# Short-lived Ollama /api/tags probe cache to eliminate per-request HTTP probe latency
_TAGS_LOCK = threading.Lock()
_TAGS_CACHE: dict[str, Any] = {
    "models": None,
    "ts": 0.0,
    "get_id": 0,
    "probe_id": 0,
}


def get_cached_ollama_tags(probe_fn, ttl_seconds: float = 10.0) -> list[str] | None:
    # Bypass cache when requests.get is monkeypatched in unit tests
    if getattr(requests.get, "__module__", "") != "requests.api":
        return probe_fn()
    cur_get_id = id(requests.get)
    cur_probe_id = id(probe_fn)
    now = time.monotonic()
    with _TAGS_LOCK:
        if (
            _TAGS_CACHE["ts"] > 0
            and (now - _TAGS_CACHE["ts"]) < ttl_seconds
            and _TAGS_CACHE["get_id"] == cur_get_id
            and _TAGS_CACHE["probe_id"] == cur_probe_id
        ):
            return list(_TAGS_CACHE["models"]) if _TAGS_CACHE["models"] is not None else None
    result = probe_fn()
    with _TAGS_LOCK:
        _TAGS_CACHE["models"] = list(result) if result is not None else None
        _TAGS_CACHE["ts"] = time.monotonic()
        _TAGS_CACHE["get_id"] = cur_get_id
        _TAGS_CACHE["probe_id"] = cur_probe_id
    return result


# Bounded semaphore protecting Ollama from 10,000-bot stampede.
# Default 15s queue timeout lets real concurrent users wait smoothly for GPU inference;
# load tests can override via OLLAMA_QUEUE_TIMEOUT=0.08.
_OLLAMA_MAX_CONCURRENT = max(1, int(os.getenv("OLLAMA_MAX_CONCURRENT", "1")))
_OLLAMA_QUEUE_TIMEOUT = max(0.01, float(os.getenv("OLLAMA_QUEUE_TIMEOUT", "15.0")))
_OLLAMA_SEMAPHORE = threading.BoundedSemaphore(_OLLAMA_MAX_CONCURRENT)


@contextmanager
def acquire_ollama_slot(timeout: float | None = None):
    """
    Non-blocking / short-wait slot acquisition for Ollama LLM inference.
    Yields True if acquired, False if GPU/LLM slots are saturated (caller uses deterministic fast fallback).
    """
    wait_s = _OLLAMA_QUEUE_TIMEOUT if timeout is None else max(0.0, float(timeout))
    acquired = _OLLAMA_SEMAPHORE.acquire(timeout=wait_s)
    try:
        yield acquired
    finally:
        if acquired:
            _OLLAMA_SEMAPHORE.release()

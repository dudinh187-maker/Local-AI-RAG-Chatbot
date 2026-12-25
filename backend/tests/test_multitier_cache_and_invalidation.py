from __future__ import annotations

import unittest
from unittest.mock import MagicMock, patch

from backend.core.fast_cache import (
    CHAT_RESPONSE_CACHE,
    EMBEDDING_CACHE,
    RAG_RETRIEVAL_CACHE,
    SQL_PLANS_CACHE,
    invalidate_knowledge_caches,
    invalidate_plan_caches,
    normalize_cache_query,
)
from backend.rag.embedding import create_embedding
from backend.tests import patched_postgres


def _make_prod_embed_post(calls: list[dict]):
    def _post(url, *args, **kwargs):
        calls.append({"url": url, "json": kwargs.get("json")})
        resp = MagicMock(status_code=200)
        resp.raise_for_status = lambda: None
        resp.json = lambda: {"embeddings": [[0.02] * 1024]}
        return resp

    _post.__module__ = "requests.api"
    return _post


class TestMultiTierCacheAndInvalidation(unittest.TestCase):
    def test_embedding_cache_hits_on_punctuation_variants_and_bypasses_monkeypatch(self):
        with patched_postgres():
            # 1. Production-like requests.post -> second call hits EMBEDDING_CACHE (0 HTTP calls)
            prod_calls: list[dict] = []
            with patch("requests.post", new=_make_prod_embed_post(prod_calls)):
                v1 = create_embedding("Cam kết SLA uptime?")
                v2 = create_embedding("cam ket   sla uptime!!!")
                self.assertEqual(len(v1), 1024)
                self.assertEqual(v1, v2)
                self.assertEqual(len(prod_calls), 1)
                self.assertGreaterEqual(EMBEDDING_CACHE.stats()["hits"], 1)

            # 2. Monkeypatched test requests.post -> MUST bypass cache
            mock_calls: list[dict] = []

            def _test_post(url, *args, **kwargs):
                mock_calls.append({"url": url})
                resp = MagicMock(status_code=200)
                resp.raise_for_status = lambda: None
                resp.json = lambda: {"embeddings": [[0.03] * 1024]}
                return resp

            with patch("requests.post", side_effect=_test_post):
                v3 = create_embedding("Cam kết SLA uptime?")
                self.assertEqual(len(mock_calls), 1)
                self.assertEqual(v3[0], 0.03)

    def test_invalidation_helpers_and_normalize_cache_query(self):
        self.assertEqual(normalize_cache_query("  Cloud   VPS?!  "), "cloud vps")
        with patched_postgres():
            RAG_RETRIEVAL_CACHE.set("k1", {"status": "success"})
            CHAT_RESPONSE_CACHE.set("c1", {"reply": "old"})
            SQL_PLANS_CACHE.set("s1", [{"plan_code": "VPS_A"}])

            invalidate_knowledge_caches()
            self.assertIsNone(RAG_RETRIEVAL_CACHE.get("k1"))
            self.assertIsNone(CHAT_RESPONSE_CACHE.get("c1"))
            self.assertIsNotNone(SQL_PLANS_CACHE.get("s1"))

            CHAT_RESPONSE_CACHE.set("c2", {"reply": "old2"})
            invalidate_plan_caches()
            self.assertIsNone(SQL_PLANS_CACHE.get("s1"))
            self.assertIsNone(CHAT_RESPONSE_CACHE.get("c2"))

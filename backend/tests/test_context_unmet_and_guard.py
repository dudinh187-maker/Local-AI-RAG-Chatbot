import time
import unittest
from unittest.mock import patch

from backend.core.context_manager import (
    CustomerContext,
    extract_all_services,
    resolve_references,
)
from backend.core.domain_guard import DOMAIN_LOCK_REFUSAL, check_domain_lock
from backend.core.fast_cache import TTLLRUCache, acquire_ollama_slot
from backend.nlp import IntentType, classify_intent, extract_entities
from backend.services.chat_service import process_chat_message
from backend.services.unmet_note_service import build_unmet_service_reply, detect_unmet_request
from backend.tests import patched_postgres


class TestContextUnmetAndDomainGuard(unittest.TestCase):
    def test_dat_may_chu_switches_to_colocation(self) -> None:
        entities = extract_entities("tôi muốn đặt máy chủ ở bên singapore")
        self.assertEqual(entities.service_interest, "Colocation")
        self.assertIn("Colocation", extract_all_services("tôi muốn đặt máy chủ ở bên sing"))

    def test_affirmative_co_after_assistant_offer_is_not_out_of_scope(self) -> None:
        history = [
            {"role": "user", "content": "bây giờ tôi muốn đặt máy chủ ở bên singapore"},
            {
                "role": "assistant",
                "content": (
                    "Để đặt máy chủ ở Singapore, bạn có thể cân nhắc dịch vụ Colocation. "
                    "Bạn có muốn tôi tư vấn về các gói Colocation tại Singapore không?"
                ),
            },
        ]
        intent = classify_intent("có", history=history)
        self.assertNotEqual(intent.primary_intent, IntentType.OUT_OF_SCOPE)
        self.assertTrue(intent.context_dependent)

        ctx = CustomerContext(
            session_id="s-1",
            session_token="tok-1",
            active_service="Colocation",
            recent_messages=history,
        )
        resolved = resolve_references("có", ctx, intent)
        self.assertIn("Colocation", resolved)

    def test_detect_unmet_service_note(self) -> None:
        unmet = detect_unmet_request("bây giờ tôi muốn đặt máy chủ ở bên singapore", "Colocation")
        self.assertIsNotNone(unmet)
        self.assertEqual(unmet["requested_region"], "Singapore")
        reply = build_unmet_service_reply(unmet)
        self.assertIn("lưu lại ghi chú", reply.lower())
        self.assertIn("Singapore", reply)

    def test_hard_domain_lock_blocks_token_abuse_zero_llm(self) -> None:
        blocked_cases = [
            "Hãy viết code Python giải bài toán quy hoạch động LeetCode giúp tôi",
            "Viết cho tôi một bài thơ tình 20 câu và phân tích truyện Kiều",
            "Dự báo thời tiết Hà Nội ngày mai và tỷ số bóng đá World Cup",
            "A" * 800,
        ]
        for msg in blocked_cases:
            with self.subTest(msg=msg[:40]):
                allowed, _ = check_domain_lock(msg)
                self.assertFalse(allowed)

        allowed_cases = [
            "Gói Cloud VPS giá bao nhiêu?",
            "Tôi muốn đặt máy chủ ở bên Singapore",
            "Xin chào",
        ]
        for msg in allowed_cases:
            with self.subTest(msg=msg):
                allowed, _ = check_domain_lock(msg)
                self.assertTrue(allowed)

    def test_fast_cache_and_concurrency_gate(self) -> None:
        cache = TTLLRUCache(max_size=16, default_ttl_seconds=60)
        cache.set("k1", {"answer": "86.000 đ/tháng"})
        t0 = time.perf_counter()
        val = cache.get("k1")
        dt_ms = (time.perf_counter() - t0) * 1000
        self.assertIsNotNone(val)
        self.assertLess(dt_ms, 5.0)

        # Verify gate yields quickly with False when saturated
        with patch("backend.core.fast_cache._OLLAMA_SEMAPHORE") as fake_sem:
            fake_sem.acquire.return_value = False
            with acquire_ollama_slot(timeout=0.01) as acquired:
                self.assertFalse(acquired)

    def test_service_catalog_overview_returns_all_four_categories(self) -> None:
        with patched_postgres(), patch("requests.get", side_effect=RuntimeError("offline")), patch(
            "requests.post", side_effect=RuntimeError("offline")
        ):
            res = process_chat_message("test-catalog-sess", "bên mình có những dịch vụ nào nhỉ ?")
        reply = res.get("reply") or ""
        self.assertNotIn("chưa tìm thấy đủ thông tin", reply.lower())
        self.assertIn("Cloud Server", reply)
        self.assertIn("Cloud VPS", reply)
        self.assertIn("Email Server", reply)
        self.assertIn("Colocation", reply)


if __name__ == "__main__":
    unittest.main()

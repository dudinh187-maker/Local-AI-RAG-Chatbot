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

    def test_greeting_thanks_ack_variants_not_false_blocked_and_reply_correctly(self) -> None:
        from backend.core.dialogue_manager import _ACK_RE

        allowed_with_keyword = [
            ("ok tôi hiểu rồi", "vâng"),
            ("ok tôi hiểu rồi.", "vâng"),
            ("Ok tôi hiểu rồi ạ", "vâng"),
            ("Ok tôi hiểu rồi nhé", "vâng"),
            ("ok, tôi hiểu rồi", "vâng"),
            ("Ok, tôi hiểu rồi ạ!", "vâng"),
            ("Vâng, em hiểu rồi ạ!", "vâng"),
            ("Dạ vâng, tôi hiểu rồi nhé.", "vâng"),
            ("  ok tôi hiểu rồi  ", "vâng"),
            ("Cảm ơn bạn nhiều nhé", "rất vui"),
            ("Cảm ơn bạn nhiều nhé.", "rất vui"),
            ("Cảm ơn bạn nhiều nhé ạ", "rất vui"),
            ("Cảm ơn bạn nhiều nhé nhé", "rất vui"),
            ("cảm ơn shop nhiều lắm", "rất vui"),
            ("tôi hiểu rồi, cảm ơn bạn nhiều", "rất vui"),
            ("được rồi cảm ơn bạn", "rất vui"),
            ("Hello shop nhé", "xin chào"),
            ("Hello shop ạ", "xin chào"),
            ("Hello shop.", "xin chào"),
            ("Xin chào.", "xin chào"),
            ("chào buổi sáng shop", "xin chào"),
        ]
        for msg, expected_kw in allowed_with_keyword:
            with self.subTest(msg=msg):
                allowed, reason = check_domain_lock(msg)
                self.assertTrue(allowed, msg=f"Blocked unexpectedly: {msg!r} ({reason})")

        # Off-topic messages & over-permissive trailing 'nhieu' probes must still be blocked
        for bad_msg in (
            "ok viết code python giúp tôi",
            "xin chào thời tiết hôm nay ở Hà Nội thế nào?",
            "cảm ơn bạn hãy làm thơ tình giúp tôi",
            "ok nhiều",
            "hi nhiều nhiều nhiều",
            "có nhiều",
        ):
            with self.subTest(bad_msg=bad_msg):
                allowed, _ = check_domain_lock(bad_msg)
                self.assertFalse(allowed, msg=f"Unexpectedly allowed: {bad_msg!r}")

        # ReDoS regression guard: overlapping 'da vang ' repetitions must fail fast (< 20ms)
        redos_payload = "da vang " * 25 + "x"
        t0 = time.perf_counter()
        self.assertIsNone(_ACK_RE.match(redos_payload))
        allowed_redos, _ = check_domain_lock(redos_payload)
        dt_ms = (time.perf_counter() - t0) * 1000
        self.assertFalse(allowed_redos)
        self.assertLess(dt_ms, 20.0, msg=f"ReDoS regression detected: {dt_ms:.2f}ms")

        with patched_postgres(), patch("requests.get", side_effect=RuntimeError("offline")), patch(
            "requests.post", side_effect=RuntimeError("offline")
        ):
            for idx, (msg, expected_kw) in enumerate(allowed_with_keyword):
                with self.subTest(e2e_msg=msg):
                    res = process_chat_message(f"test-greet-ack-{idx}", msg)
                    self.assertEqual(res.get("retrievalMode"), "dialogue")
                    self.assertIn(expected_kw, (res.get("reply") or "").lower())

    def test_benchmark_1000_tracks_cold_fallback_count_and_empty_input(self) -> None:
        from backend.benchmark_1000 import summarize_results

        empty_summary = summarize_results([], tag="empty", concurrency=1, wall_s=0.1)
        self.assertEqual(empty_summary["total_requests"], 0)
        self.assertEqual(empty_summary["cold_fallback_count"], 0)
        self.assertEqual(empty_summary["other_cold_count"], 0)
        self.assertEqual(empty_summary["cold_llm_attempted_count"], 0)

        sample_rows = [
            {
                "id": "1", "category": "rag_policy", "http_status": 200, "latency_ms": 12.0,
                "gen_method": "ollama", "is_cache_hit": True, "route_ok": True, "kw_ok": True, "faith_ok": True,
                "nlu_ms": 1.0, "sql_ms": 0.0, "embed_ms": 0.0, "retrieval_ms": 0.0,
                # Non-zero llm_ttfb_ms on a cache hit must NOT pollute cold_llm_avg_ttfb_ms
                "llm_ttfb_ms": 50.0, "llm_gen_ms": 0.0, "validator_ms": 0.0,
            },
            {
                "id": "2", "category": "sql_pricing", "http_status": 200, "latency_ms": 45.0,
                "gen_method": "deterministic", "is_cache_hit": False, "route_ok": True, "kw_ok": True, "faith_ok": True,
                "nlu_ms": 2.0, "sql_ms": 10.0, "embed_ms": 0.0, "retrieval_ms": 0.0,
                "llm_ttfb_ms": 0.0, "llm_gen_ms": 0.0, "validator_ms": 1.0,
            },
            {
                "id": "3", "category": "rag_policy", "http_status": 200, "latency_ms": 4200.0,
                "gen_method": "ollama", "is_cache_hit": False, "route_ok": True, "kw_ok": True, "faith_ok": True,
                "nlu_ms": 2.0, "sql_ms": 0.0, "embed_ms": 20.0, "retrieval_ms": 15.0,
                "llm_ttfb_ms": 900.0, "llm_gen_ms": 3200.0, "validator_ms": 2.0,
            },
            {
                "id": "4", "category": "rag_policy", "http_status": 200, "latency_ms": 35100.0,
                "gen_method": "deterministic_fallback", "is_cache_hit": False, "route_ok": True, "kw_ok": True, "faith_ok": True,
                "nlu_ms": 2.0, "sql_ms": 0.0, "embed_ms": 20.0, "retrieval_ms": 15.0,
                "llm_ttfb_ms": 0.0, "llm_gen_ms": 35000.0, "validator_ms": 2.0,
            },
            {
                "id": "5", "category": "rag_policy", "http_status": 200, "latency_ms": 80.0,
                "gen_method": "controlled_error", "is_cache_hit": False, "route_ok": True, "kw_ok": False, "faith_ok": True,
                "nlu_ms": 1.0, "sql_ms": 0.0, "embed_ms": 0.0, "retrieval_ms": 0.0,
                "llm_ttfb_ms": 0.0, "llm_gen_ms": 0.0, "validator_ms": 0.0,
            },
            {
                "id": "6", "category": "rag_policy", "http_status": 500, "latency_ms": 100.0,
                "gen_method": "unknown", "is_cache_hit": False, "route_ok": False, "kw_ok": False, "faith_ok": False,
                "nlu_ms": 0.0, "sql_ms": 0.0, "embed_ms": 0.0, "retrieval_ms": 0.0,
                "llm_ttfb_ms": 0.0, "llm_gen_ms": 0.0, "validator_ms": 0.0,
            },
        ]
        s = summarize_results(sample_rows, tag="unit", concurrency=4, wall_s=10.0)
        self.assertEqual(s["http_200"], 5)
        self.assertEqual(s["errors"], 1)
        self.assertEqual(s["cache_hit_count"], 1)
        self.assertEqual(s["deterministic_count"], 1)
        self.assertEqual(s["cold_llm_count"], 1)
        self.assertEqual(s["cold_fallback_count"], 1)
        self.assertEqual(s["other_cold_count"], 1)
        self.assertEqual(s["cold_llm_attempted_count"], 2)
        self.assertEqual(s["cold_llm_avg_ttfb_ms"], 900.0)
        self.assertEqual(s["cold_fallback_p50_ms"], 35100.0)
        self.assertEqual(s["by_category"]["rag_policy"]["fallback_calls"], 1)
        self.assertEqual(s["by_category"]["rag_policy"]["llm_calls"], 1)
        self.assertEqual(s["by_category"]["rag_policy"]["other_calls"], 1)
        self.assertEqual(
            s["cache_hit_count"]
            + s["deterministic_count"]
            + s["cold_llm_count"]
            + s["cold_fallback_count"]
            + s["other_cold_count"],
            s["http_200"],
        )


if __name__ == "__main__":
    unittest.main()

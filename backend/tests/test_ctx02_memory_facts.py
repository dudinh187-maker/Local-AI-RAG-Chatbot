from __future__ import annotations

import unittest

from backend.core.context_manager import CustomerContext
from backend.core.memory_facts import (
    extract_grounded_facts_from_turn,
    invalidate_memory_facts_before_fence,
    load_active_memory_facts,
    truncate_on_boundary,
    upsert_memory_facts,
    verify_summary_against_grounded_facts,
)
from backend.tests import patched_postgres


class TestCTX02MemoryFacts(unittest.TestCase):
    def test_extract_workload_and_persist_with_fence_invalidation(self) -> None:
        with patched_postgres():
            ctx = CustomerContext(
                session_id="sid-mf-1",
                session_token="tok-mf-1",
                active_service="Cloud VPS",
                interested_services=["Cloud VPS"],
                budget_text="600k",
                budget_vnd=600_000,
                preferred_location="Hà Nội",
                context_fence_message_id=0,
            )
            facts = extract_grounded_facts_from_turn(
                "Tôi cần thuê Cloud VPS chạy website WordPress khoảng 300 người dùng đồng thời",
                ctx,
                message_id=2,
            )
            wl_fact = next((f for f in facts if f["fact_type"] == "workload" and f["fact_key"] == "concurrent_users"), None)
            self.assertIsNotNone(wl_fact)
            self.assertEqual(int(wl_fact["numeric_value"]), 300)

            upsert_memory_facts("sid-mf-1", 0, facts)
            loaded = load_active_memory_facts("sid-mf-1", 0)
            self.assertTrue(any(f["fact_key"] == "concurrent_users" for f in loaded))

            # Fence at message_id=10 invalidates all facts from fence 0
            invalidate_memory_facts_before_fence("sid-mf-1", 10)
            self.assertEqual(load_active_memory_facts("sid-mf-1", 0), [])

    def test_verify_summary_catches_k10_3b_price_mismatch(self) -> None:
        catalog = [
            {"plan_name": "SSD Cloud VPS B", "price_vnd": 135_000},
            {"plan_name": "SSD Cloud VPS D", "price_vnd": 549_000},
        ]
        bad_summary = (
            "• Khách quan tâm Cloud VPS ngân sách 600k.\n"
            "• AI tư vấn gói SSD Cloud VPS B giá 549.000₫/tháng."
        )
        ok, violations, sanitized = verify_summary_against_grounded_facts(bad_summary, catalog_plans=catalog)
        self.assertFalse(ok)
        self.assertTrue(any("SSD Cloud VPS B" in v for v in violations))
        self.assertNotIn("549.000", sanitized)
        self.assertIn("ngân sách 600k", sanitized)

        good_summary = "• AI tư vấn gói SSD Cloud VPS D giá 549.000₫/tháng."
        ok2, violations2, _ = verify_summary_against_grounded_facts(good_summary, catalog_plans=catalog)
        self.assertTrue(ok2)
        self.assertEqual(violations2, [])

    def test_truncate_on_boundary_never_cuts_mid_number_or_word(self) -> None:
        text = (
            "Khách hỏi gói Cloud VPS chạy WordPress 300 người dùng. "
            "Khách: Khuyến mãi khi đăng ký 12 tháng là gì? "
            "AI trả lời tặng thêm 0.5GB RAM cho gói A và B."
        )
        cut = truncate_on_boundary(text, 88)
        self.assertFalse(cut.endswith("1"))
        self.assertTrue(cut.endswith(".") or cut.endswith("?"))


if __name__ == "__main__":
    unittest.main()

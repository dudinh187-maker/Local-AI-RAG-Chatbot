from __future__ import annotations

import unittest

from backend.core.context_manager import (
    ContextManager,
    CustomerContext,
    clear_slot,
    extract_all_services,
    is_natural_reset_request,
    resolve_pending_option_reply,
)
from backend.nlp.entity_extractor import UNKNOWN_VALUE, extract_entities
from backend.nlp.intent_classifier import classify_intent
from backend.services.sql_service import parse_vietnamese_budget
from backend.tests import patched_postgres


class TestCTX05SlotsStateCoref(unittest.TestCase):
    def test_cloud_storage_and_cloud_backup_detected(self) -> None:
        self.assertIn("Cloud Storage", extract_all_services("Tôi muốn hỏi dịch vụ Cloud Storage"))
        self.assertIn("Cloud Backup", extract_all_services("Bên mình có gói Cloud Backup không?"))
        self.assertEqual(extract_entities("Cần mua Cloud Storage").service_interest, "Cloud Storage")
        self.assertEqual(extract_entities("Cần thuê Cloud Backup").service_interest, "Cloud Backup")

    def test_budget_1_trieu_5_and_non_budget_guard(self) -> None:
        self.assertEqual(parse_vietnamese_budget("Ngân sách 1 triệu 5 mỗi tháng"), 1_500_000)
        self.assertEqual(extract_entities("Ngân sách 1 triệu 5").budget, "1 trieu 5")

        with patched_postgres():
            cm = ContextManager()
            ctx = cm.load_context("ctx05-nonbudget")
            m1 = "Tôi cần Cloud VPS ngân sách 600k"
            ctx = cm.update_context_from_turn(ctx, m1, extract_entities(m1), classify_intent(m1))
            self.assertEqual(ctx.budget_vnd, 600_000)

            m2 = "VPS đang lỗi làm tôi mất 500k tiền quảng cáo rồi!"
            ctx = cm.update_context_from_turn(ctx, m2, extract_entities(m2), classify_intent(m2))
            self.assertEqual(ctx.budget_vnd, 600_000)

    def test_bare_number_not_hijacked_when_pending_options_empty(self) -> None:
        ctx = CustomerContext(
            session_id="sid-opt",
            session_token="tok-opt",
            active_service="Cloud VPS",
            last_mentioned_plans=["SSD Cloud VPS A", "SSD Cloud VPS B", "SSD Cloud VPS C"],
            pending_options=[],
        )
        self.assertIsNone(resolve_pending_option_reply("3", ctx))
        self.assertIsNotNone(resolve_pending_option_reply("gói 2", ctx))

    def test_single_plan_yes_no_does_not_reject_plan(self) -> None:
        with patched_postgres():
            cm = ContextManager()
            ctx = cm.load_context("ctx05-yesno")
            ctx.active_service = "Cloud VPS"
            cm.update_assistant_turn_context(
                ctx,
                "Gói SSD Cloud VPS D giá 549.000 ₫/tháng. Bạn có muốn đăng ký không?",
                sql_plans=[{"plan_name": "SSD Cloud VPS D", "price_vnd": 549_000}],
            )
            self.assertEqual(ctx.pending_question_type, "yes_no_offer")
            m_no = "không"
            ctx = cm.update_context_from_turn(ctx, m_no, extract_entities(m_no), classify_intent(m_no))
            self.assertNotIn("SSD Cloud VPS D", ctx.rejected_plans)

    def test_k2_t8_negative_thanks_and_clear_slot_and_natural_reset(self) -> None:
        ctx = CustomerContext(
            session_id="sid-neg",
            session_token="tok-neg",
            active_service="Cloud VPS",
            budget_text="500k",
            budget_vnd=500_000,
            pending_question_type="yes_no_offer",
        )
        res = resolve_pending_option_reply("không cần nữa cảm ơn bạn", ctx)
        self.assertIsNotNone(res)
        self.assertEqual(res["type"], "reject_pending")

        clear_slot(ctx, "budget")
        self.assertEqual(ctx.budget_text, UNKNOWN_VALUE)
        self.assertIsNone(ctx.budget_vnd)

        self.assertTrue(is_natural_reset_request("bắt đầu lại"))
        self.assertTrue(is_natural_reset_request("chủ đề mới"))
        self.assertFalse(is_natural_reset_request("tôi muốn thuê Cloud VPS"))

        with patched_postgres():
            cm = ContextManager()
            c = cm.load_context("ctx05-reset")
            m1 = "Tôi cần Cloud VPS ngân sách 500k"
            c = cm.update_context_from_turn(c, m1, extract_entities(m1), classify_intent(m1))
            self.assertEqual(c.active_service, "Cloud VPS")
            c2 = cm.update_context_from_turn(c, "bắt đầu lại", extract_entities("bắt đầu lại"), classify_intent("bắt đầu lại"))
            self.assertTrue(c2.fence_triggered_this_turn)
            self.assertEqual(c2.active_service, UNKNOWN_VALUE)


if __name__ == "__main__":
    unittest.main()

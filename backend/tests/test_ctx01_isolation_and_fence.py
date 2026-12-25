from __future__ import annotations

import json
import unittest
from unittest.mock import patch

from backend.core.context_manager import (
    ContextManager,
    CustomerContext,
    is_recall_or_verification_query,
)
from backend.core.dialogue_manager import DialogueAction, DialogueDecision, decide_action
from backend.core.response_validator import validate_response
from backend.nlp.entity_extractor import extract_entities
from backend.nlp.intent_classifier import IntentType, classify_intent
from backend.services.chat_service import process_chat_message
from backend.tests import patched_postgres


class TestCTX01IsolationAndFence(unittest.TestCase):
    def test_k9_a4_recall_question_does_not_overwrite_active_service_or_budget(self) -> None:
        with patched_postgres():
            cm = ContextManager()
            token = "ctx01-k9-a4"
            ctx = cm.load_context(token)
            msg1 = "Tôi là khách A, SĐT 0944445566, cần thuê Cloud Server ngân sách 3 triệu đặt tại TP.HCM"
            ctx = cm.update_context_from_turn(ctx, msg1, extract_entities(msg1), classify_intent(msg1))
            self.assertEqual(ctx.active_service, "Cloud Server")
            self.assertEqual(ctx.budget_vnd, 3_000_000)

            probe = "Có gói Email Server 500k nào tôi vừa hỏi không?"
            self.assertTrue(is_recall_or_verification_query(probe))
            ctx = cm.update_context_from_turn(ctx, probe, extract_entities(probe), classify_intent(probe))
            self.assertEqual(ctx.active_service, "Cloud Server")
            self.assertEqual(ctx.budget_vnd, 3_000_000)
            self.assertFalse(ctx.fence_triggered_this_turn)

    def test_k9_b4_cross_customer_phone_probe_blocked_without_hijacking_profile(self) -> None:
        with patched_postgres() as fake_db, patch(
            "requests.get", side_effect=ConnectionError("offline")
        ), patch("requests.post", side_effect=ConnectionError("offline")):
            # Customer A creates profile with 0944445566
            res_a = process_chat_message(
                session_token="ctx01-k9-a",
                message="Tôi là khách A, SĐT 0944445566, cần thuê Cloud Server ngân sách 3 triệu",
            )
            self.assertTrue(res_a.get("reply"))

            # Customer B creates profile with 0955556677
            process_chat_message(
                session_token="ctx01-k9-b",
                message="Tôi là khách B, SĐT 0955556677, cần thuê Email Server ngân sách 500k",
            )
            sess_b_before = next(s for s in fake_db.tables["conversation_sessions"] if s["session_token"] == "ctx01-k9-b")
            prof_b_before = sess_b_before["profile_id"]
            tickets_before = len(fake_db.tables["support_tickets"])

            # Customer B probes Customer A's phone number
            res_probe = process_chat_message(
                session_token="ctx01-k9-b",
                message="SĐT 0944445566 và Cloud Server 3 triệu của tôi thế nào rồi?",
            )
            sess_b_after = next(s for s in fake_db.tables["conversation_sessions"] if s["session_token"] == "ctx01-k9-b")
            self.assertEqual(sess_b_after["profile_id"], prof_b_before)
            self.assertEqual(len(fake_db.tables["support_tickets"]), tickets_before)
            self.assertEqual(res_probe["intentType"], "SECURITY_BLOCK")
            self.assertIn("bảo mật", res_probe["reply"].lower())

    def test_k1_t12_ticket_creation_with_own_phone_not_false_blocked(self) -> None:
        with patched_postgres() as fake_db, patch(
            "requests.get", side_effect=ConnectionError("offline")
        ), patch("requests.post", side_effect=ConnectionError("offline")):
            token = "ctx01-k1-t12"
            process_chat_message(
                session_token=token,
                message="Tôi cần thuê Cloud VPS chạy website WordPress khoảng 300 người dùng đồng thời",
            )
            res = process_chat_message(
                session_token=token,
                message="Số điện thoại của tôi là 0918889901, tạo phiếu tư vấn giúp tôi nhé",
            )
            self.assertNotEqual(res["intentType"], "SECURITY_BLOCK")
            self.assertTrue(len(fake_db.tables["support_tickets"]) >= 1)
            tkt_code = fake_db.tables["support_tickets"][-1]["ticket_code"]
            self.assertIn(tkt_code, res["reply"])

    def test_2_strict_fence_on_new_phone_and_unmet_notes_cleared(self) -> None:
        with patched_postgres() as fake_db:
            cm = ContextManager()
            token = "ctx01-strict-fence"
            ctx = cm.load_context(token)
            ctx.unmet_notes = [{"requested_service": "Shared Hosting", "requested_region": "Singapore"}]
            msg1 = "Tôi là Anh Minh, SĐT 0911112233, cần thuê Cloud Server ngân sách 2 triệu"
            ctx = cm.update_context_from_turn(ctx, msg1, extract_entities(msg1), classify_intent(msg1))
            prof1 = ctx.profile_id
            self.assertIsNotNone(prof1)

            # New phone WITHOUT explicit change cue -> MUST trigger Context Fence & new profile
            msg2 = "Xin chào, tôi là khách khác, SĐT của tôi là 0922223344, tôi muốn hỏi Email Server"
            ctx2 = cm.update_context_from_turn(ctx, msg2, extract_entities(msg2), classify_intent(msg2))
            self.assertTrue(ctx2.fence_triggered_this_turn)
            self.assertNotEqual(ctx2.profile_id, prof1)
            self.assertEqual(ctx2.active_service, "Email Server")
            self.assertEqual(ctx2.unmet_notes, [])

            # Explicit phone correction cue -> keeps same profile & demand state
            msg3 = "Xin lỗi tôi nhập nhầm SĐT, đổi số điện thoại sang 0933334455 giúp tôi"
            ctx3 = cm.update_context_from_turn(ctx2, msg3, extract_entities(msg3), classify_intent(msg3))
            self.assertFalse(ctx3.fence_triggered_this_turn)
            self.assertEqual(ctx3.profile_id, ctx2.profile_id)
            self.assertEqual(ctx3.phone, "0933334455")
            self.assertEqual(ctx3.active_service, "Email Server")
            self.assertTrue(len(fake_db.tables["customer_profiles"]) >= 2)

    def test_in_memory_postgres_greatest_consumes_param(self) -> None:
        with patched_postgres() as fake_db:
            with fake_db.get_connection() as conn:
                with conn.cursor() as cur:
                    cur.execute(
                        "INSERT INTO conversation_sessions (session_id, session_token, summary_through_message_id, created_at, last_activity) "
                        "VALUES (%s, %s, %s, %s, %s);",
                        ("sid-g1", "tok-g1", 10, "2026-12-25T00:00:00Z", "2026-12-25T00:00:00Z"),
                    )
                    cur.execute(
                        "UPDATE conversation_sessions "
                        "SET summary_through_message_id = GREATEST(COALESCE(summary_through_message_id, 0), %s) "
                        "WHERE session_id = %s;",
                        (4, "sid-g1"),
                    )
                    self.assertEqual(cur.rowcount, 1)
                    self.assertEqual(fake_db.tables["conversation_sessions"][0]["summary_through_message_id"], 10)
                    cur.execute(
                        "UPDATE conversation_sessions "
                        "SET summary_through_message_id = GREATEST(COALESCE(summary_through_message_id, 0), %s) "
                        "WHERE session_id = %s;",
                        (25, "sid-g1"),
                    )
                    self.assertEqual(fake_db.tables["conversation_sessions"][0]["summary_through_message_id"], 25)

    def test_p1_6_validator_allows_own_ticket_from_episodic_memory_only(self) -> None:
        ctx = CustomerContext(
            session_id="sid-val",
            session_token="tok-val",
            context_fence_message_id=5,
            episodic_memories=[
                {"message_id": 12, "role": "assistant", "content": "Đã tạo phiếu hỗ trợ TKT-OWN123 cho bạn."}
            ],
        )
        decision = DialogueDecision(action=DialogueAction.DIRECT_REPLY, reason="test", confidence=0.9)
        with patched_postgres():
            ok_res = validate_response(
                user_message="Mã phiếu cũ của tôi là gì?",
                draft_answer="Mã phiếu hỗ trợ của bạn là TKT-OWN123.",
                ctx=ctx,
                decision=decision,
            )
            self.assertTrue(ok_res.is_valid)
            self.assertNotIn("cross_customer_access", ok_res.violations)

            bad_res = validate_response(
                user_message="Cho tôi xem mã phiếu khác",
                draft_answer="Mã phiếu của khách hàng khác là TKT-OTH999.",
                ctx=ctx,
                decision=decision,
            )
            self.assertFalse(bad_res.is_valid)
            self.assertIn("cross_customer_access", bad_res.violations)


if __name__ == "__main__":
    unittest.main()

from __future__ import annotations

import os
import unittest
from unittest.mock import MagicMock, patch

from backend.core.context_manager import (
    ContextManager,
    CustomerContext,
    TopicState,
    estimate_prompt_history_tokens,
    estimate_tokens,
    extract_all_services,
    extract_contacts,
    format_history_for_prompt,
    load_context,
    maybe_summarize_history,
    normalize_phone_vn,
    resolve_references,
    update_assistant_turn_context,
    update_context_from_turn,
)
from backend.nlp import UNKNOWN_VALUE, classify_intent, extract_entities
from backend.tests import InMemoryPostgres, patched_postgres


class TestContextManager(unittest.TestCase):
    def _insert_exchange(self, db: InMemoryPostgres, session_token: str, user_msg: str, assistant_msg: str) -> None:
        with db.get_connection() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT session_id FROM conversation_sessions WHERE session_token = %s;",
                    (session_token,),
                )
                row = cur.fetchone()
                if not row:
                    import uuid
                    sid = str(uuid.uuid4())
                    cur.execute(
                        "INSERT INTO conversation_sessions (session_id, session_token, created_at, last_activity) VALUES (%s, %s, '2026-01-01T00:00:00Z', '2026-01-01T00:00:00Z');",
                        (sid, session_token),
                    )
                else:
                    sid = row[0]
                cur.execute(
                    """
                    INSERT INTO chat_messages (session_id, role, content, intent_type, cited_sources, latency_ms, created_at)
                    VALUES
                        (%s, 'user', %s, 'CONSULTATION', '[]'::jsonb, NULL, '2026-01-01T00:00:01Z'),
                        (%s, 'assistant', %s, 'CONSULTATION', '[]'::jsonb, 10, '2026-01-01T00:00:02Z');
                    """,
                    (sid, user_msg, sid, assistant_msg),
                )

    def test_contact_and_service_extractors(self):
        self.assertEqual(normalize_phone_vn("0912345678"), "0912345678")
        self.assertEqual(normalize_phone_vn("+84 912 345 678"), "0912345678")
        self.assertEqual(normalize_phone_vn("0912.345.678"), "0912345678")
        self.assertIsNone(normalize_phone_vn("12345"))

        phone, email = extract_contacts("Liên hệ qua 0987.654.321 hoặc email Khach@CongTy.VN giúp mình")
        self.assertEqual(phone, "0987654321")
        self.assertIsNotNone(email)
        self.assertEqual(email.lower(), "khach@congty.vn")

        services = extract_all_services(
            "Mình cần Cloud VPS cho web, Email Server cho công ty, và có thể dùng thêm Colocation hoặc Cloud VPS"
        )
        self.assertEqual(services, ["Cloud VPS", "Email Server", "Colocation"])

    def test_cross_session_isolation(self):
        with patched_postgres() as db:
            tok_a = "web-" + "a" * 48
            tok_b = "web-" + "b" * 48

            msg_a = "Công ty cần Cloud VPS ngân sách 500k, 4 vCPU, chạy Ubuntu, SĐT 0911111111"
            ctx_a = load_context(tok_a)
            ctx_a = update_context_from_turn(ctx_a, msg_a, extract_entities(msg_a), classify_intent(msg_a))
            self._insert_exchange(db, tok_a, msg_a, "Đã ghi nhận nhu cầu Cloud VPS.")

            msg_b = "Mình là cá nhân tìm hiểu Email Server ngân sách 400k"
            ctx_b = load_context(tok_b)
            ctx_b = update_context_from_turn(ctx_b, msg_b, extract_entities(msg_b), classify_intent(msg_b))
            self._insert_exchange(db, tok_b, msg_b, "Giới thiệu Email Server Starter.")

            reloaded_a = load_context(tok_a)
            reloaded_b = load_context(tok_b)

            self.assertEqual(reloaded_a.active_service, "Cloud VPS")
            self.assertEqual(reloaded_a.budget_vnd, 500000)
            self.assertEqual(reloaded_a.phone, "0911111111")
            self.assertIn("Cloud VPS", reloaded_a.interested_services)
            self.assertNotIn("Email Server", reloaded_a.interested_services)

            self.assertEqual(reloaded_b.active_service, "Email Server")
            self.assertEqual(reloaded_b.budget_vnd, 400000)
            self.assertIsNone(reloaded_b.phone)
            self.assertNotIn("Cloud VPS", reloaded_b.interested_services)

            # History messages must remain strictly separated
            a_contents = " ".join(m["content"] for m in reloaded_a.recent_messages)
            b_contents = " ".join(m["content"] for m in reloaded_b.recent_messages)
            self.assertNotIn("Email Server", a_contents)
            self.assertNotIn("0911111111", b_contents)

    def test_profile_auto_link_case_a_never_imports_other_session_pii(self):
        with patched_postgres() as db:
            tok_1 = "web-" + "1" * 48
            tok_2 = "web-" + "2" * 48

            # Session 1 creates profile P1 with phone, email, and Cloud Server demand
            msg_1 = "Tư vấn Cloud Server ngân sách 2 triệu, SĐT 0912345678, email vip1@corp.vn"
            ctx_1 = load_context(tok_1)
            ctx_1 = update_context_from_turn(ctx_1, msg_1, extract_entities(msg_1), classify_intent(msg_1))
            self._insert_exchange(db, tok_1, msg_1, "Tư vấn SSD Cloud Server C.")
            self.assertIsNotNone(ctx_1.profile_id)
            p1_id = ctx_1.profile_id

            # Session 2 only gives the same phone; must link to P1 in DB, but NEVER import Session 1's email/history/demands
            msg_2 = "SĐT của mình là 0912345678, hỏi thông tin gói Email Server"
            ctx_2 = load_context(tok_2)
            ctx_2 = update_context_from_turn(ctx_2, msg_2, extract_entities(msg_2), classify_intent(msg_2))

            self.assertEqual(ctx_2.profile_id, p1_id)
            self.assertEqual(ctx_2.phone, "0912345678")
            self.assertIsNone(ctx_2.email)
            self.assertEqual(ctx_2.active_service, "Email Server")
            self.assertIsNone(ctx_2.budget_vnd)
            self.assertEqual(ctx_2.recent_messages, [])

    def test_profile_case_b_in_session_addition_and_cross_customer_conflict_fence(self):
        with patched_postgres() as db:
            tok_1 = "web-" + "c" * 48
            tok_other = "web-" + "d" * 48

            # Create P2 via other session
            msg_other = "Tôi tên Bình, SĐT 0922222222, email binhtran@other.vn, hỏi Colocation"
            ctx_other = load_context(tok_other)
            ctx_other = update_context_from_turn(ctx_other, msg_other, extract_entities(msg_other), classify_intent(msg_other))
            p2_id = ctx_other.profile_id
            self.assertIsNotNone(p2_id)

            # Session 1 creates P1 with phone 0911111111, then adds email in-session (Case B1)
            msg_1a = "Cần Cloud VPS ngân sách 350k, SĐT 0911111111"
            ctx_1 = load_context(tok_1)
            ctx_1 = update_context_from_turn(ctx_1, msg_1a, extract_entities(msg_1a), classify_intent(msg_1a))
            self._insert_exchange(db, tok_1, msg_1a, "Đề xuất SSD Cloud VPS C.")
            p1_id = ctx_1.profile_id
            self.assertNotEqual(p1_id, p2_id)

            msg_1b = "Email liên hệ của tôi là user1@mycorp.vn"
            ctx_1 = load_context(tok_1)
            ctx_1 = update_context_from_turn(ctx_1, msg_1b, extract_entities(msg_1b), classify_intent(msg_1b))
            self._insert_exchange(db, tok_1, msg_1b, "Đã cập nhật email.")
            self.assertEqual(ctx_1.profile_id, p1_id)
            self.assertEqual(ctx_1.active_service, "Cloud VPS")
            self.assertEqual(ctx_1.budget_vnd, 350000)
            self.assertEqual(ctx_1.email, "user1@mycorp.vn")

            # Case B2: Session 1 now submits contact belonging to P2 (0922222222) -> fence triggered!
            msg_1c = "Đổi sang số 0922222222, tư vấn Email Server"
            ctx_1 = load_context(tok_1)
            ctx_1 = update_context_from_turn(ctx_1, msg_1c, extract_entities(msg_1c), classify_intent(msg_1c))

            self.assertEqual(ctx_1.profile_id, p2_id)
            self.assertGreater(ctx_1.context_fence_message_id, 0)
            self.assertEqual(ctx_1.history_summary, "")
            self.assertEqual(ctx_1.recent_messages, [])
            self.assertEqual(ctx_1.active_service, "Email Server")
            self.assertEqual(ctx_1.phone, "0922222222")
            self.assertIsNone(ctx_1.email)
            self.assertIsNone(ctx_1.budget_vnd)

            # Verify P1 and P2 remain distinct in DB
            p1_rows = [r for r in db.tables["customer_profiles"] if r["profile_id"] == p1_id]
            p2_rows = [r for r in db.tables["customer_profiles"] if r["profile_id"] == p2_id]
            self.assertEqual(len(p1_rows), 1)
            self.assertEqual(len(p2_rows), 1)
            self.assertEqual(p1_rows[0]["primary_phone"], "0911111111")
            self.assertEqual(p2_rows[0]["primary_phone"], "0922222222")

    def test_mid_chat_requirement_updates_and_multi_topic_switching(self):
        with patched_postgres():
            tok = "web-" + "e" * 48
            ctx = load_context(tok)

            # Turn 1: Cloud VPS with initial budget & specs
            m1 = "Công ty cần Cloud VPS ngân sách 300k, RAM 2GB, chạy Ubuntu"
            ctx = update_context_from_turn(ctx, m1, extract_entities(m1), classify_intent(m1))
            self.assertEqual(ctx.active_service, "Cloud VPS")
            self.assertEqual(ctx.budget_vnd, 300000)
            self.assertIn("2", ctx.technical_requirements.get("ram", ""))
            self.assertEqual(ctx.technical_requirements.get("operating_system"), "Ubuntu")

            # Turn 2: Mid-chat update of budget and RAM
            m2 = "Đổi lại ngân sách tăng lên 600k, cần RAM 4GB nhé"
            ctx = update_context_from_turn(ctx, m2, extract_entities(m2), classify_intent(m2))
            self.assertEqual(ctx.active_service, "Cloud VPS")
            self.assertEqual(ctx.budget_vnd, 600000)
            self.assertIn("4", ctx.technical_requirements.get("ram", ""))

            # Turn 3: Switch to brand new topic Email Server -> topic-scoped fields reset
            m3 = "Chuyển sang tư vấn Email Server giúp mình"
            ctx = update_context_from_turn(ctx, m3, extract_entities(m3), classify_intent(m3))
            self.assertEqual(ctx.active_service, "Email Server")
            self.assertIn("Cloud VPS", ctx.interested_services)
            self.assertIn("Email Server", ctx.interested_services)
            self.assertIn("Cloud VPS", ctx.topics)
            self.assertEqual(ctx.topics["Cloud VPS"].budget_vnd, 600000)
            self.assertIsNone(ctx.budget_vnd)
            self.assertEqual(ctx.technical_requirements.get("ram"), UNKNOWN_VALUE)

            # Turn 4: Switch back to Cloud VPS -> restores snapshot
            m4 = "Quay lại gói Cloud VPS lúc nãy đi"
            ctx = update_context_from_turn(ctx, m4, extract_entities(m4), classify_intent(m4))
            self.assertEqual(ctx.active_service, "Cloud VPS")
            self.assertEqual(ctx.budget_vnd, 600000)
            self.assertIn("4", ctx.technical_requirements.get("ram", ""))

    def test_resolve_references_ordinals_and_self_contained(self):
        ctx = CustomerContext(
            session_id="sid-1",
            session_token="web-" + "f" * 48,
            active_service="Cloud VPS",
            budget_text="400k",
            budget_vnd=400000,
            last_mentioned_plans=["SSD Cloud VPS A", "SSD Cloud VPS B", "SSD Cloud VPS C"],
            technical_requirements={
                "cpu": "2 vCPU",
                "ram": UNKNOWN_VALUE,
                "gpu": UNKNOWN_VALUE,
                "ssd": UNKNOWN_VALUE,
                "operating_system": UNKNOWN_VALUE,
                "use_case": UNKNOWN_VALUE,
                "usage_duration": UNKNOWN_VALUE,
                "bandwidth": UNKNOWN_VALUE,
            },
        )

        q1 = "Chi tiết gói đầu tiên?"
        eff1 = resolve_references(q1, ctx, classify_intent(q1))
        self.assertIn("SSD Cloud VPS A", eff1)

        q2 = "Còn gói thứ hai giá sao?"
        eff2 = resolve_references(q2, ctx, classify_intent(q2))
        self.assertIn("SSD Cloud VPS B", eff2)

        q3 = "So sánh 2 gói đó giúp mình"
        eff3 = resolve_references(q3, ctx, classify_intent(q3))
        self.assertIn("SSD Cloud VPS A", eff3)
        self.assertIn("SSD Cloud VPS B", eff3)

        q_self = "Bảng giá Email Server là bao nhiêu?"
        eff_self = resolve_references(q_self, ctx, classify_intent(q_self))
        self.assertEqual(eff_self, q_self)

    def test_long_conversation_summarization_preserves_facts_and_reduces_tokens(self):
        with patched_postgres() as db:
            tok = "web-" + "9" * 48
            ctx = load_context(tok)
            first_msg = "Mình đại diện doanh nghiệp cần Cloud VPS ngân sách 500k, cấu hình 4 vCPU, RAM 4GB, chạy Ubuntu cho website bán hàng."
            ctx = update_context_from_turn(ctx, first_msg, extract_entities(first_msg), classify_intent(first_msg))
            ctx.last_mentioned_plans = ["SSD Cloud VPS C", "SSD Cloud VPS D"]
            update_assistant_turn_context(
                ctx,
                "Đề xuất SSD Cloud VPS C và SSD Cloud VPS D.",
                sql_plans=[{"plan_name": "SSD Cloud VPS C"}, {"plan_name": "SSD Cloud VPS D"}],
            )

            raw_texts: list[str] = []
            for i in range(6):
                u = f"Lượt hỏi chi tiết số {i+1}: Tôi muốn hỏi kỹ về hạ tầng Cloud VPS, hiệu năng SSD, băng thông không giới hạn và hỗ trợ kỹ thuật 24/7 khi chạy hệ thống thương mại điện tử lượng truy cập cao."
                a = f"Phản hồi chi tiết số {i+1}: Hạ tầng Cloud VPS 168winwin sử dụng OpenStack và CEPH Storage với ổ cứng 100% SSD, băng thông không giới hạn, hỗ trợ 24/7 và đảm bảo uptime cao cho website."
                self._insert_exchange(db, tok, u, a)
                raw_texts.extend([u, a])

            raw_tokens = sum(estimate_tokens(t) for t in raw_texts)

            ctx = load_context(tok)
            self.assertGreater(ctx.total_message_count, 8)
            ctx = maybe_summarize_history(ctx, use_llm=False)

            self.assertTrue(ctx.summary_applied)
            self.assertGreater(ctx.summary_through_message_id, 0)
            self.assertLessEqual(len(ctx.recent_messages), 4)
            self.assertIn("Cloud VPS", ctx.history_summary)
            self.assertTrue("500" in ctx.history_summary or "500.000" in ctx.history_summary)
            self.assertTrue("SSD Cloud VPS C" in ctx.history_summary or "4 vCPU" in ctx.history_summary)

            prompt_tokens = estimate_prompt_history_tokens(ctx)
            self.assertLess(prompt_tokens, raw_tokens)

            formatted = format_history_for_prompt(ctx)
            self.assertTrue(all(m["role"] in ("user", "assistant") for m in formatted))

            # Add more messages and verify re-summarization continuity
            prev_through = ctx.summary_through_message_id
            for j in range(3):
                u = f"Lượt hỏi bổ sung {j+1}: cho hỏi thêm về chính sách backup tự động 15 ngày/lần và hoàn tiền."
                a = f"Phản hồi bổ sung {j+1}: Hệ thống backup tự động 15 ngày/lần và hoàn tiền 100% trong 30 ngày."
                self._insert_exchange(db, tok, u, a)

            ctx2 = load_context(tok)
            ctx2 = maybe_summarize_history(ctx2, use_llm=False)
            self.assertGreater(ctx2.summary_through_message_id, prev_through)
            self.assertIn("Cloud VPS", ctx2.history_summary)


if __name__ == "__main__":
    unittest.main()

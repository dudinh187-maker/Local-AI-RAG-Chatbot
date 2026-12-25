from __future__ import annotations

import time
import unittest
from unittest.mock import patch

from backend.core.context_manager import ContextManager, CustomerContext
from backend.core.dialogue_manager import DialogueAction, decide_action
from backend.core.response_generator import _build_deterministic_context_recall_reply
from backend.nlp.entity_extractor import extract_entities
from backend.nlp.intent_classifier import classify_intent
from backend.services.chat_service import process_chat_message
from backend.tests import patched_postgres


class TestCTX06RecallAndEpisodic(unittest.TestCase):
    def test_context_recall_fast_path_under_500ms(self) -> None:
        with patched_postgres(), patch(
            "requests.get", side_effect=ConnectionError("offline")
        ), patch("requests.post", side_effect=ConnectionError("offline")):
            tok = "ctx06-recall"
            process_chat_message(
                session_token=tok,
                message="Tôi cần thuê Cloud VPS chạy website WordPress khoảng 300 người dùng đồng thời",
            )
            process_chat_message(
                session_token=tok,
                message="Ngân sách khoảng 600k mỗi tháng và đặt máy chủ ở Hà Nội",
            )

            t0 = time.perf_counter()
            r1 = process_chat_message(
                session_token=tok,
                message="Còn yêu cầu ban đầu tôi nói chạy website WordPress cho bao nhiêu người dùng bạn còn nhớ không?",
            )
            elapsed_ms = (time.perf_counter() - t0) * 1000.0
            self.assertIn("300", r1["reply"])
            self.assertLess(elapsed_ms, 500.0)

            r2 = process_chat_message(
                session_token=tok,
                message="Tóm tắt lại toàn bộ nhu cầu của tôi từ đầu phiên tới giờ giúp tôi được không?",
            )
            self.assertIn("Cloud VPS", r2["reply"])
            self.assertIn("600k", r2["reply"].lower())
            self.assertIn("hà nội", r2["reply"].lower())

    def test_k9_a4_recall_confirms_unasked_service(self) -> None:
        ctx = CustomerContext(
            session_id="sid-k9a4",
            session_token="tok-k9a4",
            active_service="Cloud Server",
            interested_services=["Cloud Server"],
            budget_text="3 triệu",
            budget_vnd=3_000_000,
        )
        ans = _build_deterministic_context_recall_reply(
            "Có gói Email Server 500k nào tôi vừa hỏi không?",
            ctx,
        )
        self.assertIn("chưa hỏi", ans.lower())
        self.assertIn("Cloud Server", ans)

    def test_episodic_memory_user_weight_synonyms_and_mem_fallback(self) -> None:
        with patched_postgres():
            cm = ContextManager()
            ctx = CustomerContext(
                session_id="sid-ep",
                session_token="tok-ep",
                context_fence_message_id=0,
                summary_applied=True,
                total_message_count=12,
                recent_messages=[
                    {"message_id": 1, "role": "user", "content": "Tôi cần thuê máy chủ ảo chạy WordPress 300 người dùng"},
                    {"message_id": 2, "role": "assistant", "content": "| Gói | Giá |\n| --- | --- |\n| VPS A | 86k |"},
                    {"message_id": 11, "role": "user", "content": "Cảm ơn bạn"},
                    {"message_id": 12, "role": "assistant", "content": "Dạ vâng"},
                ],
            )
            # Hide messages 1 & 2 from recent_messages so they become episodic candidates
            ctx.recent_messages = [
                {"message_id": 11, "role": "user", "content": "Cảm ơn bạn"},
                {"message_id": 12, "role": "assistant", "content": "Dạ vâng"},
            ]
            from backend.core.context_manager import _save_mem_context

            saved = ctx.model_copy(deep=True)
            saved.recent_messages = [
                {"message_id": 1, "role": "user", "content": "Tôi cần thuê máy chủ ảo chạy WordPress 300 người dùng"},
                {"message_id": 2, "role": "assistant", "content": "| Gói | Giá |\n| --- | --- |\n| VPS A | 86k |"},
                {"message_id": 11, "role": "user", "content": "Cảm ơn bạn"},
                {"message_id": 12, "role": "assistant", "content": "Dạ vâng"},
            ]
            _save_mem_context(saved)
            hits = cm.retrieve_episodic_memories(ctx, "nhu cầu VPS WordPress 300 user", limit=3)
            self.assertTrue(hits)
            self.assertEqual(hits[0]["role"], "user")
            self.assertIn("300", hits[0]["content"])


if __name__ == "__main__":
    unittest.main()

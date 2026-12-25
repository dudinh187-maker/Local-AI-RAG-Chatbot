from __future__ import annotations

import json
import unittest
from unittest.mock import MagicMock, patch

from backend.services.chat_service import _flatten_summary_field, summarize_chat_session
from backend.tests import patched_postgres


class TestCTX07AdminSummary(unittest.TestCase):
    def test_flatten_summary_field_never_prints_raw_dict(self) -> None:
        out = _flatten_summary_field({"Dịch vụ": "Cloud VPS", "Ngân sách": "600k"}, bullet="• ")
        self.assertNotIn("{", out)
        self.assertIn("• Dịch vụ: Cloud VPS", out)
        self.assertIn("• Ngân sách: 600k", out)

    def test_admin_summary_respects_fence_and_db_cache_and_force(self) -> None:
        with patched_postgres() as fake_db:
            with fake_db.get_connection() as conn:
                with conn.cursor() as cur:
                    cur.execute(
                        "INSERT INTO conversation_sessions (session_id, session_token, context_state, summary_text, created_at, last_activity) "
                        "VALUES (%s, %s, %s::jsonb, %s, %s, %s);",
                        (
                            "sid-adm-1",
                            "tok-adm-1",
                            json.dumps({"context_fence_message_id": 2, "active_service": "Email Server"}),
                            "",
                            "2026-12-25T00:00:00Z",
                            "2026-12-25T00:00:00Z",
                        ),
                    )
                    cur.execute(
                        "INSERT INTO chat_messages (message_id, session_id, role, content, created_at) VALUES (%s, %s, %s, %s, %s);",
                        (1, "sid-adm-1", "user", "KHÁCH CŨ: Cloud Server 2 triệu SĐT 0911112233", "2026-12-25T00:00:01Z"),
                    )
                    cur.execute(
                        "INSERT INTO chat_messages (message_id, session_id, role, content, created_at) VALUES (%s, %s, %s, %s, %s);",
                        (3, "sid-adm-1", "user", "KHÁCH MỚI: Hỏi gói Email Server Mini", "2026-12-25T00:00:02Z"),
                    )

            llm_calls = []

            def fake_post(url, *args, **kwargs):
                llm_calls.append(kwargs.get("json", {}))
                resp = MagicMock(status_code=200)
                resp.raise_for_status = lambda: None
                resp.json = lambda: {
                    "message": {
                        "content": json.dumps({
                            "summary": "Khách hỏi gói Email Server Mini.",
                            "extractedInfo": {"Dịch vụ": "Email Server Mini"},
                            "nextActions": ["Gửi báo giá Email Server Mini"],
                        })
                    }
                }
                return resp

            with patch(
                "backend.services.chat_service.check_ollama_status",
                return_value={"available": True, "hasQwen": True},
            ), patch("requests.post", side_effect=fake_post):
                first = summarize_chat_session("tok-adm-1", force=False)
                self.assertIsNotNone(first)
                self.assertFalse(first["cached"])
                self.assertNotIn("{", first["extractedInfo"])
                self.assertEqual(len(llm_calls), 1)
                prompt_text = json.dumps(llm_calls[0], ensure_ascii=False)
                self.assertNotIn("0911112233", prompt_text)
                self.assertNotIn("KHÁCH CŨ", prompt_text)

                # Second call without new messages -> DB cache hit, NO extra LLM call
                second = summarize_chat_session("tok-adm-1", force=False)
                self.assertTrue(second["cached"])
                self.assertEqual(len(llm_calls), 1)

                # force=True -> regenerates
                third = summarize_chat_session("tok-adm-1", force=True)
                self.assertFalse(third["cached"])
                self.assertEqual(len(llm_calls), 2)


if __name__ == "__main__":
    unittest.main()

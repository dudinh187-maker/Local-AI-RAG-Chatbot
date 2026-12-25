from __future__ import annotations

import json
import os
import unittest
from unittest.mock import MagicMock, patch

import backend.services.chat_service as chat_service
from backend.core.context_manager import CustomerContext, estimate_tokens
from backend.core.dialogue_manager import decide_action
from backend.core.response_generator import build_system_prompt, get_hardware_profile_config
from backend.nlp import classify_intent, extract_entities
from backend.tests import patched_postgres


class TestOpt07ProfilesPromptAndStreaming(unittest.TestCase):
    def test_hardware_profiles_and_unset_default_preserved(self):
        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop("HARDWARE_PROFILE", None)
            cfg = get_hardware_profile_config()
            self.assertEqual(cfg["num_predict"], 640)
            self.assertEqual(cfg["num_ctx"], 4096)

        with patch.dict(os.environ, {"HARDWARE_PROFILE": "laptop_4gb"}, clear=False):
            cfg = get_hardware_profile_config()
            self.assertEqual(cfg["generation_model"], "qwen2.5:3b")
            self.assertEqual(cfg["embedding_num_gpu"], 0)
            self.assertFalse(cfg["nlu_llm_fallback"])

        with patch.dict(os.environ, {"HARDWARE_PROFILE": "pc_8gb"}, clear=False):
            cfg = get_hardware_profile_config()
            self.assertEqual(cfg["generation_model"], "qwen2.5:7b")
            self.assertEqual(cfg["embedding_num_gpu"], -1)
            self.assertTrue(cfg["nlu_llm_fallback"])

    def test_compressed_prompt_omits_unknown_fields_and_stays_compact(self):
        ctx = CustomerContext(session_id="s1", session_token="tok-1")
        q = "Dịch vụ Email Server hỗ trợ SPF DKIM không?"
        with patched_postgres():
            intent = classify_intent(q)
            entities = extract_entities(q)
            decision = decide_action(q, ctx, intent, entities)
            prompt = build_system_prompt(ctx, intent, entities, decision)
        self.assertNotIn("chưa xác định", prompt.lower())
        # Baseline before OPT-07 averaged ~708 tokens; compressed prompt should be significantly smaller (< 450)
        self.assertLess(estimate_tokens(prompt), 450)

    def test_hybrid_safe_streaming_buffers_high_risk_and_emits_replace_on_normal_turn(self):
        # 1. High-risk pricing/policy turn MUST NOT leak unvalidated tokens before `done`
        def fake_get(url, *args, **kwargs):
            resp = MagicMock(status_code=200)
            resp.raise_for_status = lambda: None
            resp.json = lambda: {"models": [{"name": "qwen2.5:3b"}, {"name": "bge-m3:latest"}]}
            return resp

        def fake_stream_post_high_risk(url, *args, **kwargs):
            resp = MagicMock(status_code=200)
            resp.raise_for_status = lambda: None
            if "/api/embed" in url:
                resp.json = lambda: {"embeddings": [[0.01] * 1024]}
            else:
                # Hallucinated ungrounded price (supports both buffered non-stream and stream)
                payload = kwargs.get("json") or {}
                if payload.get("stream"):
                    lines = [
                        json.dumps({"message": {"content": "Giá khuyến mãi đặc biệt chỉ 12.345đ/tháng."}, "done": False}),
                        json.dumps({"message": {"content": ""}, "done": True, "prompt_eval_count": 50, "eval_count": 10, "eval_duration": 500_000_000}),
                    ]
                    resp.iter_lines = lambda decode_unicode=True: iter(lines)
                    resp.close = lambda: None
                else:
                    resp.json = lambda: {
                        "message": {"content": "Giá khuyến mãi đặc biệt chỉ 12.345đ/tháng."},
                        "prompt_eval_count": 50,
                        "eval_count": 10,
                        "eval_duration": 500_000_000,
                    }
            return resp

        from backend.tests import InMemoryPostgres

        fake_db = InMemoryPostgres()
        fake_db.tables["rag_documents"].append(
            {
                "document_id": 1,
                "file_name": "promotion.md",
                "status": "approved",
                "uploaded_at": "2026-12-25T00:00:00+00:00",
            }
        )
        fake_db.tables["rag_chunks"].append(
            {
                "chunk_id": 1,
                "document_id": 1,
                "chunk_index": 1,
                "source_page": 1,
                "chunk_content": "Chính sách hoàn tiền và khuyến mãi Cloud Server theo quy định của 168winwin.",
                "search_text_norm": "chinh sach hoan tien va khuyen mai cloud server theo quy dinh cua 168winwin",
                "embedding_json": [0.01] * 1024,
            }
        )

        with (
            patched_postgres(fake_db),
            patch("requests.get", side_effect=fake_get),
            patch("requests.post", side_effect=fake_stream_post_high_risk),
        ):
            events = list(
                chat_service.process_chat_message_stream(
                    "stream-hr-1",
                    "Chính sách hoàn tiền và khuyến mãi Cloud Server thế nào?",
                )
            )
            ev_names = [e["event"] for e in events]
            self.assertNotIn("token", ev_names)
            self.assertEqual(ev_names[-1], "done")
            self.assertTrue(events[-1]["data"]["validation"]["replaced"])
            self.assertNotIn("12.345", events[-1]["data"]["reply"])

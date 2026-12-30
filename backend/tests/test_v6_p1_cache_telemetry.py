from __future__ import annotations

import html
import itertools
import json
import os
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from backend.core.dialogue_manager import DialogueAction, DialogueDecision
from backend.core.response_validator import ValidationResult
from backend.nlp import IntentResult, IntentType
from backend.rag import retriever
from backend.services import ai_observability_service as observability
from backend.services import chat_service as chat
from backend.tests import PROJECT_ROOT, patched_postgres


class TestChatCacheTelemetry(unittest.TestCase):
    message = "Tư vấn Cloud VPS cho website"

    def setUp(self):
        self.enterContext(patch.dict(os.environ, {
            "CHAT_ENGINE_VERSION": "v1",
            "GENERATION_MODEL": "qwen2.5:3b",
            "ACTIVE_MODEL_MODE": "base",
            "NLU_LLM_FALLBACK_ENABLED": "0",
        }))
        self.enterContext(patch("requests.get", side_effect=AssertionError("Unexpected GET")))
        post = self.enterContext(patch("requests.post", side_effect=AssertionError("Unexpected POST")))
        post.__module__ = "requests.api"  # Enable the production response cache.
        self.enterContext(patch.object(chat, "get_cached_ollama_tags", return_value=["qwen2.5:3b"]))
        self.intent = IntentResult(
            primary_intent=IntentType.CONSULTATION, primary_intent_label="Tư vấn", confidence=1.0,
        )
        self.decision = DialogueDecision(
            action=DialogueAction.CONSULT_SERVICE, reason="test", confidence=1.0,
        )
        self.output = SimpleNamespace(
            answer="Bản nháp", used_model="qwen2.5:3b", requested_model="qwen2.5:3b",
            model_mode="base", fallback_used=False, model_warning=None, generation_method="ollama",
            prompt_tokens=10, completion_tokens=5, tokens_per_sec=20.0, error_message=None,
            ttfb_ms=37, gen_ms=95,
        )
        self.validation = ValidationResult(is_valid=True, final_answer="Đã kiểm tra")
        self.enterContext(patch.object(chat, "classify_intent", return_value=self.intent))
        self.enterContext(patch.object(chat, "decide_action", return_value=self.decision))
        self.enterContext(patch.object(chat, "validate_response", return_value=self.validation))
        self.generate = self.enterContext(patch.object(chat, "generate_contextual_response", return_value=self.output))
        self.contract = self.enterContext(patch.object(chat, "try_query_customer_contract_sql", return_value={}))
        self.enterContext(patch.object(chat, "try_query_service_plans_sql", return_value={
            "matched": True, "plans": [{"plan_name": "Cloud VPS A", "service_category": "Cloud VPS"}],
        }))

    def test_only_safe_responses_reused_across_fresh_sessions(self):
        for method, violation, replaced, security, reuse in (
            ("ollama", False, False, False, True),
            ("deterministic_fallback", False, False, False, False),
            ("controlled_error", False, False, False, False),
            ("ollama", True, False, False, False),
            ("ollama", False, True, False, False),
            ("deterministic", True, True, True, True),
            ("deterministic_fallback", True, True, True, False),
        ):
            with self.subTest(method=method, violation=violation, replaced=replaced, security=security), patched_postgres():
                self.generate.reset_mock()
                self.output.generation_method = method
                self.validation.violations = ["policy"] if violation else []
                self.validation.replaced = replaced
                self.decision.rejection_reason = "prompt_injection" if security else None
                self.decision.action = DialogueAction.REJECT_INVALID if security else DialogueAction.CONSULT_SERVICE
                chat.process_chat_message("first", self.message)
                second = chat.process_chat_message("second", self.message)
                self.assertEqual(second["generationMethod"], "cache" if reuse else method)
                self.assertEqual(self.generate.call_count, 1 if reuse else 2)
                self.assertIsNone(second["phaseTimings"]["llm_ttfb_ms"])

    def test_non_stream_sql_and_queue_precision_in_response_and_log(self):
        self.decision.needs_sql = True
        self.output.queue_wait_ms = 2.346
        with patched_postgres() as db, patch.object(chat, "time") as clock:
            clock.perf_counter.side_effect = itertools.count(0.0, 0.001236)
            result = chat.process_chat_message("timing", self.message)
            timings = result["phaseTimings"]
            self.assertIsInstance(timings["sql_ms"], float)
            self.assertEqual(timings["sql_ms"], 1.24)
            self.assertEqual(timings["queue_wait_ms"], 2.35)
            self.assertIsNone(timings["llm_ttfb_ms"])
            self.assertEqual(timings["llm_gen_ms"], 95)
            self.assertEqual(db.tables["ai_logs"][-1]["phase_timings"], timings)

    def test_contract_fast_path_telemetry(self):
        self.contract.return_value = {"matched": True, "answer": "Hợp đồng"}
        with patched_postgres(), patch.object(chat, "time") as clock:
            clock.perf_counter.side_effect = itertools.count(0.0, 0.000437)
            result = chat.process_chat_message("contract", self.message)
            self.assertEqual(result["retrievalMode"], "sql-contract")
            timings = result["phaseTimings"]
            self.assertEqual(timings["sql_ms"], 0.44)
            self.assertEqual(timings["queue_wait_ms"], 0.0)
            self.assertIsNone(timings["llm_ttfb_ms"])
            self.generate.assert_not_called()

    def test_consult_stream_buffers_sql_and_promotions_only(self):
        def generate(**kwargs):
            if kwargs["on_token"] is not None:
                kwargs["on_token"](self.output.answer)
            return self.output

        self.generate.side_effect = generate
        for sql, intent, buffered in (
            (True, IntentType.CONSULTATION, True),
            (False, IntentType.PROMOTION, True),
            (False, IntentType.CONSULTATION, False),
        ):
            with self.subTest(sql=sql, intent=intent), patched_postgres():
                self.intent.primary_intent = intent
                self.decision.needs_sql = sql
                tokens = []
                result = chat.process_chat_message("stream", self.message, on_token=tokens.append)
                self.assertEqual(tokens, [] if buffered else [self.output.answer])
                self.assertEqual(result["answer"], self.validation.final_answer)
                self.assertEqual(result["phaseTimings"]["queue_wait_ms"], 0.0)
                if not buffered:
                    self.assertEqual(result["phaseTimings"]["llm_ttfb_ms"], 37)

    def test_rag_cache_hit_does_not_replay_embedding_time_or_mutate_cache(self):
        cold = {"status": "success", "sources": [], "embed_ms": 18.75}
        with (
            patched_postgres(),
            patch.object(retriever.RAG_RETRIEVAL_CACHE, "get", return_value=cold),
            patch.object(retriever, "create_embedding") as embed,
        ):
            hit = retriever.retrieve("Cloud VPS")
            embed.assert_not_called()
            self.assertIsNot(hit, cold)
            self.assertEqual(cold["embed_ms"], 18.75)
            self.assertEqual(hit, {**cold, "embed_ms": 0.0})
            self.assertIsInstance(hit["embed_ms"], float)


class TestEvaluationAndCopy(unittest.TestCase):
    def test_evaluation_persists_summary_and_masks_nested_pii(self):
        metrics = {
            "total_cases": 4, "passed_cases": 3, "keyword_accuracy": 75.0,
            "mean_ms": 12.346, "examples": [{"query": "Gọi 0961689989"}],
        }
        with patched_postgres() as db:
            eval_id = observability.record_ai_evaluation(
                "model user@example.com", "batch 012345678901", metrics, notes="sk-abcdefghijk",
            )
            row = db.tables["ai_evaluations"][0]
            self.assertIsInstance(eval_id, int)
            self.assertEqual(eval_id, row["eval_id"])
            self.assertEqual((row["total_cases"], row["passed_cases"]), (4, 3))
            self.assertEqual((row["keyword_accuracy"], row["avg_latency_ms"]), (75.0, 12.35))
            detail = row["details_json"][0]
            self.assertEqual(detail["dataset_name"], "eval_set.json")
            self.assertEqual(detail["metrics"]["examples"][0]["query"], "Gọi [PHONE]")
            for raw in ("user@example.com", "012345678901", "sk-abcdefghijk", "0961689989"):
                self.assertNotIn(raw, json.dumps(row))

    def test_evaluation_db_offline(self):
        with patch.object(observability, "get_connection", side_effect=ConnectionError):
            self.assertIsNone(observability.record_ai_evaluation("model", "batch", {}))

    def test_public_copy_and_no_rating_buttons(self):
        page = html.unescape((PROJECT_ROOT / "public" / "index.html").read_text(encoding="utf-8"))
        for old, new in (
            ("Xem 8 dịch vụ hạ tầng", "Xem 9 nhóm dịch vụ hạ tầng"),
            ("CSDL 20 gói dịch vụ", "CSDL 48 gói dịch vụ"),
            ("Hoàn tiền 30 ngày", "Chính sách hoàn tiền & SLA"),
        ):
            self.assertNotIn(old, page)
            self.assertIn(new, page)
        self.assertNotRegex(page, r"(?is)<button\b(?:(?!</button>).)*(?:like|thumbs?[-_ ]?(?:up|down)|👍|👎)")

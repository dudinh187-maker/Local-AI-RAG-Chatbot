from __future__ import annotations

import os
import unittest
from unittest.mock import patch

from backend.core.context_manager import ContextManager, CustomerContext
from backend.core.fast_cache import acquire_ollama_slot
from backend.core.response_generator import get_effective_generation_model
from backend.core.summary_queue import (
    SummaryJob,
    SummaryWorkerQueue,
)
from backend.tests import patched_postgres


class TestCTX03SummaryQueueAndRuntime(unittest.TestCase):
    def test_get_effective_generation_model_respects_laptop_4gb(self) -> None:
        with patch.dict(os.environ, {"HARDWARE_PROFILE": "laptop_4gb"}, clear=False):
            os.environ.pop("GENERATION_MODEL", None)
            os.environ.pop("ACTIVE_MODEL_MODE", None)
            self.assertEqual(get_effective_generation_model(), "qwen2.5:3b")

    def test_summary_queue_skips_when_gpu_slot_busy(self) -> None:
        queue = SummaryWorkerQueue()
        called = []
        committed = []

        def fake_llm(core, prior, msgs):
            called.append(True)
            return "• Tóm tắt LLM"

        def fake_commit(sid, summ, through_id, fence_id, ver):
            committed.append(summ)
            return True

        job = SummaryJob(
            session_id="sid-busy",
            session_token="tok-busy",
            fence_message_id=0,
            summary_version=1,
            through_message_id=10,
            core_header="[THÔNG TIN CỐT LÕI]",
            prior_narrative="",
            newly_aged_messages=[{"role": "user", "content": "Hỏi VPS"}],
            llm_fn=fake_llm,
            on_commit=fake_commit,
        )
        # Hold GPU semaphore to simulate active chat generation
        with acquire_ollama_slot(timeout=1.0) as held:
            self.assertTrue(held)
            queue.enqueue(job)
            self.assertTrue(queue.drain(timeout=3.0))

        self.assertEqual(called, [])
        self.assertEqual(committed, [])
        self.assertGreaterEqual(queue.get_stats()["skipped_gpu_busy"], 1)

    def test_summary_queue_runs_when_gpu_free_and_rejects_bad_price(self) -> None:
        queue = SummaryWorkerQueue()
        committed = []

        def fake_commit(sid, summ, through_id, fence_id, ver):
            committed.append(summ)
            return True

        with patch("backend.core.memory_facts.get_all_service_plans", return_value=[
            {"plan_name": "SSD Cloud VPS B", "price_vnd": 135_000},
            {"plan_name": "SSD Cloud VPS D", "price_vnd": 549_000},
        ]):
            queue.enqueue(
                SummaryJob(
                    session_id="sid-free",
                    session_token="tok-free",
                    fence_message_id=0,
                    summary_version=1,
                    through_message_id=12,
                    core_header="[THÔNG TIN CỐT LÕI]",
                    prior_narrative="",
                    newly_aged_messages=[{"role": "user", "content": "Hỏi VPS"}],
                    llm_fn=lambda c, p, m: "• Khách quan tâm Cloud VPS 600k.\n• SSD Cloud VPS B giá 549.000₫/tháng.",
                    on_commit=fake_commit,
                )
            )
            self.assertTrue(queue.drain(timeout=3.0))

        self.assertEqual(len(committed), 1)
        self.assertNotIn("549.000", committed[0])
        self.assertIn("600k", committed[0])

    def test_no_total_amnesia_and_batch_cadence(self) -> None:
        with patched_postgres():
            cm = ContextManager()
            ctx = cm.load_context("ctx03-amnesia")
            # Simulate 20 short messages
            ctx.recent_messages = [
                {"message_id": i, "role": "user" if i % 2 == 1 else "assistant", "content": f"Tin nhắn số {i} về Cloud VPS."}
                for i in range(1, 21)
            ]
            ctx.total_message_count = 20
            ctx = cm.maybe_summarize_history(ctx, use_llm=True, async_llm=True)
            self.assertTrue(ctx.recent_messages or ctx.history_summary.strip())
            self.assertGreaterEqual(len(ctx.recent_messages), 2)
            self.assertIsNotNone(ctx.pending_summary_job)


if __name__ == "__main__":
    unittest.main()

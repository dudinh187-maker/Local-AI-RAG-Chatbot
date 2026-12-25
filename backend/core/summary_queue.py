from __future__ import annotations

import json
import logging
import threading
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Callable

from backend.core.fast_cache import acquire_ollama_slot
from backend.core.memory_facts import truncate_on_boundary, verify_summary_against_grounded_facts
from backend.database.connection import get_connection

logger = logging.getLogger(__name__)


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


@dataclass
class SummaryJob:
    session_id: str
    session_token: str
    fence_message_id: int
    summary_version: int
    through_message_id: int
    core_header: str
    prior_narrative: str
    newly_aged_messages: list[dict[str, Any]] = field(default_factory=list)
    grounded_facts: list[dict[str, Any]] = field(default_factory=list)
    fallback_extractive: str = ""
    llm_fn: Callable[[str, str, list[dict[str, Any]]], str | None] | None = None
    on_commit: Callable[[str, str, int, int, int], bool] | None = None


class SummaryWorkerQueue:
    """
    Single-threaded, session-coalescing background summarization queue.
    Never contends with active chat generation: uses acquire_ollama_slot(timeout=0.0)
    and drops immediately to the already-saved extractive summary if GPU slot is busy.
    """

    def __init__(self) -> None:
        self._cond = threading.Condition()
        self._pending: dict[str, SummaryJob] = {}
        self._worker: threading.Thread | None = None
        self._active = False
        self._stats = {
            "enqueued": 0,
            "coalesced": 0,
            "completed": 0,
            "skipped_gpu_busy": 0,
            "skipped_stale": 0,
            "rejected_unverified": 0,
            "failed": 0,
        }

    def _ensure_worker_locked(self) -> None:
        if self._worker is None or not self._worker.is_alive():
            self._worker = threading.Thread(
                target=self._run_loop,
                name="winwin-summary-queue",
                daemon=True,
            )
            self._worker.start()

    def enqueue(self, job: SummaryJob) -> None:
        with self._cond:
            if job.session_id in self._pending:
                self._stats["coalesced"] += 1
            self._pending[job.session_id] = job
            self._stats["enqueued"] += 1
            self._ensure_worker_locked()
            self._cond.notify()

    def get_stats(self) -> dict[str, int]:
        with self._cond:
            snap = dict(self._stats)
            snap["pending"] = len(self._pending)
            snap["active"] = 1 if self._active else 0
            return snap

    def drain(self, timeout: float = 5.0) -> bool:
        import time

        deadline = time.monotonic() + max(0.1, timeout)
        with self._cond:
            while self._pending or self._active:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    return False
                self._cond.wait(timeout=min(remaining, 0.05))
        return True

    def _run_loop(self) -> None:
        while True:
            with self._cond:
                while not self._pending:
                    self._active = False
                    self._cond.notify_all()
                    self._cond.wait()
                key = next(iter(self._pending))
                job = self._pending.pop(key)
                self._active = True
            try:
                self._process_job(job)
            except Exception as exc:
                logger.debug("SummaryWorkerQueue job failed (%s)", type(exc).__name__)
                with self._cond:
                    self._stats["failed"] += 1
            finally:
                with self._cond:
                    self._active = False
                    self._cond.notify_all()

    def _process_job(self, job: SummaryJob) -> None:
        # 1. Check if already superseded by a newer job for this session
        with self._cond:
            newer = self._pending.get(job.session_id)
            if newer is not None and (
                newer.fence_message_id != job.fence_message_id
                or newer.summary_version > job.summary_version
            ):
                self._stats["skipped_stale"] += 1
                return

        # 2. Non-blocking GPU slot acquisition — NEVER block or contend with user answers
        with acquire_ollama_slot(timeout=0.0) as acquired:
            if not acquired:
                with self._cond:
                    self._stats["skipped_gpu_busy"] += 1
                logger.debug("SummaryWorkerQueue skipped %s (GPU slot busy)", job.session_id)
                return

            llm_fn = job.llm_fn
            if llm_fn is None:
                from backend.core.context_manager import _llm_summarize_narrative

                llm_narr = _llm_summarize_narrative(
                    job.core_header,
                    job.prior_narrative,
                    job.newly_aged_messages,
                    slot_already_held=True,
                )
            else:
                llm_narr = llm_fn(job.core_header, job.prior_narrative, job.newly_aged_messages)

        if not llm_narr:
            return

        # 3. Verify numbers/plan prices against grounded facts & catalog; truncate cleanly on sentence boundary
        is_valid, violations, sanitized = verify_summary_against_grounded_facts(
            llm_narr,
            facts=job.grounded_facts,
        )
        if not is_valid:
            logger.debug(
                "SummaryWorkerQueue rejected unverified summary for %s: %s",
                job.session_id,
                violations,
            )
            with self._cond:
                self._stats["rejected_unverified"] += 1
            if not sanitized:
                return
            llm_narr = sanitized

        clean_narr = truncate_on_boundary(llm_narr.strip(), 1200)
        refined_summary = f"{job.core_header}\n{clean_narr}".strip() if clean_narr else job.core_header

        # 4. Optimistic fence/version guarded commit
        committed = False
        if job.on_commit is not None:
            committed = bool(
                job.on_commit(
                    job.session_id,
                    refined_summary,
                    job.through_message_id,
                    job.fence_message_id,
                    job.summary_version,
                )
            )
        else:
            committed = _default_guarded_commit(job, refined_summary)

        with self._cond:
            if committed:
                self._stats["completed"] += 1
            else:
                self._stats["skipped_stale"] += 1


def _default_guarded_commit(job: SummaryJob, refined_summary: str) -> bool:
    updated_db = False
    try:
        with get_connection() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT context_state FROM conversation_sessions WHERE session_id = %s;",
                    (job.session_id,),
                )
                row = cur.fetchone()
                if not row:
                    return False
                raw_state = row[0] if isinstance(row, (tuple, list)) else row.get("context_state")
                if isinstance(raw_state, str):
                    try:
                        raw_state = json.loads(raw_state)
                    except Exception:
                        raw_state = {}
                if not isinstance(raw_state, dict):
                    raw_state = {}
                cur_fence = int(raw_state.get("context_fence_message_id") or 0)
                cur_ver = int(raw_state.get("summary_version") or 0)
                if cur_fence != int(job.fence_message_id) or cur_ver > int(job.summary_version):
                    return False
                raw_state["summary_version"] = max(cur_ver, int(job.summary_version)) + 1
                cur.execute(
                    """
                    UPDATE conversation_sessions
                    SET summary_text = %s,
                        summary_through_message_id = GREATEST(COALESCE(summary_through_message_id, 0), %s),
                        context_state = %s::jsonb,
                        updated_at = %s
                    WHERE session_id = %s;
                    """,
                    (
                        refined_summary,
                        int(job.through_message_id),
                        json.dumps(raw_state, ensure_ascii=False),
                        _now_iso(),
                        job.session_id,
                    ),
                )
                updated_db = cur.rowcount > 0
            conn.commit()
    except Exception as exc:
        logger.debug("_default_guarded_commit DB skipped (%s)", type(exc).__name__)

    try:
        from backend.core.context_manager import _MEM_SESSIONS, _MEM_SESSIONS_LOCK

        with _MEM_SESSIONS_LOCK:
            mem_ctx = _MEM_SESSIONS.get(job.session_token)
            if (
                mem_ctx is not None
                and int(mem_ctx.context_fence_message_id or 0) == int(job.fence_message_id)
                and int(getattr(mem_ctx, "summary_version", 0) or 0) <= int(job.summary_version)
            ):
                mem_ctx.history_summary = refined_summary
                mem_ctx.summary_through_message_id = max(
                    int(mem_ctx.summary_through_message_id or 0),
                    int(job.through_message_id),
                )
                mem_ctx.summary_version = int(job.summary_version) + 1
                return True
    except Exception:
        pass
    return updated_db


SUMMARY_QUEUE = SummaryWorkerQueue()


def enqueue_summary_job(job: SummaryJob) -> None:
    SUMMARY_QUEUE.enqueue(job)


def drain_summary_queue(timeout: float = 5.0) -> bool:
    return SUMMARY_QUEUE.drain(timeout=timeout)


def get_summary_queue_stats() -> dict[str, int]:
    return SUMMARY_QUEUE.get_stats()

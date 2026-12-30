from __future__ import annotations

import json
import re
from datetime import datetime, timedelta, timezone
from typing import Any
from psycopg.rows import dict_row
from backend.database.connection import get_connection

_EMAIL_RE = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")
_API_KEY_RE = re.compile(r"\bsk-[A-Za-z0-9_-]{8,}\b")
_BEARER_RE = re.compile(r"(?i)\bBearer\s+[A-Za-z0-9._~+/=-]{8,}")
_PHONE_RE = re.compile(r"(?<!\d)(?:\+?84|0)[\s.\-]?(?:3|5|7|8|9|2)\d(?:[\s.\-]?\d){7,9}(?!\d)")
_CCCD_RE = re.compile(r"(?<!\d)\d{12}(?!\d)")


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def mask_pii(text: str | None) -> str:
    """Che thông tin nhạy cảm (SĐT, email, CCCD, API key, Bearer token) trước khi ghi log."""
    raw = str(text or "").strip()
    if not raw:
        return ""
    masked = _API_KEY_RE.sub("[SECRET]", raw)
    masked = _BEARER_RE.sub("Bearer [SECRET]", masked)
    masked = _EMAIL_RE.sub("[EMAIL]", masked)
    masked = _PHONE_RE.sub("[PHONE]", masked)
    masked = _CCCD_RE.sub("[ID]", masked)
    return masked


def record_ai_log(
    *,
    session_id: str | None = None,
    endpoint: str = "/api/chat",
    model_name: str = "",
    model_mode: str = "base",
    retrieval_mode: str = "",
    intent_type: str = "",
    prompt_tokens: int = 0,
    completion_tokens: int = 0,
    tokens_per_sec: float = 0.0,
    latency_ms: int = 0,
    status: str = "ok",
    error_message: str | None = None,
    query: str | None = None,
    response_preview: str | None = None,
    phase_timings: dict[str, Any] | None = None,
) -> int | None:
    """Ghi nhật ký vòng đời LLM/RAG vào bảng ai_logs sau khi che PII (best-effort)."""
    p_tok = max(0, int(prompt_tokens or 0))
    c_tok = max(0, int(completion_tokens or 0))
    total_tok = p_tok + c_tok
    tps = round(max(0.0, float(tokens_per_sec or 0.0)), 2)
    lat = max(0, int(latency_ms or 0))
    masked_q = mask_pii(query)[:500]
    masked_resp = mask_pii(response_preview)[:500]
    masked_err = mask_pii(error_message)[:500] if error_message else None
    clean_timings: dict[str, float | None] = {}
    if isinstance(phase_timings, dict):
        for k, v in phase_timings.items():
            if v is None:
                if k == "llm_ttfb_ms":
                    clean_timings[k] = None
                continue
            try:
                clean_timings[str(k)[:40]] = round(max(0.0, float(v)), 2)
            except (TypeError, ValueError):
                continue
    timings_json = json.dumps(clean_timings, ensure_ascii=False)

    try:
        with get_connection() as conn:
            with conn.cursor() as cur:
                try:
                    cur.execute(
                        """
                        INSERT INTO ai_logs (
                            session_id, endpoint, model_name, model_mode,
                            retrieval_mode, intent_type, prompt_tokens, completion_tokens,
                            total_tokens, tokens_per_sec, latency_ms, status,
                            error_message, masked_query, masked_response_preview,
                            phase_timings, created_at
                        )
                        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s::jsonb, %s)
                        RETURNING log_id;
                        """,
                        (
                            session_id,
                            (endpoint or "/api/chat")[:120],
                            (model_name or "")[:120],
                            (model_mode or "base")[:40],
                            (retrieval_mode or "")[:80],
                            (intent_type or "")[:80],
                            p_tok,
                            c_tok,
                            total_tok,
                            tps,
                            lat,
                            (status or "ok")[:40],
                            masked_err,
                            masked_q,
                            masked_resp,
                            timings_json,
                            _now_iso(),
                        ),
                    )
                except Exception:
                    conn.rollback()
                    cur.execute(
                        """
                        INSERT INTO ai_logs (
                            session_id, endpoint, model_name, model_mode,
                            retrieval_mode, intent_type, prompt_tokens, completion_tokens,
                            total_tokens, tokens_per_sec, latency_ms, status,
                            error_message, masked_query, masked_response_preview, created_at
                        )
                        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                        RETURNING log_id;
                        """,
                        (
                            session_id,
                            (endpoint or "/api/chat")[:120],
                            (model_name or "")[:120],
                            (model_mode or "base")[:40],
                            (retrieval_mode or "")[:80],
                            (intent_type or "")[:80],
                            p_tok,
                            c_tok,
                            total_tok,
                            tps,
                            lat,
                            (status or "ok")[:40],
                            masked_err,
                            masked_q,
                            masked_resp,
                            _now_iso(),
                        ),
                    )
                row = cur.fetchone()
            conn.commit()
        return int(row[0]) if row else None
    except Exception:
        return None


def record_feedback(
    *,
    rating: int,
    session_id: str | None = None,
    message_id: int | None = None,
    is_helpful: bool | None = None,
    comment: str | None = None,
    model_name: str | None = None,
) -> dict[str, Any]:
    """Lưu đánh giá phản hồi người dùng vào bảng ai_feedback (có che PII trên comment)."""
    if not isinstance(rating, int) or isinstance(rating, bool) or rating < 1 or rating > 5:
        raise ValueError("rating phải là số nguyên từ 1 đến 5.")

    clean_comment = mask_pii(comment)[:1000] if comment else None
    helpful_val = is_helpful if is_helpful is not None else (rating >= 4)
    created_at = _now_iso()

    with get_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO ai_feedback (
                    session_id, message_id, rating, is_helpful, comment, model_name, created_at
                )
                VALUES (%s, %s, %s, %s, %s, %s, %s)
                RETURNING feedback_id;
                """,
                (
                    session_id,
                    int(message_id) if message_id is not None else None,
                    rating,
                    bool(helpful_val),
                    clean_comment,
                    (model_name or "").strip()[:120] or None,
                    created_at,
                ),
            )
            row = cur.fetchone()
        conn.commit()

    return {
        "feedbackId": int(row[0]) if row else None,
        "rating": rating,
        "isHelpful": bool(helpful_val),
        "createdAt": created_at,
    }


def record_evaluation(
    *,
    tag: str,
    model_name: str,
    total_cases: int,
    passed_cases: int,
    keyword_accuracy: float,
    avg_latency_ms: float,
    details: list[dict[str, Any]],
) -> dict[str, Any]:
    """Lưu kết quả đợt đánh giá AI vào bảng ai_evaluations."""
    created_at = _now_iso()
    details_json = json.dumps(details, ensure_ascii=False)
    with get_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO ai_evaluations (
                    tag, model_name, total_cases, passed_cases,
                    keyword_accuracy, avg_latency_ms, details_json, created_at
                )
                VALUES (%s, %s, %s, %s, %s, %s, %s::jsonb, %s)
                RETURNING eval_id;
                """,
                (
                    (tag or "api_eval")[:80],
                    (model_name or "")[:120],
                    int(total_cases),
                    int(passed_cases),
                    round(float(keyword_accuracy), 2),
                    round(float(avg_latency_ms), 2),
                    details_json,
                    created_at,
                ),
            )
            row = cur.fetchone()
        conn.commit()

    return {
        "evalId": int(row[0]) if row else None,
        "tag": tag,
        "modelName": model_name,
        "totalCases": int(total_cases),
        "passedCases": int(passed_cases),
        "keywordAccuracy": round(float(keyword_accuracy), 2),
        "avgLatencyMs": round(float(avg_latency_ms), 2),
        "createdAt": created_at,
    }


def _mask_eval_metrics(value: Any) -> Any:
    if isinstance(value, dict):
        return {mask_pii(str(k)): _mask_eval_metrics(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_mask_eval_metrics(item) for item in value]
    return mask_pii(value) if isinstance(value, str) else value


def record_ai_evaluation(
    model_name: str,
    eval_tag: str,
    metrics: dict[str, Any],
    dataset_name: str = "eval_set.json",
    notes: str = "",
) -> int | None:
    """Lưu chỉ số đánh giá đã che PII, bỏ qua lỗi ghi để không gián đoạn đợt đánh giá."""
    try:
        saved = record_evaluation(
            tag=mask_pii(eval_tag),
            model_name=mask_pii(model_name),
            total_cases=metrics.get("total_cases", 0),
            passed_cases=metrics.get("passed_cases", 0),
            keyword_accuracy=metrics.get("keyword_accuracy", 0.0),
            avg_latency_ms=metrics.get("avg_latency_ms", metrics.get("mean_ms", 0.0)),
            details=[{
                "dataset_name": mask_pii(dataset_name),
                "notes": mask_pii(notes),
                "metrics": _mask_eval_metrics(metrics),
            }],
        )
        return saved["evalId"]
    except Exception:
        return None


def _parse_iso_dt(val: Any) -> datetime | None:
    if isinstance(val, datetime):
        return val if val.tzinfo else val.replace(tzinfo=timezone.utc)
    if isinstance(val, str) and val.strip():
        try:
            dt = datetime.fromisoformat(val.strip().replace("Z", "+00:00"))
            return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
        except Exception:
            return None
    return None


def _percentile(values: list[float], pct: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(float(v) for v in values)
    idx = (len(ordered) - 1) * (pct / 100.0)
    lo = int(idx)
    hi = min(lo + 1, len(ordered) - 1)
    frac = idx - lo
    return round(ordered[lo] * (1.0 - frac) + ordered[hi] * frac, 2)


def get_ai_metrics(hours: int = 24) -> dict[str, Any]:
    """Tổng hợp số liệu vận hành AI từ ai_logs, ai_feedback và ai_evaluations."""
    window_hours = max(1, min(int(hours or 24), 720))
    cutoff = datetime.now(timezone.utc) - timedelta(hours=window_hours)

    with get_connection() as conn:
        with conn.cursor(row_factory=dict_row) as cur:
            try:
                cur.execute(
                    """
                    SELECT log_id, model_name, model_mode, retrieval_mode,
                           prompt_tokens, completion_tokens, total_tokens,
                           tokens_per_sec, latency_ms, status, phase_timings, created_at
                    FROM ai_logs
                    ORDER BY log_id DESC;
                    """
                )
            except Exception:
                conn.rollback()
                cur.execute(
                    """
                    SELECT log_id, model_name, model_mode, retrieval_mode,
                           prompt_tokens, completion_tokens, total_tokens,
                           tokens_per_sec, latency_ms, status, created_at
                    FROM ai_logs
                    ORDER BY log_id DESC;
                    """
                )
            raw_logs = cur.fetchall()

            cur.execute(
                """
                SELECT feedback_id, rating, is_helpful, created_at
                FROM ai_feedback
                ORDER BY feedback_id DESC;
                """
            )
            raw_feedback = cur.fetchall()

            cur.execute(
                """
                SELECT eval_id, tag, model_name, total_cases, passed_cases,
                       keyword_accuracy, avg_latency_ms, created_at
                FROM ai_evaluations
                ORDER BY eval_id DESC
                LIMIT 1;
                """
            )
            latest_eval_rows = cur.fetchall()

    logs = []
    for row in raw_logs:
        dt = _parse_iso_dt(row.get("created_at"))
        if dt is None or dt >= cutoff:
            logs.append(row)

    total_requests = len(logs)
    error_count = sum(1 for r in logs if str(r.get("status") or "").lower() not in ("ok", "success"))
    total_prompt = sum(int(r.get("prompt_tokens") or 0) for r in logs)
    total_completion = sum(int(r.get("completion_tokens") or 0) for r in logs)
    avg_latency = round(sum(int(r.get("latency_ms") or 0) for r in logs) / total_requests, 2) if total_requests else 0.0

    tps_vals = [float(r.get("tokens_per_sec") or 0.0) for r in logs if float(r.get("tokens_per_sec") or 0.0) > 0]
    avg_tps = round(sum(tps_vals) / len(tps_vals), 2) if tps_vals else 0.0

    by_model_map: dict[str, dict[str, Any]] = {}
    for r in logs:
        m_name = str(r.get("model_name") or "unknown")
        bucket = by_model_map.setdefault(
            m_name,
            {
                "modelName": m_name,
                "requests": 0,
                "errors": 0,
                "promptTokens": 0,
                "completionTokens": 0,
                "_latSum": 0,
                "_tpsVals": [],
            },
        )
        bucket["requests"] += 1
        if str(r.get("status") or "").lower() not in ("ok", "success"):
            bucket["errors"] += 1
        bucket["promptTokens"] += int(r.get("prompt_tokens") or 0)
        bucket["completionTokens"] += int(r.get("completion_tokens") or 0)
        bucket["_latSum"] += int(r.get("latency_ms") or 0)
        if float(r.get("tokens_per_sec") or 0.0) > 0:
            bucket["_tpsVals"].append(float(r.get("tokens_per_sec") or 0.0))

    by_model = []
    for bucket in by_model_map.values():
        reqs = bucket["requests"]
        tps_list = bucket["_tpsVals"]
        by_model.append(
            {
                "modelName": bucket["modelName"],
                "requests": reqs,
                "errors": bucket["errors"],
                "promptTokens": bucket["promptTokens"],
                "completionTokens": bucket["completionTokens"],
                "avgLatencyMs": round(bucket["_latSum"] / reqs, 2) if reqs else 0.0,
                "avgTokensPerSec": round(sum(tps_list) / len(tps_list), 2) if tps_list else 0.0,
            }
        )

    fb_in_window = []
    for row in raw_feedback:
        dt = _parse_iso_dt(row.get("created_at"))
        if dt is None or dt >= cutoff:
            fb_in_window.append(row)

    fb_count = len(fb_in_window)
    avg_rating = round(sum(int(r.get("rating") or 0) for r in fb_in_window) / fb_count, 2) if fb_count else 0.0
    helpful_count = sum(1 for r in fb_in_window if r.get("is_helpful"))

    latest_eval = None
    if latest_eval_rows:
        ev = latest_eval_rows[0]
        dt = _parse_iso_dt(ev.get("created_at"))
        latest_eval = {
            "evalId": ev.get("eval_id"),
            "tag": ev.get("tag"),
            "modelName": ev.get("model_name"),
            "totalCases": int(ev.get("total_cases") or 0),
            "passedCases": int(ev.get("passed_cases") or 0),
            "keywordAccuracy": float(ev.get("keyword_accuracy") or 0.0),
            "avgLatencyMs": float(ev.get("avg_latency_ms") or 0.0),
            "createdAt": dt.isoformat() if dt else str(ev.get("created_at") or ""),
        }

    latency_vals = [float(r.get("latency_ms") or 0) for r in logs]
    p50_latency = _percentile(latency_vals, 50)
    p95_latency = _percentile(latency_vals, 95)

    phase_buckets: dict[str, list[float]] = {
        "nlu_ms": [],
        "sql_ms": [],
        "embed_ms": [],
        "retrieval_ms": [],
        "queue_wait_ms": [],
        "llm_ttfb_ms": [],
        "llm_gen_ms": [],
        "validator_ms": [],
    }
    for r in logs:
        pt = r.get("phase_timings")
        if isinstance(pt, str):
            try:
                pt = json.loads(pt)
            except Exception:
                pt = None
        if not isinstance(pt, dict):
            continue
        for pk in phase_buckets:
            val = pt.get(pk)
            if val is None:
                continue
            try:
                fval = float(val)
                if fval >= 0:
                    phase_buckets[pk].append(fval)
            except (TypeError, ValueError):
                continue

    phase_averages = {
        pk: round(sum(vals) / len(vals), 2) if vals else 0.0
        for pk, vals in phase_buckets.items()
    }
    ttfb_vals = phase_buckets["llm_ttfb_ms"]
    avg_ttfb = phase_averages["llm_ttfb_ms"]
    p95_ttfb = _percentile(ttfb_vals, 95)

    return {
        "totalRequests": total_requests,
        "errorCount": error_count,
        "errorRate": round((error_count / total_requests) * 100, 2) if total_requests else 0.0,
        "avgLatencyMs": avg_latency,
        "p50LatencyMs": p50_latency,
        "p95LatencyMs": p95_latency,
        "avgTtfbMs": avg_ttfb,
        "p95TtfbMs": p95_ttfb,
        "phaseAveragesMs": phase_averages,
        "avgTokensPerSec": avg_tps,
        "totalPromptTokens": total_prompt,
        "totalCompletionTokens": total_completion,
        "totalTokens": total_prompt + total_completion,
        "byModel": by_model,
        "feedbackCount": fb_count,
        "helpfulCount": helpful_count,
        "avgRating": avg_rating,
        "latestEvaluation": latest_eval,
    }

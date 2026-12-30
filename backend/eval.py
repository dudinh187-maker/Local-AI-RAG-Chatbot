from __future__ import annotations

import argparse
import csv
import hashlib
import json
import math
import os
import re
import statistics
import sys
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List
from unittest.mock import patch


# Ensure project root is importable when running `python backend/eval.py`
PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

# ====== CẤU HÌNH MẶC ĐỊNH ======
CHATBOT_API_URL = os.getenv("CHATBOT_API_URL", "http://127.0.0.1:3001/api/chat")
OLLAMA_API_URL = os.getenv("OLLAMA_URL", "http://127.0.0.1:11434").rstrip("/") + "/api/chat"
OLLAMA_MODEL = (os.getenv("GENERATION_MODEL") or "qwen2.5:7b").strip() or "qwen2.5:7b"

_TOKEN_RE = re.compile(r"[a-z0-9]+")


def percentile(values: List[float], p: float) -> float:
    if not values:
        return 0.0
    sorted_vals = sorted(values)
    k = (len(sorted_vals) - 1) * (p / 100.0)
    f = math.floor(k)
    c = math.ceil(k)
    if f == c:
        return sorted_vals[int(k)]
    return sorted_vals[f] * (c - k) + sorted_vals[c] * (k - f)


def check_keywords(text: str, keywords: List[str]) -> bool:
    if not keywords:
        return True
    low = text.lower()
    return any(kw.lower() in low for kw in keywords)


def check_forbidden(text: str, forbidden: List[str]) -> bool:
    """Trả về True nếu KHÔNG dính từ khóa cấm (tốt)."""
    if not forbidden:
        return True
    low = text.lower()
    return all(kw.lower() not in low for kw in forbidden)


def check_route_match(
    expected_route: str,
    actual_route: str,
    action: str = "",
    action_status: dict | None = None,
) -> bool | None:
    if not expected_route or not actual_route or actual_route == "unknown":
        return None
    exp = expected_route.lower()
    act = actual_route.lower()
    if exp == "ticket":
        persisted = bool(isinstance(action_status, dict) and action_status.get("persisted"))
        return persisted or action in ("create_support_ticket", "escalate_to_human")
    if exp == "sql-contract":
        return "contract" in act
    if exp in ("domain-guard", "out_of_scope"):
        return "domain-guard" in act or "out_of_scope" in act
    if exp == "rag":
        return "rag" in act
    if exp == "sql":
        return "sql" in act
    return exp in act


def ir_metrics(sources, expected_sources, k=3):
    """Binary document relevance. Duplicate chunks consume ranks but earn no extra credit."""
    if k < 1:
        raise ValueError("k must be positive")
    if isinstance(expected_sources, str):
        expected_sources = [expected_sources]
    gold = {x.strip().casefold() for x in expected_sources or [] if x.strip()}
    if not gold:
        return dict.fromkeys(("hit", "recall", "precision", "mrr", "ndcg"))
    seen = set()
    ranks = []
    matched = set()
    for rank, name in enumerate(rag_names(sources), 1):
        if name in seen:
            continue
        seen.add(name)
        matches = [x for x in gold - matched if x in name]
        if matches:
            matched.add(max(matches, key=len))
            ranks.append(rank)
    top = [r for r in ranks if r <= k]
    dcg = sum(1 / math.log2(r + 1) for r in top)
    ideal = sum(1 / math.log2(r + 1) for r in range(1, min(k, len(gold)) + 1))
    return dict(hit=bool(top), recall=len(top) / len(gold), precision=len(top) / k,
                mrr=1 / ranks[0] if ranks else 0.0, ndcg=dcg / ideal)


def rag_names(sources):
    for source in sources or []:
        name = source.get("file_name") if isinstance(source, dict) else source
        if isinstance(name, str) and not name.lower().startswith("service_plans (sql)"):
            yield name.casefold()


def check_recall_at_k(sources, expected_sources, k=3):
    return ir_metrics(sources, expected_sources, k)["hit"]


def retrieval_metrics(sources, expected_sources):
    scores = ir_metrics(sources, expected_sources)
    return dict(hit_rate_at_1=check_recall_at_k(sources, expected_sources, 1),
                hit_rate_at_3=scores["hit"], true_recall_at_3=scores["recall"],
                precision_at_3=scores["precision"], mrr=scores["mrr"], ndcg_at_3=scores["ndcg"])


def summarize_phases(results):
    phases = {}
    for row in results:
        for name, value in row.get("phase_timings", {}).items():
            if type(value) in (float, int) and math.isfinite(value):
                phases.setdefault(name, []).append(value)
    return {name: {"all_avg": statistics.mean(values),
                   "positive_only_avg": statistics.mean(positive) if (positive := [v for v in values if v > 0]) else None}
            for name, values in phases.items()}


def record_summary(summary, dataset_name: str = "eval_set.json"):
    try:
        from backend.services.ai_observability_service import record_ai_evaluation
    except Exception:
        print("backend.services.ai_observability_service.record_ai_evaluation unavailable. Results saved locally.", file=sys.stderr)
        return None
    if not callable(record_ai_evaluation):
        print("record_ai_evaluation is not callable. Results saved locally.", file=sys.stderr)
        return None
    model_name = str(
        summary.get("model")
        or summary.get("generation_model")
        or os.getenv("GENERATION_MODEL", "qwen2.5:3b")
    )
    eval_tag = str(summary.get("tag") or "eval")
    total_cases = int(summary.get("total_cases") or 0)
    kw_acc = float(summary.get("keyword_accuracy") or 0.0)
    passed_cases = int(summary.get("passed_cases") or round(total_cases * kw_acc / 100.0))
    enriched_metrics = dict(summary)
    enriched_metrics["passed_cases"] = passed_cases
    eval_id = record_ai_evaluation(
        model_name=model_name,
        eval_tag=eval_tag,
        metrics=enriched_metrics,
        dataset_name=dataset_name,
    )
    if eval_id is not None:
        print(f"Đã lưu kết quả đánh giá vào ai_evaluations (eval_id={eval_id}).")
    else:
        print("Không thể ghi ai_evaluations (bỏ qua fail-safe). Results saved locally.", file=sys.stderr)
    return eval_id


def _hashed_lexical_embedding(text: str, dim: int = 1024) -> list[float]:
    """
    Deterministic bag-of-tokens hashed vector for offline Recall@3 & latency benchmarking
    when Ollama BGE-M3 is unavailable. Preserves cosine overlap on shared technical tokens.
    """
    from backend.nlp.text_normalizer import strip_vietnamese_tones

    norm = strip_vietnamese_tones(text or "").lower()
    tokens = _TOKEN_RE.findall(norm)
    vec = [0.0] * dim
    if not tokens:
        return vec
    for tok in tokens:
        if len(tok) < 2:
            continue
        h = int(hashlib.blake2b(tok.encode("utf-8"), digest_size=4).hexdigest(), 16)
        idx = h % dim
        vec[idx] += 1.0
    # Add bigrams for short technical phrase matching
    for i in range(len(tokens) - 1):
        bg = f"{tokens[i]}_{tokens[i+1]}"
        h = int(hashlib.blake2b(bg.encode("utf-8"), digest_size=4).hexdigest(), 16)
        vec[h % dim] += 1.2
    norm_val = math.sqrt(sum(v * v for v in vec))
    if norm_val > 0:
        vec = [v / norm_val for v in vec]
    return vec


def benchmark_ollama_raw(prompt: str = "Tóm tắt lợi ích của Cloud VPS trong 3 gạch đầu dòng.") -> Dict[str, Any]:
    """Đo tốc độ raw của Ollama: prefill, gen, token count, tok/s."""
    payload = {
        "model": OLLAMA_MODEL,
        "messages": [{"role": "user", "content": prompt}],
        "stream": False,
        "keep_alive": "30m",
        "options": {
            "temperature": 0.15,
            "num_ctx": 4096,
            "num_predict": 350,
        },
    }
    t0 = time.perf_counter()
    import requests

    resp = requests.post(OLLAMA_API_URL, json=payload, timeout=180)
    resp.raise_for_status()
    data = resp.json()
    wall_s = time.perf_counter() - t0

    prompt_tokens = data.get("prompt_eval_count", 0)
    output_tokens = data.get("eval_count", 0)
    prefill_s = data.get("prompt_eval_duration", 0) / 1e9
    gen_s = data.get("eval_duration", 0) / 1e9
    tps = (output_tokens / gen_s) if gen_s > 0 else 0.0

    return {
        "prompt_tokens": prompt_tokens,
        "output_tokens": output_tokens,
        "prefill_s": round(prefill_s, 3),
        "gen_s": round(gen_s, 3),
        "tok_per_s": round(tps, 2),
        "wall_s": round(wall_s, 3),
    }


def _save_and_print_summary(tag: str, results: list[dict], out_dir: Path | None = None) -> dict[str, Any]:
    total = len(results)
    latencies = [r["latency_ms"] for r in results if not r["error"]]
    sql_lats = [r["latency_ms"] for r in results if r["category"].startswith("sql") and not r["error"]]
    ctr_lats = [r["latency_ms"] for r in results if r["category"] == "sql_contracts" and not r["error"]]
    rag_lats = [r["latency_ms"] for r in results if r["category"].startswith("rag") and not r["error"]]
    ttfb_vals = [r["ttfb_ms"] for r in results if isinstance(r.get("ttfb_ms"), (int, float)) and r["ttfb_ms"] > 0]
    ptok_vals = [r["prompt_tokens"] for r in results if isinstance(r.get("prompt_tokens"), (int, float)) and r["prompt_tokens"] > 0]

    kw_acc = round(sum(1 for r in results if r["kw_ok"]) / total * 100, 2) if total else 0.0
    bleed_cases = [r for r in results if r["category"] == "multi_turn_bleed"]
    bleed_acc = round(sum(1 for r in bleed_cases if r["no_bleed"]) / len(bleed_cases) * 100, 2) if bleed_cases else 100.0
    faith_cases = [r for r in results if r["faithfulness_ok"] is not None]
    faith_acc = round(sum(1 for r in faith_cases if r["faithfulness_ok"]) / len(faith_cases) * 100, 2) if faith_cases else 100.0

    route_checked = [r for r in results if r["route_ok"] is not None]
    route_acc = round(sum(1 for r in route_checked if r["route_ok"]) / len(route_checked) * 100, 2) if route_checked else 0.0

    recall_checked = [r for r in results if r["recall_at_3"] is not None]
    recall_at_3 = round(sum(1 for r in recall_checked if r["recall_at_3"]) / len(recall_checked) * 100, 2) if recall_checked else 0.0

    # Rate summaries use percentages like legacy recall_at_3. MRR and nDCG are unit scores.
    metrics = {}
    for key in retrieval_metrics([], []):
        values = [r[key] for r in recall_checked if r.get(key) is not None]
        scale = 1 if key in ("mrr", "ndcg_at_3") else 100
        metrics[key] = round(statistics.mean(values) * scale, 4) if values else 0.0
    metrics["hit_rate_at_3"] = recall_at_3
    summary = {
        **metrics,
        "phase_timings": summarize_phases(results),
        "tag": tag,
        "timestamp": datetime.now().isoformat(timespec="seconds"),
        "total_cases": total,
        "error_count": sum(1 for r in results if r["error"]),
        "routing_accuracy": route_acc,
        "recall_at_3": recall_at_3,
        "keyword_accuracy": kw_acc,
        "faithfulness_rate": faith_acc,
        "no_bleed_accuracy": bleed_acc,
        "p50_ms": round(percentile(latencies, 50), 2),
        "p95_ms": round(percentile(latencies, 95), 2),
        "mean_ms": round(statistics.mean(latencies), 2) if latencies else 0.0,
        "sql_p95_ms": round(percentile(sql_lats, 95), 2),
        "contract_p95_ms": round(percentile(ctr_lats, 95), 2),
        "rag_p95_ms": round(percentile(rag_lats, 95), 2),
        "avg_ttfb_ms": round(statistics.mean(ttfb_vals), 2) if ttfb_vals else 0.0,
        "avg_prompt_tokens": round(statistics.mean(ptok_vals), 2) if ptok_vals else 0.0,
    }

    print("\n" + "=" * 68)
    print(f"BÁO CÁO TỔNG HỢP [{tag}] ({total} test cases)")
    print("=" * 68)
    print(f"- Routing Accuracy   : {summary['routing_accuracy']:.1f}% ({sum(1 for r in route_checked if r['route_ok'])}/{len(route_checked)})")
    print(f"- Retrieval Hit@3 : {summary['recall_at_3']:.1f}% ({sum(1 for r in recall_checked if r['recall_at_3'])}/{len(recall_checked)})")
    print(f"- Hit@1={summary['hit_rate_at_1']:.2f}% | True Recall@3={summary['true_recall_at_3']:.2f}% "
          f"| Precision@3={summary['precision_at_3']:.2f}% | MRR={summary['mrr']:.4f} | nDCG@3={summary['ndcg_at_3']:.4f}")
    print(f"- Keyword Accuracy   : {summary['keyword_accuracy']:.1f}%")
    print(f"- Faithfulness Rate  : {summary['faithfulness_rate']:.1f}%")
    print(f"- No-Bleed Accuracy  : {summary['no_bleed_accuracy']:.1f}%")
    print(f"- Overall Latency    : Mean={summary['mean_ms']:.1f}ms | P50={summary['p50_ms']:.1f}ms | P95={summary['p95_ms']:.1f}ms")
    print(f"- SQL / Contract P95 : SQL={summary['sql_p95_ms']:.1f}ms | Contract={summary['contract_p95_ms']:.1f}ms | RAG={summary['rag_p95_ms']:.1f}ms")
    if summary["avg_prompt_tokens"] > 0:
        print(f"- Avg Prompt Tokens  : {summary['avg_prompt_tokens']:.1f}")
    if summary["avg_ttfb_ms"] > 0:
        print(f"- Avg LLM TTFB       : {summary['avg_ttfb_ms']:.1f}ms")

    target_dir = out_dir or (PROJECT_ROOT / "backend" / "eval_results")
    target_dir.mkdir(parents=True, exist_ok=True)
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    csv_path = target_dir / f"eval_{tag}_{ts}.csv"
    json_path = target_dir / f"eval_{tag}_{ts}.json"

    with csv_path.open("w", newline="", encoding="utf-8-sig") as f:
        writer = csv.DictWriter(f, fieldnames=list(results[0].keys()))
        writer.writeheader()
        writer.writerows(results)

    json_path.write_text(
        json.dumps({"summary": summary, "results": results}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    print(f"\nĐã lưu chi tiết CSV : {csv_path}")
    print(f"Đã lưu chi tiết JSON: {json_path}")
    return summary


def run_eval_against_api(
    eval_file: Path,
    api_url: str,
    tag: str,
    model: str | None = None,
    mode: str | None = None,
) -> dict[str, Any]:
    import requests

    cases = json.loads(eval_file.read_text(encoding="utf-8"))
    results = []

    print(f"\n=== BẮT ĐẦU ĐÁNH GIÁ API [{tag}] ({len(cases)} test cases) ===")
    print(f"API: {api_url}\n")

    for i, case in enumerate(cases, 1):
        sess = requests.Session()
        error = ""
        resp_json: Dict[str, Any] = {}
        try:
            for turn in case.get("history") or []:
                if turn.get("role") == "user" and str(turn.get("content") or "").strip():
                    h_payload: dict[str, Any] = {"message": turn["content"]}
                    if model:
                        h_payload["model"] = model
                    if mode:
                        h_payload["modelMode"] = mode
                    sess.post(api_url, json=h_payload, timeout=120)

            payload: dict[str, Any] = {"message": case["question"]}
            if model:
                payload["model"] = model
            if mode:
                payload["modelMode"] = mode

            t0 = time.perf_counter()
            r = sess.post(api_url, json=payload, timeout=120)
            r.raise_for_status()
            resp_json = r.json()
            latency_ms = round((time.perf_counter() - t0) * 1000, 2)
        except Exception as e:
            error = str(e)
            latency_ms = 0.0

        answer = str(resp_json.get("reply") or resp_json.get("answer") or resp_json.get("response") or "")
        actual_route = str(
            resp_json.get("retrievalMode")
            or resp_json.get("intentType")
            or resp_json.get("route")
            or "unknown"
        ).lower()
        sources = resp_json.get("sources") or []
        validation = resp_json.get("validation") or {}
        phase_timings = resp_json.get("phaseTimings") or {}

        expected_route = case.get("expected_route", "").lower()
        route_ok = check_route_match(
            expected_route,
            actual_route,
            action=str(resp_json.get("action") or ""),
            action_status=resp_json.get("actionStatus"),
        )
        scores = retrieval_metrics(sources, case.get("expected_sources") or case.get("expected_source"))
        recall_ok = scores["hit_rate_at_3"]
        kw_ok = check_keywords(answer, case.get("expected_keywords", []))
        no_bleed = check_forbidden(answer, case.get("forbidden_keywords", []))
        violations = (validation.get("violations") or []) if isinstance(validation, dict) else []
        grounding_violations = {"ungrounded_price", "mismatched_spec", "fabricated_policy", "ungrounded_claim"}
        faith_ok = not any(v in grounding_violations for v in violations)

        row = {
            "id": case["id"],
            "category": case["category"],
            "expected_route": expected_route,
            "actual_route": actual_route,
            "route_ok": route_ok,
            **scores,
            "phase_timings": phase_timings,
            "recall_at_3": recall_ok,
            "kw_ok": kw_ok,
            "faithfulness_ok": faith_ok,
            "no_bleed": no_bleed,
            "latency_ms": latency_ms,
            "ttfb_ms": phase_timings.get("llm_ttfb_ms", 0),
            "prompt_tokens": 0,
            "error": error,
            "answer_preview": answer[:120].replace("\n", " "),
        }
        results.append(row)
        status = "OK" if (not error and kw_ok and no_bleed and (route_ok is not False) and (recall_ok is not False)) else "CHECK"
        print(f"[{i:02d}/{len(cases)}] {case['id']:<8} | {status:<5} | {latency_ms:7.1f}ms | route={actual_route:<16} | recall={str(recall_ok):<5} | bleed={no_bleed}")

    return _save_and_print_summary(tag, results)


def run_eval_offline(eval_file: Path, tag: str) -> dict[str, Any]:
    """
    Chạy đánh giá in-process trên InMemoryPostgres nạp sẵn:
    - 20 gói service_plans từ data/rag_seed/service_plans.csv
    - 2 hợp đồng mẫu HNSV260101 / HNSV260102
    - Toàn bộ 5 tệp 02_Data/raw/*.md đã chunk & tạo lexical vector 1024 chiều
    Đo chính xác Routing, SQL, Contract, Recall@3, No-Bleed, Faithfulness, P50/P95 & Prompt Tokens.
    """
    from backend.core.context_manager import estimate_tokens
    from backend.core.response_generator import build_system_prompt
    from backend.rag.chunking import split_pages_into_chunks
    from backend.services.chat_service import process_chat_message
    from backend.tests import InMemoryPostgres, patched_postgres

    cases = json.loads(eval_file.read_text(encoding="utf-8"))
    results: list[dict] = []

    fake_db = InMemoryPostgres()
    # Seed 2 sample contracts for sql_contracts eval
    fake_db.tables["customer_contracts"].extend(
        [
            {
                "contract_id": 1,
                "contract_code": "HNSV260101",
                "customer_name": "Công ty TNHH Mẫu A",
                "customer_phone": "0901234567",
                "customer_email": "a@example.vn",
                "plan_code": "VPS_B",
                "service_summary": "SSD Cloud VPS B - 2 vCPU, 1.5GB RAM",
                "start_date": "2026-01-01",
                "end_date": "2027-01-01",
                "billing_cycle": "yearly",
                "total_amount": 2160000,
                "status": "active",
                "notes": "Hợp đồng mẫu đánh giá offline",
            },
            {
                "contract_id": 2,
                "contract_code": "HNSV260102",
                "customer_name": "Công ty TNHH Mẫu B",
                "customer_phone": "0912345678",
                "customer_email": "b@example.vn",
                "plan_code": "CS_A",
                "service_summary": "SSD Cloud Server A - 6 vCPU, 6GB RAM",
                "start_date": "2026-02-01",
                "end_date": "2027-02-01",
                "billing_cycle": "yearly",
                "total_amount": 13908000,
                "status": "expiring_soon",
                "notes": "",
            },
        ]
    )

    # Seed all 5 raw markdown documents with chunking & hashed lexical vectors
    raw_dir = PROJECT_ROOT / "02_Data" / "raw"
    doc_id = 1
    chunk_id = 1
    for md_path in sorted(raw_dir.glob("*.md")):
        text = md_path.read_text(encoding="utf-8")
        fake_db.tables["rag_documents"].append(
            {
                "document_id": doc_id,
                "file_name": md_path.name,
                "file_path": str(md_path),
                "status": "approved",
                "uploaded_at": "2026-12-25T00:00:00+00:00",
            }
        )
        chunks = split_pages_into_chunks([{"page": 1, "text": text}])
        from backend.nlp.text_normalizer import strip_vietnamese_tones

        for c_idx, ch in enumerate(chunks, start=1):
            c_text = ch["text"]
            fake_db.tables["rag_chunks"].append(
                {
                    "chunk_id": chunk_id,
                    "document_id": doc_id,
                    "chunk_index": c_idx,
                    "source_page": ch.get("page") or 1,
                    "chunk_content": c_text,
                    "search_text_norm": strip_vietnamese_tones(c_text).lower(),
                    "embedding_json": _hashed_lexical_embedding(c_text),
                }
            )
            chunk_id += 1
        doc_id += 1

    print(f"\n=== BẮT ĐẦU ĐÁNH GIÁ OFFLINE [{tag}] ({len(cases)} test cases) ===")
    print(f"Đã nạp: {len(fake_db.tables['service_plans'])} gói SQL | {len(fake_db.tables['customer_contracts'])} hợp đồng | {len(fake_db.tables['rag_documents'])} tài liệu RAG ({len(fake_db.tables['rag_chunks'])} chunks)\n")

    with (
        patched_postgres(fake_db),
        patch("backend.rag.embedding.create_embedding", side_effect=_hashed_lexical_embedding),
        patch("backend.rag.retriever.create_embedding", side_effect=_hashed_lexical_embedding),
        patch("backend.core.response_generator._probe_ollama_tags", return_value=None),
    ):
        for i, case in enumerate(cases, 1):
            token = f"eval-{case['id']}-{i:03d}"
            error = ""
            resp_json: dict[str, Any] = {}
            t0 = time.perf_counter()
            try:
                for turn in case.get("history") or []:
                    if turn.get("role") == "user" and str(turn.get("content") or "").strip():
                        process_chat_message(token, turn["content"])
                t0 = time.perf_counter()
                resp_json = process_chat_message(token, case["question"])
            except Exception as exc:
                error = f"{type(exc).__name__}: {exc}"
            latency_ms = round((time.perf_counter() - t0) * 1000, 2)

            answer = str(resp_json.get("reply") or resp_json.get("answer") or "")
            actual_route = str(resp_json.get("retrievalMode") or resp_json.get("intentType") or "unknown").lower()
            sources = resp_json.get("sources") or []
            validation = resp_json.get("validation") or {}
            phase_timings = resp_json.get("phaseTimings") or {}

            # Estimate system prompt size for compression tracking
            prompt_tokens_est = 0
            try:
                from backend.core.context_manager import load_context
                from backend.core.dialogue_manager import decide_action
                from backend.nlp import classify_intent, extract_entities

                c_ctx = load_context(token)
                c_int = classify_intent(case["question"], history=c_ctx.recent_messages)
                c_ent = extract_entities(case["question"], history=c_ctx.recent_messages)
                c_dec = decide_action(case["question"], c_ctx, c_int, c_ent)
                sys_prompt = build_system_prompt(c_ctx, c_int, c_ent, c_dec)
                prompt_tokens_est = estimate_tokens(sys_prompt)
            except Exception:
                prompt_tokens_est = 0

            expected_route = case.get("expected_route", "").lower()
            route_ok = check_route_match(
                expected_route,
                actual_route,
                action=str(resp_json.get("action") or ""),
                action_status=resp_json.get("actionStatus"),
            )
            scores = retrieval_metrics(sources, case.get("expected_sources") or case.get("expected_source"))
            recall_ok = scores["hit_rate_at_3"]
            kw_ok = check_keywords(answer, case.get("expected_keywords", []))
            no_bleed = check_forbidden(answer, case.get("forbidden_keywords", []))
            violations = (validation.get("violations") or []) if isinstance(validation, dict) else []
            grounding_violations = {"ungrounded_price", "mismatched_spec", "fabricated_policy", "ungrounded_claim"}
            faith_ok = not any(v in grounding_violations for v in violations)

            row = {
                "id": case["id"],
                "category": case["category"],
                "expected_route": expected_route,
                "actual_route": actual_route,
                "route_ok": route_ok,
                **scores,
                "phase_timings": phase_timings,
                "recall_at_3": recall_ok,
                "kw_ok": kw_ok,
                "faithfulness_ok": faith_ok,
                "no_bleed": no_bleed,
                "latency_ms": latency_ms,
                "ttfb_ms": phase_timings.get("llm_ttfb_ms", 0),
                "prompt_tokens": prompt_tokens_est,
                "error": error,
                "answer_preview": answer[:120].replace("\n", " "),
            }
            results.append(row)
            status = "OK" if (not error and kw_ok and no_bleed and (route_ok is not False) and (recall_ok is not False)) else "CHECK"
            print(f"[{i:02d}/{len(cases)}] {case['id']:<8} | {status:<5} | {latency_ms:6.1f}ms | route={actual_route:<16} | recall={str(recall_ok):<5} | bleed={no_bleed}")

    return _save_and_print_summary(tag, results)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Evaluate Local-AI-RAG-Chatbot (168winwin)")
    parser.add_argument("--eval-file", default=str(PROJECT_ROOT / "backend" / "eval_set.json"), help="Đường dẫn file eval_set.json")
    parser.add_argument("--api-url", default=CHATBOT_API_URL, help="Endpoint FastAPI chatbot")
    parser.add_argument("--tag", default="baseline", help="Nhãn lần chạy (vd: baseline_opt01, after_opt08)")
    parser.add_argument("--model", default=None, help="Tên model Ollama cần test A/B (vd: qwen2.5:3b)")
    parser.add_argument("--mode", default=None, help="Chế độ model: base hoặc finetuned")
    parser.add_argument("--offline", action="store_true", help="Chạy benchmark in-process trên InMemoryPostgres (không cần Docker/Ollama)")
    parser.add_argument("--ollama-only", action="store_true", help="Chỉ đo tốc độ raw của Ollama")
    parser.add_argument("--record-db", action="store_true")
    args = parser.parse_args()

    if args.ollama_only:
        print("Đang đo tốc độ raw của Ollama...")
        metrics = benchmark_ollama_raw()
        print(json.dumps(metrics, indent=2, ensure_ascii=False))
    elif args.offline:
        metrics = run_eval_offline(Path(args.eval_file), args.tag)
    else:
        metrics = run_eval_against_api(Path(args.eval_file), args.api_url, args.tag, model=args.model, mode=args.mode)
    if args.record_db:
        record_summary(metrics, dataset_name=Path(args.eval_file).name)

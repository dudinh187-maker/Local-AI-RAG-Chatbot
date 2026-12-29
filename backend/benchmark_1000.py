from __future__ import annotations

import argparse
import concurrent.futures
import csv
import json
import math
import statistics
import threading
import time
from datetime import datetime
from pathlib import Path
from typing import Any

import requests
from requests.adapters import HTTPAdapter

PROJECT_ROOT = Path(__file__).resolve().parents[1]


def percentile(values: list[float], p: float) -> float:
    if not values:
        return 0.0
    s = sorted(values)
    k = (len(s) - 1) * (p / 100.0)
    lo = math.floor(k)
    hi = min(lo + 1, len(s) - 1)
    frac = k - lo
    return round(s[lo] * (1.0 - frac) + s[hi] * frac, 2)


def check_route(expected: str, actual: str, action: str, action_status: dict | None) -> bool:
    exp = (expected or "").lower()
    act = (actual or "").lower()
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


def benchmark_raw_ollama(ollama_url: str = "http://127.0.0.1:11434", model: str = "qwen2.5:3b") -> dict[str, Any]:
    t0 = time.perf_counter()
    resp = requests.post(
        f"{ollama_url.rstrip('/')}/api/chat",
        json={
            "model": model,
            "messages": [{"role": "user", "content": "Tóm tắt lợi ích của Cloud VPS trong 3 ý ngắn."}],
            "stream": False,
            "keep_alive": "60m",
            "options": {"temperature": 0, "num_ctx": 2560, "num_predict": 160},
        },
        timeout=120,
    )
    resp.raise_for_status()
    data = resp.json()
    wall_s = time.perf_counter() - t0
    pt = int(data.get("prompt_eval_count") or 0)
    ot = int(data.get("eval_count") or 0)
    prefill_s = float(data.get("prompt_eval_duration") or 0) / 1e9
    gen_s = float(data.get("eval_duration") or 0) / 1e9
    tps = round(ot / gen_s, 2) if gen_s > 0 else 0.0
    return {
        "model": model,
        "prompt_tokens": pt,
        "output_tokens": ot,
        "prefill_s": round(prefill_s, 3),
        "gen_s": round(gen_s, 3),
        "tok_per_s": tps,
        "wall_s": round(wall_s, 3),
    }


def summarize_results(
    results: list[dict[str, Any]],
    *,
    tag: str,
    concurrency: int,
    wall_s: float,
    raw_ollama: dict[str, Any] | None = None,
) -> dict[str, Any]:
    total = len(results)
    ok_rows = [r for r in results if r["http_status"] == 200]
    err_rows = [r for r in results if r["http_status"] != 200]
    all_lats = [r["latency_ms"] for r in ok_rows]
    cache_lats = [r["latency_ms"] for r in ok_rows if r["is_cache_hit"]]
    llm_lats = [r["latency_ms"] for r in ok_rows if r["gen_method"] == "ollama" and not r["is_cache_hit"]]
    det_lats = [r["latency_ms"] for r in ok_rows if r["gen_method"] == "deterministic" and not r["is_cache_hit"]]
    fallback_lats = [
        r["latency_ms"]
        for r in ok_rows
        if r["gen_method"] == "deterministic_fallback" and not r["is_cache_hit"]
    ]
    other_cold_lats = [
        r["latency_ms"]
        for r in ok_rows
        if not r["is_cache_hit"]
        and r["gen_method"] not in ("ollama", "deterministic", "deterministic_fallback")
    ]
    cold_llm_attempted_lats = llm_lats + fallback_lats
    ttfb_vals = [
        r["llm_ttfb_ms"]
        for r in ok_rows
        if r["gen_method"] == "ollama" and not r["is_cache_hit"] and r["llm_ttfb_ms"] > 0
    ]

    by_cat: dict[str, dict[str, Any]] = {}
    for cat in sorted({r["category"] for r in results}):
        crows = [r for r in ok_rows if r["category"] == cat]
        clats = [r["latency_ms"] for r in crows]
        by_cat[cat] = {
            "count": len(crows),
            "p50_ms": percentile(clats, 50),
            "p95_ms": percentile(clats, 95),
            "mean_ms": round(statistics.mean(clats), 2) if clats else 0.0,
            "route_acc": round(sum(1 for r in crows if r["route_ok"]) / max(len(crows), 1) * 100, 2),
            "kw_acc": round(sum(1 for r in crows if r["kw_ok"]) / max(len(crows), 1) * 100, 2),
            "faith_acc": round(sum(1 for r in crows if r["faith_ok"]) / max(len(crows), 1) * 100, 2),
            "cache_hits": sum(1 for r in crows if r["is_cache_hit"]),
            "llm_calls": sum(1 for r in crows if r["gen_method"] == "ollama" and not r["is_cache_hit"]),
            "fallback_calls": sum(
                1 for r in crows if r["gen_method"] == "deterministic_fallback" and not r["is_cache_hit"]
            ),
            "other_calls": sum(
                1
                for r in crows
                if not r["is_cache_hit"]
                and r["gen_method"] not in ("ollama", "deterministic", "deterministic_fallback")
            ),
        }

    phase_avg = {
        k: round(statistics.mean([r[k] for r in ok_rows]), 2) if ok_rows else 0.0
        for k in ("nlu_ms", "sql_ms", "embed_ms", "retrieval_ms", "llm_ttfb_ms", "llm_gen_ms", "validator_ms")
    }

    return {
        "tag": tag,
        "timestamp": datetime.now().isoformat(timespec="seconds"),
        "total_requests": total,
        "http_200": len(ok_rows),
        "errors": len(err_rows),
        "concurrency": concurrency,
        "wall_seconds": wall_s,
        "throughput_rps": round(total / max(wall_s, 0.01), 2),
        "overall_mean_ms": round(statistics.mean(all_lats), 2) if all_lats else 0.0,
        "overall_p50_ms": percentile(all_lats, 50),
        "overall_p90_ms": percentile(all_lats, 90),
        "overall_p95_ms": percentile(all_lats, 95),
        "overall_p99_ms": percentile(all_lats, 99),
        "overall_max_ms": round(max(all_lats), 2) if all_lats else 0.0,
        "cache_hit_count": len(cache_lats),
        "cache_hit_p50_ms": percentile(cache_lats, 50),
        "cache_hit_p95_ms": percentile(cache_lats, 95),
        "deterministic_count": len(det_lats),
        "deterministic_p50_ms": percentile(det_lats, 50),
        "deterministic_p95_ms": percentile(det_lats, 95),
        "cold_llm_count": len(llm_lats),
        "cold_llm_p50_ms": percentile(llm_lats, 50),
        "cold_llm_p95_ms": percentile(llm_lats, 95),
        "cold_llm_avg_ttfb_ms": round(statistics.mean(ttfb_vals), 2) if ttfb_vals else 0.0,
        "cold_fallback_count": len(fallback_lats),
        "cold_fallback_p50_ms": percentile(fallback_lats, 50),
        "cold_fallback_p95_ms": percentile(fallback_lats, 95),
        "other_cold_count": len(other_cold_lats),
        "cold_llm_attempted_count": len(cold_llm_attempted_lats),
        "cold_llm_attempted_p50_ms": percentile(cold_llm_attempted_lats, 50),
        "cold_llm_attempted_p95_ms": percentile(cold_llm_attempted_lats, 95),
        "routing_accuracy": round(sum(1 for r in ok_rows if r["route_ok"]) / max(len(ok_rows), 1) * 100, 2),
        "keyword_accuracy": round(sum(1 for r in ok_rows if r["kw_ok"]) / max(len(ok_rows), 1) * 100, 2),
        "faithfulness_rate": round(sum(1 for r in ok_rows if r["faith_ok"]) / max(len(ok_rows), 1) * 100, 2),
        "phase_averages_ms": phase_avg,
        "raw_ollama": raw_ollama,
        "by_category": by_cat,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Live 1000-dataset benchmark for 168winwin RAG Chatbot")
    parser.add_argument("--eval-file", default=str(PROJECT_ROOT / "backend" / "eval_set_1000.json"))
    parser.add_argument("--api-url", default="http://127.0.0.1:3001/api/chat")
    parser.add_argument("--concurrency", type=int, default=8)
    parser.add_argument("--tag", default="live_1000_laptop4gb")
    parser.add_argument("--skip-ollama-raw", action="store_true")
    args = parser.parse_args()

    base_url = args.api_url.rsplit("/api/", 1)[0]
    health = requests.get(f"{base_url}/api/health", timeout=10).json()
    print("Health check:", json.dumps({
        "ok": health.get("ok"),
        "ragConnected": health.get("ragConnected"),
        "ollamaAvailable": (health.get("ollama") or {}).get("available"),
        "generationModel": health.get("generationModel"),
        "dbAvailable": ((health.get("diagnostics") or {}).get("postgresBridge") or {}).get("available"),
    }, ensure_ascii=False))

    raw_ollama = None
    if not args.skip_ollama_raw:
        active_model = str(health.get("generationModel") or "qwen2.5:3b")
        print(f"Warming up & measuring raw Ollama speed ({active_model})...")
        raw_ollama = benchmark_raw_ollama(model=active_model)
        print("Raw Ollama:", json.dumps(raw_ollama, ensure_ascii=False))

    cases = json.loads(Path(args.eval_file).read_text(encoding="utf-8"))
    total = len(cases)
    print(f"\nStarting live benchmark: {total} requests | concurrency={args.concurrency} -> {args.api_url}")

    thread_local = threading.local()

    def get_session() -> requests.Session:
        sess = getattr(thread_local, "session", None)
        if sess is None:
            sess = requests.Session()
            adapter = HTTPAdapter(pool_connections=16, pool_maxsize=16)
            sess.mount("http://", adapter)
            thread_local.session = sess
        return sess

    results: list[dict[str, Any]] = []
    lock = threading.Lock()
    done_count = {"n": 0}
    wall_t0 = time.perf_counter()

    def run_one(case: dict[str, Any]) -> dict[str, Any]:
        sess = get_session()
        cid = case["id"]
        cookies = {"customer_chat_session": f"bench1k-{cid}"}
        t0 = time.perf_counter()
        err = ""
        status_code = 0
        resp_json: dict[str, Any] = {}
        try:
            r = sess.post(
                args.api_url,
                json={"message": case["question"]},
                cookies=cookies,
                timeout=90,
            )
            status_code = r.status_code
            if r.status_code == 200:
                resp_json = r.json()
            else:
                err = f"HTTP {r.status_code}: {r.text[:120]}"
        except Exception as exc:
            err = f"{type(exc).__name__}: {exc}"
        lat_ms = round((time.perf_counter() - t0) * 1000, 2)

        reply = str(resp_json.get("reply") or resp_json.get("answer") or "")
        actual_route = str(resp_json.get("retrievalMode") or resp_json.get("intentType") or "unknown").lower()
        action = str(resp_json.get("action") or "")
        action_status = resp_json.get("actionStatus") or {}
        gen_method = str((resp_json.get("modelInfo") or {}).get("generationMethod") or "unknown")
        validation = resp_json.get("validation") or {}
        violations = (validation.get("violations") or []) if isinstance(validation, dict) else []
        grounding_violations = {"ungrounded_price", "mismatched_spec", "fabricated_policy", "ungrounded_claim"}
        faith_ok = not any(v in grounding_violations for v in violations)
        pt = resp_json.get("phaseTimings") or {}

        exp_kws = case.get("expected_keywords") or []
        kw_ok = True if not exp_kws else any(k.lower() in reply.lower() for k in exp_kws)
        route_ok = check_route(case.get("expected_route", ""), actual_route, action, action_status)

        row = {
            "id": cid,
            "category": case["category"],
            "http_status": status_code,
            "latency_ms": lat_ms,
            "expected_route": case.get("expected_route", ""),
            "actual_route": actual_route,
            "action": action,
            "gen_method": gen_method,
            "is_cache_hit": actual_route.endswith("-cache"),
            "route_ok": route_ok,
            "kw_ok": kw_ok,
            "faith_ok": faith_ok,
            "nlu_ms": pt.get("nlu_ms", 0),
            "sql_ms": pt.get("sql_ms", 0),
            "embed_ms": pt.get("embed_ms", 0),
            "retrieval_ms": pt.get("retrieval_ms", 0),
            "llm_ttfb_ms": pt.get("llm_ttfb_ms", 0),
            "llm_gen_ms": pt.get("llm_gen_ms", 0),
            "validator_ms": pt.get("validator_ms", 0),
            "error": err,
        }
        with lock:
            done_count["n"] += 1
            if done_count["n"] % 100 == 0 or done_count["n"] == total:
                elapsed = time.perf_counter() - wall_t0
                print(f"  Progress: {done_count['n']}/{total} ({elapsed:.1f}s, {done_count['n']/max(elapsed,0.01):.1f} req/s)")
        return row

    with concurrent.futures.ThreadPoolExecutor(max_workers=max(1, args.concurrency)) as pool:
        results = list(pool.map(run_one, cases))

    wall_s = round(time.perf_counter() - wall_t0, 2)
    summary = summarize_results(
        results,
        tag=args.tag,
        concurrency=args.concurrency,
        wall_s=wall_s,
        raw_ollama=raw_ollama,
    )
    phase_avg = summary["phase_averages_ms"]
    by_cat = summary["by_category"]

    print("\n" + "=" * 72)
    print(f"LIVE BENCHMARK 1,000 DATASET [{args.tag}]")
    print("=" * 72)
    print(f"HTTP 200 OK      : {summary['http_200']}/{total} (errors={summary['errors']})")
    print(f"Wall Time / RPS  : {wall_s:.2f}s | {summary['throughput_rps']:.2f} req/s (concurrency={args.concurrency})")
    print(f"Overall Latency  : Mean={summary['overall_mean_ms']:.1f}ms | P50={summary['overall_p50_ms']:.1f}ms | P90={summary['overall_p90_ms']:.1f}ms | P95={summary['overall_p95_ms']:.1f}ms | P99={summary['overall_p99_ms']:.1f}ms | Max={summary['overall_max_ms']:.1f}ms")
    print(f"Cache Hits       : {summary['cache_hit_count']} | P50={summary['cache_hit_p50_ms']:.1f}ms | P95={summary['cache_hit_p95_ms']:.1f}ms")
    print(f"Deterministic    : {summary['deterministic_count']} | P50={summary['deterministic_p50_ms']:.1f}ms | P95={summary['deterministic_p95_ms']:.1f}ms")
    print(f"Cold Ollama LLM  : {summary['cold_llm_count']} | P50={summary['cold_llm_p50_ms']:.1f}ms | P95={summary['cold_llm_p95_ms']:.1f}ms | Avg TTFB={summary['cold_llm_avg_ttfb_ms']:.1f}ms")
    print(f"Cold Fallback    : {summary['cold_fallback_count']} | P50={summary['cold_fallback_p50_ms']:.1f}ms | P95={summary['cold_fallback_p95_ms']:.1f}ms | Attempted={summary['cold_llm_attempted_count']} (P50={summary['cold_llm_attempted_p50_ms']:.1f}ms P95={summary['cold_llm_attempted_p95_ms']:.1f}ms) | OtherCold={summary['other_cold_count']}")
    print(f"Accuracy / Safe  : Routing={summary['routing_accuracy']:.2f}% | Keyword={summary['keyword_accuracy']:.2f}% | Faithfulness={summary['faithfulness_rate']:.2f}%")
    print(f"Phase Avg (ms)   : {json.dumps(phase_avg)}")
    print("\nBy category:")
    for cat, stats in by_cat.items():
        print(f"  - {cat:<22} n={stats['count']:<3} P50={stats['p50_ms']:6.1f}ms P95={stats['p95_ms']:7.1f}ms route={stats['route_acc']:5.1f}% kw={stats['kw_acc']:5.1f}% faith={stats['faith_acc']:5.1f}% cache={stats['cache_hits']} llm={stats['llm_calls']} fb={stats['fallback_calls']}")

    out_dir = PROJECT_ROOT / "backend" / "eval_results"
    out_dir.mkdir(parents=True, exist_ok=True)
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    csv_path = out_dir / f"benchmark_{args.tag}_{ts}.csv"
    json_path = out_dir / f"benchmark_{args.tag}_{ts}.json"
    if results:
        with csv_path.open("w", newline="", encoding="utf-8-sig") as f:
            writer = csv.DictWriter(f, fieldnames=list(results[0].keys()))
            writer.writeheader()
            writer.writerows(results)
    else:
        csv_path.write_text("", encoding="utf-8-sig")
    json_path.write_text(json.dumps({"summary": summary, "results": results}, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\nSaved CSV : {csv_path}")
    print(f"Saved JSON: {json_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

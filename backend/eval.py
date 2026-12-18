import argparse
import csv
import json
import math
import os
import statistics
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List

import requests

# ====== CẤU HÌNH MẶC ĐỊNH ======
CHATBOT_API_URL = os.getenv("CHATBOT_API_URL", "http://127.0.0.1:3001/api/chat")
OLLAMA_API_URL = os.getenv("OLLAMA_URL", "http://127.0.0.1:11434").rstrip("/") + "/api/chat"
OLLAMA_MODEL = (os.getenv("GENERATION_MODEL") or "qwen2.5:7b").strip() or "qwen2.5:7b"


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


def run_eval_against_api(eval_file: Path, api_url: str, tag: str) -> None:
    cases = json.loads(eval_file.read_text(encoding="utf-8"))
    results = []

    print(f"\n=== BẮT ĐẦU ĐÁNH GIÁ [{tag}] ({len(cases)} test cases) ===")
    print(f"API: {api_url}\n")

    for i, case in enumerate(cases, 1):
        payload = {
            "message": case["question"],
            "history": case.get("history", []),
        }
        t0 = time.perf_counter()
        error = ""
        resp_json: Dict[str, Any] = {}
        try:
            r = requests.post(api_url, json=payload, timeout=120)
            r.raise_for_status()
            resp_json = r.json()
        except Exception as e:
            error = str(e)
        latency_s = time.perf_counter() - t0

        answer = str(resp_json.get("reply") or resp_json.get("answer") or resp_json.get("response") or "")
        actual_route = str(
            resp_json.get("retrievalMode")
            or resp_json.get("intentType")
            or resp_json.get("route")
            or resp_json.get("source_type")
            or "unknown"
        ).lower()
        meta = resp_json.get("metrics") or resp_json.get("meta") or {}

        # Kiểm tra độ chính xác
        expected_route = case.get("expected_route", "").lower()
        route_ok = (expected_route in actual_route) if actual_route != "unknown" else None
        kw_ok = check_keywords(answer, case.get("expected_keywords", []))
        no_bleed = check_forbidden(answer, case.get("forbidden_keywords", []))

        row = {
            "id": case["id"],
            "category": case["category"],
            "expected_route": expected_route,
            "actual_route": actual_route,
            "route_ok": route_ok,
            "kw_ok": kw_ok,
            "no_bleed": no_bleed,
            "latency_s": round(latency_s, 3),
            "prompt_tokens": meta.get("prompt_tokens", ""),
            "output_tokens": meta.get("output_tokens", ""),
            "prefill_s": meta.get("prefill_s", ""),
            "gen_s": meta.get("gen_s", ""),
            "tok_per_s": meta.get("tok_per_s", ""),
            "error": error,
            "answer_preview": answer[:120].replace("\n", " "),
        }
        results.append(row)

        status = "OK" if (not error and kw_ok and no_bleed and (route_ok is not False)) else "CHECK"
        print(f"[{i:02d}/{len(cases)}] {case['id']:<8} | {status:<5} | {latency_s:6.2f}s | kw={kw_ok} | bleed_ok={no_bleed}")

    # ====== TỔNG HỢP CHỈ SỐ ======
    latencies = [r["latency_s"] for r in results if not r["error"]]
    sql_lats = [r["latency_s"] for r in results if r["category"].startswith("sql") and not r["error"]]
    rag_lats = [r["latency_s"] for r in results if r["category"].startswith("rag") and not r["error"]]
    kw_acc = sum(1 for r in results if r["kw_ok"]) / len(results) * 100
    bleed_cases = [r for r in results if r["category"] == "multi_turn_bleed"]
    bleed_acc = (sum(1 for r in bleed_cases if r["no_bleed"]) / len(bleed_cases) * 100) if bleed_cases else 100.0

    route_checked = [r for r in results if r["route_ok"] is not None]
    route_acc = (sum(1 for r in route_checked if r["route_ok"]) / len(route_checked) * 100) if route_checked else None

    print("\n" + "=" * 60)
    print(f"BÁO CÁO TỔNG HỢP [{tag}]")
    print("=" * 60)
    print(f"- Keyword Accuracy : {kw_acc:.1f}%")
    print(f"- No-Bleed Accuracy: {bleed_acc:.1f}%")
    if route_acc is not None:
        print(f"- Routing Accuracy : {route_acc:.1f}%")
    if latencies:
        print(f"- Total Latency    : Mean={statistics.mean(latencies):.2f}s | P95={percentile(latencies, 95):.2f}s")
    if sql_lats:
        print(f"- SQL Latency      : Mean={statistics.mean(sql_lats):.2f}s | P95={percentile(sql_lats, 95):.2f}s")
    if rag_lats:
        print(f"- RAG Latency      : Mean={statistics.mean(rag_lats):.2f}s | P95={percentile(rag_lats, 95):.2f}s")

    # Lưu CSV & JSON
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    out_dir = Path("eval_results")
    out_dir.mkdir(exist_ok=True)
    csv_path = out_dir / f"eval_{tag}_{ts}.csv"
    with csv_path.open("w", newline="", encoding="utf-8-sig") as f:
        writer = csv.DictWriter(f, fieldnames=list(results[0].keys()))
        writer.writeheader()
        writer.writerows(results)
    print(f"\nĐã lưu chi tiết tại: {csv_path}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Evaluate Local-AI-RAG-Chatbot")
    parser.add_argument("--eval-file", default="eval_set.json", help="Đường dẫn file eval_set.json")
    parser.add_argument("--api-url", default=CHATBOT_API_URL, help="Endpoint FastAPI chatbot")
    parser.add_argument("--tag", default="baseline", help="Nhãn lần chạy (vd: baseline, topk3_tuned)")
    parser.add_argument("--ollama-only", action="store_true", help="Chỉ đo tốc độ raw của Ollama")
    args = parser.parse_args()

    if args.ollama_only:
        print("Đang đo tốc độ raw của Ollama...")
        metrics = benchmark_ollama_raw()
        print(json.dumps(metrics, indent=2, ensure_ascii=False))
    else:
        run_eval_against_api(Path(args.eval_file), args.api_url, args.tag)
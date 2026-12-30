"""Offline by default. Live ablations require PostgreSQL with pgvector and the backend embedder."""
from __future__ import annotations

import argparse
import csv
import json
import math
import os
import re
import statistics
import sys
import time
import unicodedata
from collections import Counter
from itertools import combinations
from pathlib import Path
from urllib.request import Request, urlopen

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from backend.eval import check_route_match, ir_metrics, percentile

MODES = ("fts_only", "vector_only", "hybrid_rrf", "hybrid_rrf_boost")
QUESTIONS = {
    "01": "Peering và BGP giúp tối ưu đường truyền như thế nào?",
    "02": "WAF chống DDoS tầng ứng dụng ra sao?",
    "03": "Cấu hình DNS và chứng chỉ TLS thế nào?",
    "04": "Triển khai container Docker với Kubernetes trên cloud?",
    "05": "Tối ưu truy vấn cơ sở dữ liệu trên VPS thế nào?",
    "06": "Cấu hình SPF DKIM DMARC để thư không vào spam?",
    "07": "RPO và RTO trong kế hoạch khôi phục thảm họa là gì?",
    "08": "Quản lý lifecycle cho object storage S3 thế nào?",
    "09": "Dùng CUDA trên GPU cho AI inference như thế nào?",
    "10": "Giám sát máy chủ với Prometheus và Grafana ra sao?",
}


def load_env():
    path = ROOT / ".env"
    if not path.exists():
        return
    try:
        from dotenv import load_dotenv
    except ImportError:
        for line in path.read_text(encoding="utf-8-sig").splitlines():
            key, sep, value = line.removeprefix("export ").partition("=")
            if sep and key.strip().isidentifier():
                os.environ.setdefault(key.strip(), value.split(" #")[0].strip().strip("'\""))
    else:
        load_dotenv(path)


def normalize(text):
    return " ".join(unicodedata.normalize("NFC", text).casefold().split())


def words(text):
    return re.findall(r"[^\W_]+", normalize(text))


def trigrams(text):
    text = normalize(text)
    return (text[i:i + 3] for i in range(len(text) - 2))


def corpus(root):
    return sorted((root / "02_Data/raw").glob("*.md")) + sorted(
        (root / "02_Data/clean_scale_datasets/rag_docs").glob("*.md"))


def unit(counts):
    norm = math.sqrt(sum(x*x for x in counts.values())) or 1
    return {term: value / norm for term, value in counts.items()}


def cosine(a, b):
    return sum(v * b.get(term, 0) for term, v in a.items())


def pg_duplicates(names):
    from backend.database import connection as db_conn
    with db_conn.get_connection() as conn, conn.cursor() as cur:
        cur.execute("""
            WITH docs AS (
                SELECT d.file_name, avg(c.embedding) AS vec
                FROM rag_documents d JOIN rag_chunks c USING(document_id)
                WHERE d.status='approved' AND d.file_name=ANY(%s) AND c.embedding IS NOT NULL
                GROUP BY d.file_name
            )
            SELECT a.file_name,b.file_name,1-(a.vec <=> b.vec)
            FROM docs a JOIN docs b ON a.file_name < b.file_name
            WHERE 1-(a.vec <=> b.vec) > 0.90
        """, (list(names),))
        return cur.fetchall()


def data_hygiene(root=ROOT, live=False):
    paths = corpus(root)
    seed = root / "data/rag_seed/service_plans.csv"
    findings, vectors = [], {}
    rules = {
        "vietnix": r"vietnix",
        "gcn": r"\bgcn\b",
        "mojibake": r"�|Ã[\x80-¿]|Â[\x80-¿]|á[º»]|Ä[‘’ƒ]|Æ[°¡]|â€",
        "vat": r"\b(?:đã )?(?:bao gồm cả|bao gồm|gồm|bao) (?:thuế )?vat|vat\s*[:_-]?\s*đã (?:bao )?gồm",
        "backup": r"15\s*ngày\s*(?:/|mỗi)\s*lần",
    }
    for path in [*paths, seed]:
        name = str(path.relative_to(root))
        if not path.exists():
            findings.append(dict(file=name, issue="missing"))
            continue
        for brand in ("vietnix", "gcn"):
            if re.search(rules[brand], path.stem.replace("_", " "), re.I):
                findings.append(dict(file=name, issue=brand, location="filename"))
        try:
            text = path.read_text(encoding="utf-8-sig")
        except UnicodeDecodeError:
            findings.append(dict(file=name, issue="invalid_utf8"))
            text = path.read_text(encoding="utf-8", errors="replace")
        for number, line in enumerate(text.splitlines(), 1):
            for issue, pattern in rules.items():
                value = line
                if issue == "vat":
                    value = re.sub(r"(?:chưa|không) (?:bao )?gồm", "", normalize(line.replace("*", "")))
                if re.search(pattern, value, 0 if issue == "mojibake" else re.I):
                    historical = issue == "backup" and "đã được thay thế" in normalize(line)
                    start = max(0, line.find("15") - 70) if issue == "backup" else 0
                    findings.append(dict(file=name, line=number, issue=issue, historical=historical,
                                         excerpt=line[start:start + 200]))
        if path != seed:
            vectors[path.name] = unit(Counter(words(text)))
    pairs = pg_duplicates(vectors) if live else (
        (a, b, cosine(vectors[a], vectors[b])) for a, b in combinations(vectors, 2))
    return dict(documents=len(paths), findings=findings, method="pgvector" if live else "bow",
                near_duplicates=[dict(left=a, right=b, score=float(s)) for a, b, s in pairs if s > .90])


class Index:
    def __init__(self, docs, tokenize):
        self.tokenize = tokenize
        counts = {name: Counter(tokenize(text)) for name, text in docs.items()}
        df = Counter(term for row in counts.values() for term in row)
        self.idf = {t: 1 + math.log((1 + len(docs))/(1 + n)) for t, n in df.items()}
        self.rows = {name: self.vector(row) for name, row in counts.items()}

    def vector(self, row):
        return unit({t: (1 + math.log(n))*self.idf[t] for t, n in row.items() if t in self.idf})

    def search(self, question):
        query = self.vector(Counter(self.tokenize(question)))
        scores = {name: cosine(query, row) for name, row in self.rows.items()}
        return [name for name in sorted(scores, key=scores.get, reverse=True) if scores[name] > 0]


def fuse(lists, boost=None):
    scores = Counter()
    for names in lists:
        for rank, name in enumerate(names, 1):
            scores[name] += 1 / (60 + rank)
    if boost:
        for name in scores:
            scores[name] += boost(name)
    return sorted(scores, key=scores.get, reverse=True)


class Offline:
    def __init__(self, docs):
        self.docs = docs
        self.lex = Index(docs, words)
        self.vec = Index(docs, trigrams)
        self.headers = {n: set(words(n + " " + t[:150])) for n, t in docs.items()}

    def rank(self, question, mode):
        if mode == "fts_only":
            return self.lex.search(question)
        if mode == "vector_only":
            return self.vec.search(question)
        tokens = set(words(question))
        boost = None
        if mode == "hybrid_rrf_boost":
            def boost(name):
                return min(.02, .002 * len(tokens & self.headers[name]))
        return fuse([self.vec.search(question), self.lex.search(question)], boost)


def live_rank(question, mode, names):
    # retrieve() exposes only the final filtered hybrid. Isolate its two candidate
    # queries here so FTS does not pay for embedding or receive dense results.
    from backend.rag import retriever as rag
    tokens = rag._tokenize_for_lexical(question)
    candidates = []
    with rag.get_connection() as conn, conn.cursor() as cur:
        for branch in ("vector_only", "fts_only"):
            if mode in MODES[:2] and mode != branch:
                continue
            if branch == "vector_only":
                expr = "1 - (c.embedding <=> %s::vector)"
                param = json.dumps(list(map(float, rag.create_embedding(question))))
            elif tokens:
                expr = "ts_rank_cd(to_tsvector('simple',coalesce(c.search_text_norm,c.chunk_content)),to_tsquery('simple',%s))"
                param = " | ".join(dict.fromkeys(tokens))
            else:
                candidates.append([])
                continue
            cur.execute(f"""
                SELECT d.file_name,c.chunk_content,{expr} AS score
                FROM rag_chunks c JOIN rag_documents d USING(document_id)
                WHERE d.status='approved' AND d.file_name=ANY(%s)
                ORDER BY score DESC NULLS LAST, c.chunk_id
            """, (param, list(names)))
            docs = {}
            for name, text, score in cur.fetchall():
                if score is not None and (branch == "vector_only" or score > 0):
                    docs.setdefault(name, dict(chunk_id=name, file_name=name, text=text,
                                               similarity=float(score) if branch == "vector_only" else 0))
            candidates.append(list(docs.values()))
    if mode == "hybrid_rrf_boost":
        return [d["file_name"] for d in rag._fuse_hybrid_rrf(*candidates, tokens, 10)]
    return fuse([[d["file_name"] for d in group] for group in candidates])


def ablation(docs, live=False):
    cases = json.loads((ROOT / "backend/eval_set.json").read_text(encoding="utf8"))
    queries = [(c["question"], c["expected_sources"]) for c in cases
               if c.get("expected_sources") and set(c["expected_sources"]) <= docs.keys()]
    queries.extend((QUESTIONS[n[:2]], [n]) for n in docs if n[:2] in QUESTIONS)
    if not queries:
        raise ValueError("No labeled queries for corpus")
    engine = None if live else Offline(docs)
    rows = []
    for mode in MODES:
        runs = []
        for question, gold in queries:
            start = time.perf_counter()
            names = live_rank(question, mode, docs) if live else engine.rank(question, mode)
            runs.append((names[:10], gold, (time.perf_counter() - start)*1000))
        times = [t for _, _, t in runs]
        for k in (1, 3, 5, 10):
            scores = [ir_metrics(names, gold, k) for names, gold, _ in runs]
            row = dict(mode=mode, K=k, queries=len(scores))
            for label, key in (("Hit@K", "hit"), ("Recall@K", "recall"), ("Precision@K", "precision"),
                               ("MRR", "mrr"), ("nDCG@K", "ndcg")):
                row[label] = round(statistics.mean(s[key] for s in scores), 5)
            row.update(P50_ms=round(percentile(times, 50), 4), P95_ms=round(percentile(times, 95), 4))
            rows.append(row)
    return rows

def items(value):
    if isinstance(value, str):
        value = json.loads(value) if value.strip().startswith("[") else re.split("[|;]", value)
    if not isinstance(value, list) or not value or any(not isinstance(x, str) or not x.strip() for x in value):
        raise ValueError("Expected a non-empty list of strings")
    return [x.strip() for x in value]


def validate_heldout(rows):
    if not isinstance(rows, list) or not rows:
        raise ValueError("Expected a non-empty array")
    seen = {"question": set(), "id": set()}
    cases = []
    for i, row in enumerate(rows, 1):
        if not isinstance(row, dict):
            raise ValueError(f"Row {i} must be an object")
        case = row.copy()
        if type(case.get("id")) is int:
            case["id"] = str(case["id"])
        for key in ("id", "question", "expected_route", "expected_answer"):
            if not isinstance(case.get(key), str) or not case[key].strip():
                raise ValueError(f"Row {i} missing {key}")
            if key in seen:
                value = normalize(case[key])
                if value in seen[key]:
                    raise ValueError(f"Row {i} duplicate {key}")
                seen[key].add(value)
        for key in ("expected_source", "expected_keywords"):
            try:
                case[key] = items(case.get(key))
            except ValueError as exc:
                raise ValueError(f"Row {i} invalid {key}") from exc
        cases.append(case)
    return cases


def read_cases(path):
    with path.open(encoding="utf-8-sig", newline="") as stream:
        if path.suffix.lower() == ".json":
            return validate_heldout(json.load(stream))
        if path.suffix.lower() == ".csv":
            return validate_heldout(list(csv.DictReader(stream)))
    raise ValueError("Use JSON or CSV")


def post(url, payload):
    req = Request(url, json.dumps(payload).encode(), {"Content-Type": "application/json"})
    with urlopen(req, timeout=180) as resp:
        return json.load(resp)


def evaluate(cases, engine):
    rows = []
    for case in cases:
        question = case["question"]
        start = time.perf_counter()
        if engine is None:
            result = post(os.getenv("CHATBOT_API_URL", "http://127.0.0.1:3001/api/chat"), {"message": question})
            answer = result.get("reply") or result.get("answer") or result.get("response") or ""
            route = result.get("retrievalMode") or result.get("route") or result.get("intentType") or "unknown"
            sources = result.get("sources") or []
            route_ok = check_route_match(case["expected_route"], route, result.get("action"), result.get("actionStatus"))
        else:
            sources = engine.rank(question, "hybrid_rrf_boost")[:3]
            lines = [line for n in sources for line in engine.docs[n].splitlines() if line.strip()]
            tokens = set(words(question))
            answer = max(lines, key=lambda line: len(tokens & set(words(line))), default="")
            route, route_ok = "offline-extractive", None
        elapsed = (time.perf_counter() - start)*1000
        scores = ir_metrics(sources, case["expected_source"])
        kw = case["expected_keywords"]
        rows.append(dict(id=case["id"], question=question, route=route, route_ok=route_ok,
                         hit_at_3=scores["hit"], recall_at_3=scores["recall"],
                         keyword_recall=sum(normalize(w) in normalize(answer) for w in kw)/len(kw),
                         exact_match=normalize(answer) == normalize(case["expected_answer"]),
                         latency_ms=round(elapsed, 3), answer=answer))
    return rows


def ab_finetune(cases, base, ft, dry_run=False):
    rows = []
    url = os.getenv("OLLAMA_URL", "http://127.0.0.1:11434").rstrip("/") + "/api/chat"
    for case in cases:
        for arm, model in (("base", base), ("finetuned", ft)):
            row = dict(id=case["id"], arm=arm, model=model, question=case["question"], dry_run=dry_run)
            if not dry_run:
                start = time.perf_counter()
                result = post(url, dict(model=model, stream=False, options={"temperature": 0},
                                        messages=[dict(role="user", content=case["question"])]))
                answer = result["message"]["content"]
                row.update(answer=answer, latency_ms=round((time.perf_counter()-start)*1000, 2),
                           exact_match=normalize(answer) == normalize(case["expected_answer"])
                           if case.get("expected_answer") else None)
                kw = case.get("expected_keywords")
                row["keyword_recall"] = sum(normalize(w) in normalize(answer) for w in kw)/len(kw) if kw else None
            rows.append(row)
    return rows


def report(folder, task, rows, note):
    folder.mkdir(parents=True, exist_ok=True)
    keys = list(rows[0])
    with (folder / f"{task}.csv").open("w", newline="", encoding="utf-8-sig") as stream:
        writer = csv.DictWriter(stream, keys)
        writer.writeheader()
        writer.writerows(rows)
    with (folder / f"{task}.md").open("w", encoding="utf8") as stream:
        print(f"# {task}\n\n{note}\n", file=stream)
        for values in (keys, ["---"] * len(keys), *(row.values() for row in rows)):
            cells = [str(v if v is not None else "N/A").replace("|", "&#124;").replace("\n", "<br>") for v in values]
            print("| " + " | ".join(cells) + " |", file=stream)
    print(f"{len(rows)} rows written to {folder} ({task}.csv, {task}.md)")


def main():
    load_env()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--task", required=True, choices=["data-hygiene", "retrieval-ablation", "eval-heldout", "ab-finetune"])
    parser.add_argument("--file", type=Path)
    parser.add_argument("--out-dir", type=Path, default=ROOT / "eval_reports")
    parser.add_argument("--base-model")
    parser.add_argument("--ft-model")
    flags = parser.add_mutually_exclusive_group()
    flags.add_argument("--live", action="store_true")
    flags.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()
    if args.dry_run and args.task != "ab-finetune":
        parser.error("--dry-run requires ab-finetune")
    if args.task == "data-hygiene":
        print(json.dumps(data_hygiene(live=args.live), indent=2))
        return
    note = "Live" if args.live else "Offline"
    if args.task == "ab-finetune":
        if not args.base_model or not args.ft_model:
            parser.error("--base-model and --ft-model required")
        cases = read_cases(args.file) if args.file else json.loads((ROOT / "backend/eval_set.json").read_text(encoding="utf8"))
        rows = ab_finetune(cases, args.base_model, args.ft_model, dry_run=not args.live)
        if not args.live:
            note = "Dry run. Pass --live to call Ollama."
    else:
        docs = {p.name: p.read_text(encoding="utf-8-sig") for p in corpus(ROOT)}
        if not docs:
            parser.error("Empty corpus")
        if args.task == "retrieval-ablation":
            rows = ablation(docs, args.live)
            if not args.live:
                note += " TF-IDF words and character trigrams."
            note += " MRR and latency measured once at depth 10. Includes synthetic questions for supplementary docs."
        else:
            if not args.file:
                parser.error("--file required")
            cases = read_cases(args.file)
            rows = evaluate(cases, None if args.live else Offline(docs))
            if not args.live:
                note += " Extractive baseline. Routing unavailable."
    report(args.out_dir, args.task, rows, note)


if __name__ == "__main__":
    main()

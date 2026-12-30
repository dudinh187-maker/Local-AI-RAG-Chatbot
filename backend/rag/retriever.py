import json
import math
import os
import re
import time
from typing import Any
from backend.core.fast_cache import RAG_RETRIEVAL_CACHE
from backend.database.connection import (
    detect_pgvector_column as _detect_pgvector_column,
    get_connection,
    is_db_circuit_open,
    register_pgvector,
)
from backend.nlp.text_normalizer import strip_vietnamese_tones
from backend.rag.embedding import create_embedding

TOP_K = int(os.getenv("RAG_TOP_K", "3"))
SIMILARITY_THRESHOLD = float(os.getenv("RAG_SIMILARITY_THRESHOLD", "0.50"))
MAX_SCORE_DROP = float(os.getenv("RAG_MAX_SCORE_DROP", "0.14"))
RRF_K = 60.0

_TOKEN_RE = re.compile(r"[a-z0-9]+")
_VI_STOPWORDS: frozenset[str] = frozenset(
    {
        "la", "va", "cua", "co", "khong", "cho", "duoc", "trong", "nhung", "cac", "mot",
        "nay", "do", "the", "nao", "nhu", "gi", "bao", "nhieu", "toi", "minh", "ban",
        "em", "anh", "chi", "voi", "ve", "tu", "den", "khi", "thi", "hay", "hoac",
        "de", "ma", "bi", "ra", "sao", "ben", "o", "tai", "se", "da", "dang",
    }
)
_KEY_TECH_TERMS: frozenset[str] = frozenset(
    {
        "spf", "dkim", "ptr", "ceph", "openstack", "kvm", "openvz", "nvme", "ssd", "hdd",
        "sla", "uptime", "a100", "gpu", "vgpu", "cdn", "streaming", "hls", "dash", "rtmp", "quic",
        "singapore", "global", "dedicated", "storage", "backup", "sao", "luu", "tier", "colocation",
        "email", "spam", "ssl", "tls", "ddos", "firewall", "migration", "khuyen", "mai",
        "hoan", "tien", "huy", "datacenter", "rack", "bandwidth", "vps", "cloud",
        "vat", "gtgt", "hoa", "don", "hop", "dong", "thanh", "toan",
        "managed", "unmanaged", "zimbra", "exchange", "mdaemon", "workspace",
    }
)
_POLICY_CORE_TOKENS: frozenset[str] = frozenset(
    {"vat", "gtgt", "hoa", "don", "uptime", "sla", "backup", "sao", "luu", "hoan", "tien", "hop", "dong"}
)


def _cosine_similarity(vec_a: list[float], vec_b: list[float]) -> float:
    if not vec_a or not vec_b or len(vec_a) != len(vec_b):
        return 0.0
    dot = 0.0
    norm_a = 0.0
    norm_b = 0.0
    for a, b in zip(vec_a, vec_b):
        dot += a * b
        norm_a += a * a
        norm_b += b * b
    if norm_a == 0.0 or norm_b == 0.0:
        return 0.0
    return dot / (math.sqrt(norm_a) * math.sqrt(norm_b))


def _tokenize_for_lexical(text: str) -> list[str]:
    norm = strip_vietnamese_tones(text or "").lower()
    return [tok for tok in _TOKEN_RE.findall(norm) if len(tok) >= 2 and tok not in _VI_STOPWORDS]


def _lexical_score(query_tokens: list[str], chunk_text: str, file_name: str = "") -> tuple[float, int]:
    """Lightweight BM25-inspired lexical overlap + technical term & header boost."""
    if not query_tokens:
        return 0.0, 0
    norm_text = strip_vietnamese_tones(chunk_text or "").lower()
    chunk_tokens = set(_TOKEN_RE.findall(norm_text))
    norm_fname = strip_vietnamese_tones(file_name or "").lower()

    # Check header line `[Dịch vụ: ... | Mục: ...]`
    first_line = norm_text.splitlines()[0] if norm_text else ""
    header_text = first_line if first_line.startswith("[") else ""

    unique_q = list(dict.fromkeys(query_tokens))
    matched_count = 0
    score = 0.0
    for qt in unique_q:
        in_body = qt in chunk_tokens
        in_header = qt in header_text
        in_fname = qt in norm_fname
        if in_body or in_header or in_fname:
            matched_count += 1
            weight = 1.8 if qt in _KEY_TECH_TERMS else 1.0
            score += weight * (1.5 if in_header else 1.0)
            if in_fname:
                score += 0.35 * weight

    coverage = matched_count / max(1, len(unique_q))
    return score * (0.5 + 0.5 * coverage), matched_count


def _fuse_hybrid_rrf(
    dense_candidates: list[dict],
    lexical_candidates: list[dict],
    query_tokens: list[str],
    effective_top_k: int,
    w_vec: float = 1.0,
    w_lex: float = 1.0,
) -> list[dict]:
    """Combine dense vector results + lexical/FTS results using Reciprocal Rank Fusion (RRF)."""
    by_id: dict[Any, dict] = {}
    rrf_scores: dict[Any, float] = {}
    lex_hits: dict[Any, int] = {}

    for rank, item in enumerate(dense_candidates, start=1):
        cid = item.get("chunk_id")
        if cid is None:
            cid = f"d-{rank}-{item.get('file_name')}"
        by_id[cid] = dict(item)
        rrf_scores[cid] = rrf_scores.get(cid, 0.0) + (w_vec / (RRF_K + rank))

    for rank, item in enumerate(lexical_candidates, start=1):
        cid = item.get("chunk_id")
        if cid is None:
            cid = f"l-{rank}-{item.get('file_name')}"
        if cid not in by_id:
            by_id[cid] = dict(item)
        rrf_scores[cid] = rrf_scores.get(cid, 0.0) + (w_lex / (RRF_K + rank))
        lex_hits[cid] = int(item.get("_lex_hits") or 0)

    # Lightweight metadata/tech-term boost
    fused: list[dict] = []
    for cid, item in by_id.items():
        boost_score, hits = _lexical_score(query_tokens, item.get("text", ""), item.get("file_name", ""))
        item["rrf_score"] = round(rrf_scores.get(cid, 0.0) + min(boost_score * 0.002, 0.02), 6)
        item["_lex_hits"] = max(hits, lex_hits.get(cid, 0))
        fused.append(item)

    fused.sort(key=lambda x: (x["rrf_score"], x.get("similarity", 0.0)), reverse=True)
    limit = max(effective_top_k, 1)
    selected = list(fused[:limit])

    # Multi-aspect policy coverage: if query asks for distinct policy terms (e.g. "uptime" AND "backup"),
    # ensure no uncovered _POLICY_CORE_TOKENS term gets crowded out by overlapping chunks from one document.
    requested_policy = [t for t in dict.fromkeys(query_tokens) if t in _POLICY_CORE_TOKENS]
    if len(requested_policy) >= 2 and len(fused) > limit:
        def _chunk_has_tok(item: dict, tok: str) -> bool:
            txt = strip_vietnamese_tones(item.get("text", "") + " " + item.get("file_name", "")).lower()
            return bool(re.search(rf"(?<![a-z0-9]){re.escape(tok)}(?![a-z0-9])", txt))

        for ptok in requested_policy:
            if any(_chunk_has_tok(it, ptok) for it in selected):
                continue
            cand = next(
                (
                    it for it in fused[limit:]
                    if _chunk_has_tok(it, ptok)
                    and (it.get("similarity", 0.0) >= 0.30 or int(it.get("_lex_hits") or 0) >= 1)
                ),
                None,
            )
            if cand is not None:
                # Prefer replacing the lowest-ranked duplicate-file chunk so both docs stay represented
                fname_counts: dict[str, int] = {}
                for it in selected:
                    fn = str(it.get("file_name") or "")
                    fname_counts[fn] = fname_counts.get(fn, 0) + 1
                replace_idx = len(selected) - 1
                for idx in range(len(selected) - 1, 0, -1):
                    if fname_counts.get(str(selected[idx].get("file_name") or ""), 0) > 1:
                        replace_idx = idx
                        break
                selected[replace_idx] = cand
    return selected


def _normalize_cache_key(text: str) -> str:
    norm = strip_vietnamese_tones(text or "").lower()
    norm = re.sub(r"[^\w\s]", " ", norm)
    return re.sub(r"\s+", " ", norm).strip()


def retrieve(question: str, include_draft: bool = False, top_k: int | None = None) -> dict:
    """
    Hybrid RAG Retriever:
    - Dùng 1 kết nối DB duy nhất (tôn trọng circuit breaker trước khi gọi embedding).
    - Kết hợp Dense Vector (`pgvector` hoặc `embedding_json`) + FTS/Lexical BM25 bằng RRF.
    - Bảo toàn trường `similarity` (cosine gốc) và trả kèm `embed_ms` cho Telemetry.
    """
    if not question or not question.strip():
        raise ValueError("Câu hỏi không được để trống.")

    effective_top_k = top_k if top_k and top_k > 0 else TOP_K
    # BST-04: Multi-aspect policy queries (e.g. "SLA uptime và sao lưu backup") need 4 chunks & wider candidate pool so both topics fit
    _norm_q_for_k = strip_vietnamese_tones(question).lower()
    _is_multi_policy = (
        ("uptime" in _norm_q_for_k or "sla" in _norm_q_for_k)
        and ("backup" in _norm_q_for_k or "sao luu" in _norm_q_for_k)
    )
    if top_k is None and _is_multi_policy:
        effective_top_k = max(effective_top_k, 4)
    candidate_k = max(effective_top_k * 3, 20 if _is_multi_policy else 10)
    rag_cache_key = (
        f"rag:{_normalize_cache_key(question)}|{int(include_draft)}|{effective_top_k}"
        f"|{id(get_connection)}|{id(create_embedding)}"
    )
    cached_rag = RAG_RETRIEVAL_CACHE.get(rag_cache_key)
    if cached_rag is not None:
        return {**cached_rag, "embed_ms": 0.0}

    # 1. Fail fast if DB circuit breaker is already open before calling BGE-M3
    if is_db_circuit_open():
        raise RuntimeError("PostgreSQL circuit breaker open (cooldown).")

    # 2. Create 1024-dim embedding for query
    emb_t0 = time.perf_counter()
    question_embedding = create_embedding(question)
    embed_ms = round((time.perf_counter() - emb_t0) * 1000, 2)
    if len(question_embedding) != 1024:
        raise ValueError("Embedding câu hỏi không có 1024 chiều.")

    # Strip synthetic parenthetical context suffix when the core question asks a policy/billing topic
    # so tokens like "vat" or "uptime" are not diluted by appended "(Dịch vụ: Cloud VPS; ...)"
    core_question = re.sub(r"\s*\((?:Dịch vụ|Gói tham chiếu|Ngữ cảnh|Khách)[^)]*\)\s*$", "", question).strip()
    core_tokens = _tokenize_for_lexical(core_question) if core_question else []
    if core_tokens and any(t in _POLICY_CORE_TOKENS for t in core_tokens):
        query_tokens = core_tokens
    else:
        query_tokens = _tokenize_for_lexical(question)
    dense_results: list[dict] = []
    lexical_results: list[dict] = []

    # 3. Single DB connection for column detection + dense + FTS/lexical retrieval
    with get_connection() as conn:
        has_pgvector = _detect_pgvector_column(conn)
        if has_pgvector:
            from pgvector import Vector

            register_pgvector(conn)
            with conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT
                        rc.chunk_id,
                        rd.file_name,
                        rc.chunk_index,
                        rc.source_page,
                        rc.chunk_content,
                        1 - (rc.embedding <=> %s) AS similarity
                    FROM rag_chunks rc
                    JOIN rag_documents rd
                        ON rc.document_id = rd.document_id
                    WHERE
                        (%s OR rd.status = 'approved')
                        AND rc.embedding IS NOT NULL
                    ORDER BY rc.embedding <=> %s::vector
                    LIMIT %s;
                    """,
                    (
                        Vector(question_embedding),
                        include_draft,
                        Vector(question_embedding),
                        candidate_k,
                    ),
                )
                rows = cur.fetchall()

            for row in rows:
                dense_results.append(
                    {
                        "chunk_id": row[0],
                        "file_name": row[1],
                        "chunk_index": row[2],
                        "source_page": row[3],
                        "text": row[4],
                        "similarity": round(float(row[5]), 4),
                    }
                )

            # Optional PostgreSQL Full-Text Search branch (gracefully skipped on minimal dummy cursors)
            if query_tokens:
                # Prioritize high-signal technical/policy terms first in FTS query
                prioritized_tokens = sorted(
                    dict.fromkeys(query_tokens),
                    key=lambda t: (0 if t in _POLICY_CORE_TOKENS else (1 if t in _KEY_TECH_TERMS else 2)),
                )
                fts_query_str = " | ".join(prioritized_tokens[:10])
                try:
                    with conn.cursor() as cur:
                        cur.execute(
                            """
                            SELECT
                                rc.chunk_id,
                                rd.file_name,
                                rc.chunk_index,
                                rc.source_page,
                                rc.chunk_content,
                                ts_rank_cd(
                                    to_tsvector('simple', COALESCE(rc.search_text_norm, rc.chunk_content)),
                                    to_tsquery('simple', %s)
                                ) AS fts_rank,
                                CASE WHEN rc.embedding IS NOT NULL
                                     THEN 1 - (rc.embedding <=> %s::vector)
                                     ELSE 0.0
                                END AS similarity
                            FROM rag_chunks rc
                            JOIN rag_documents rd
                                ON rc.document_id = rd.document_id
                            WHERE
                                (%s OR rd.status = 'approved')
                                AND to_tsvector('simple', COALESCE(rc.search_text_norm, rc.chunk_content))
                                    @@ to_tsquery('simple', %s)
                            ORDER BY fts_rank DESC
                            LIMIT %s;
                            """,
                            (fts_query_str, Vector(question_embedding), include_draft, fts_query_str, candidate_k),
                        )
                        fts_rows = cur.fetchall()
                    sim_map = {r["chunk_id"]: r["similarity"] for r in dense_results}
                    for row in fts_rows:
                        cid = row[0]
                        _, hits = _lexical_score(query_tokens, row[4], row[1])
                        row_sim = round(float(row[6]), 4) if len(row) > 6 and row[6] is not None else sim_map.get(cid, 0.0)
                        lexical_results.append(
                            {
                                "chunk_id": cid,
                                "file_name": row[1],
                                "chunk_index": row[2],
                                "source_page": row[3],
                                "text": row[4],
                                "similarity": max(row_sim, sim_map.get(cid, 0.0)),
                                "_lex_hits": hits,
                            }
                        )
                except Exception:
                    try:
                        conn.rollback()
                    except Exception:
                        pass
        else:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT
                        rc.chunk_id,
                        rd.file_name,
                        rc.chunk_index,
                        rc.source_page,
                        rc.chunk_content,
                        rc.embedding_json
                    FROM rag_chunks rc
                    JOIN rag_documents rd
                        ON rc.document_id = rd.document_id
                    WHERE
                        (%s OR rd.status = 'approved')
                        AND rc.embedding_json IS NOT NULL;
                    """,
                    (include_draft,),
                )
                rows = cur.fetchall()

            scored_dense: list[dict] = []
            scored_lex: list[tuple[float, int, dict]] = []
            for row in rows:
                raw_emb = row[5]
                emb = json.loads(raw_emb) if isinstance(raw_emb, str) else raw_emb
                sim = (
                    _cosine_similarity(question_embedding, emb)
                    if isinstance(emb, list) and len(emb) == 1024
                    else 0.0
                )
                base_item = {
                    "chunk_id": row[0],
                    "file_name": row[1],
                    "chunk_index": row[2],
                    "source_page": row[3],
                    "text": row[4],
                    "similarity": round(float(sim), 4),
                }
                scored_dense.append(base_item)
                if query_tokens:
                    l_score, l_hits = _lexical_score(query_tokens, row[4], row[1])
                    if l_hits > 0:
                        scored_lex.append((l_score, l_hits, dict(base_item, _lex_hits=l_hits)))

            scored_dense.sort(key=lambda item: item["similarity"], reverse=True)
            dense_results = scored_dense[:candidate_k]
            scored_lex.sort(key=lambda item: (item[0], item[1]), reverse=True)
            lexical_results = [item[2] for item in scored_lex[:candidate_k]]

    # 4. Fuse dense + lexical via RRF when lexical candidates exist
    if lexical_results:
        fused = _fuse_hybrid_rrf(dense_results, lexical_results, query_tokens, effective_top_k)
        # Filter noise while allowing strong lexical keyword matches (e.g. SPF/DKIM/A100) near threshold boundary
        top_sim = max((it.get("similarity", 0.0) for it in fused), default=0.0)
        min_lex_hits = 2 if len(query_tokens) >= 2 else 1
        relevant_results = []
        for item in fused:
            sim = item.get("similarity", 0.0)
            hits = int(item.get("_lex_hits") or 0)
            passes_dense = sim >= SIMILARITY_THRESHOLD and (top_sim - sim) <= MAX_SCORE_DROP
            has_key_term = any(qt in _KEY_TECH_TERMS for qt in query_tokens)
            passes_hybrid_lex = (
                hits >= min_lex_hits
                and (
                    sim >= max(0.20, SIMILARITY_THRESHOLD - 0.30)
                    or ((has_key_term or hits >= 3) and sim >= 0.12)
                )
            )
            if passes_dense or passes_hybrid_lex:
                clean = {k: v for k, v in item.items() if not k.startswith("_")}
                relevant_results.append(clean)
    else:
        results = dense_results[:effective_top_k]
        top_score = results[0]["similarity"] if results else 0.0
        relevant_results = [
            item
            for item in results
            if item["similarity"] >= SIMILARITY_THRESHOLD
            and (top_score - item["similarity"]) <= MAX_SCORE_DROP
        ]

    if not relevant_results:
        out = {
            "status": "not_found",
            "answer": None,
            "sources": [],
            "embed_ms": embed_ms,
        }
        RAG_RETRIEVAL_CACHE.set(rag_cache_key, out)
        return out

    out = {
        "status": "success",
        "answer": None,
        "sources": relevant_results,
        "embed_ms": embed_ms,
    }
    RAG_RETRIEVAL_CACHE.set(rag_cache_key, out)
    return out

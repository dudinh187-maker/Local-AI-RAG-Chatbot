import time

try:
    from backend.rag.scope_guard import check_scope, OUT_OF_SCOPE_MESSAGE
    from backend.rag.retriever import retrieve
    from backend.rag.generator import generate_answer
except ImportError:
    from rag.scope_guard import check_scope, OUT_OF_SCOPE_MESSAGE
    from rag.retriever import retrieve
    from rag.generator import generate_answer


NO_DATA_FALLBACK_MESSAGE = (
    "Hiện hệ thống chưa cập nhật đầy đủ thông tin chi tiết cho nội dung này. "
    "Anh/chị có thể nêu rõ hơn nhu cầu cấu hình, ngân sách hoặc dịch vụ quan tâm "
    "(Cloud Server, Cloud VPS, Cloud GPU, CDN, Storage, Backup...) để em tư vấn sát hơn nhé."
)


def _build_contextual_search_query(question: str, history: list[dict] | None) -> str:
    """Bổ sung ngữ cảnh từ lượt hỏi trước nếu câu hỏi hiện tại ngắn gọn (trả lời tiếp nối)."""
    clean_q = question.strip()
    if not history or len(clean_q.split()) > 12:
        return clean_q

    recent_user_turns = [
        str(turn.get("content") or "").strip()
        for turn in history
        if turn.get("role") == "user" and str(turn.get("content") or "").strip()
    ]
    if not recent_user_turns:
        return clean_q

    last_topic = recent_user_turns[-1][:180]
    return f"{last_topic} | {clean_q}"


def answer_question(
    question: str,
    top_k: int = 5,
    include_draft: bool = False,
    history: list[dict] | None = None,
) -> dict:
    """Luồng xử lý RAG chuẩn: Scope Guard -> Retriever -> Generator (hỗ trợ cả đơn lượt và đa lượt)."""
    if not question or not question.strip():
        raise ValueError("Câu hỏi không được để trống.")

    total_start = time.perf_counter()
    timings = {"scope_ms": 0, "retrieval_ms": 0, "generation_ms": 0, "total_ms": 0}

    def finish(result: dict) -> dict:
        timings["total_ms"] = round((time.perf_counter() - total_start) * 1000, 2)
        result["timings"] = timings
        return result

    # 1. Scope Guard
    start = time.perf_counter()
    scope_result = check_scope(question)
    if not scope_result["in_scope"] and history:
        scope_result = check_scope(_build_contextual_search_query(question, history))
    timings["scope_ms"] = round((time.perf_counter() - start) * 1000, 2)

    if not scope_result["in_scope"]:
        return finish({
            "status": "out_of_scope",
            "answer": OUT_OF_SCOPE_MESSAGE,
            "sources": [],
            "scope_reason": scope_result["reason"],
            "matched_keywords": [],
        })

    # 2. Retriever
    start = time.perf_counter()
    search_query = _build_contextual_search_query(question, history)
    retrieval_result = retrieve(search_query, include_draft=include_draft, top_k=top_k)
    timings["retrieval_ms"] = round((time.perf_counter() - start) * 1000, 2)

    if retrieval_result.get("status") != "success" or not retrieval_result.get("sources"):
        return finish({
            "status": "not_found",
            "answer": NO_DATA_FALLBACK_MESSAGE,
            "sources": [],
            "scope_reason": scope_result["reason"],
            "matched_keywords": scope_result["matched_keywords"],
        })

    # 3. Generator
    start = time.perf_counter()
    gen_result = generate_answer(question, retrieval_result, history=history)
    timings["generation_ms"] = round((time.perf_counter() - start) * 1000, 2)

    if gen_result.get("status") != "success" or not gen_result.get("answer"):
        return finish({
            "status": "not_found",
            "answer": NO_DATA_FALLBACK_MESSAGE,
            "sources": [],
            "scope_reason": scope_result["reason"],
            "matched_keywords": scope_result["matched_keywords"],
        })

    return finish({
        "status": "success",
        "answer": gen_result["answer"],
        "sources": gen_result["sources"],
        "scope_reason": scope_result["reason"],
        "matched_keywords": scope_result["matched_keywords"],
    })

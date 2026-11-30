
from rag.retriever import retrieve
from rag.generator import generate_answer


def answer_question(question, include_draft=False):
    """
    Điều phối toàn bộ quy trình RAG:
    Retrieve -> Generate
    """

    # Bước 1: Tìm kiếm dữ liệu
    retrieval_result = retrieve(
        question,
        include_draft=include_draft
    )

    # Bước 2: Nếu không tìm thấy dữ liệu thì dừng
    if (
        retrieval_result.get("status") != "success"
        or not retrieval_result.get("sources")
    ):
        return {
            "status": "not_found",
            "answer": None,
            "sources": []
        }

    # Bước 3: Sinh câu trả lời
    return generate_answer(
        question,
        retrieval_result
    )

import os
import requests

OLLAMA_BASE_URL = os.getenv("OLLAMA_URL", "http://127.0.0.1:11434").rstrip("/")
OLLAMA_CHAT_URL = f"{OLLAMA_BASE_URL}/api/chat"
GENERATION_MODEL = os.getenv("GENERATION_MODEL", "qwen2.5:7b")

# Nguyên văn SYSTEM_PROMPT từ Local-AI-RAG-Chatbot/backend/rag/generator.py
SYSTEM_PROMPT = """
Bạn là trợ lý chăm sóc khách hàng cho doanh nghiệp cung cấp dịch vụ IT.

NHIỆM VỤ:
Trả lời câu hỏi dựa trên NGỮ CẢNH được cung cấp.

QUY TẮC BẮT BUỘC:
1. Chỉ sử dụng thông tin xuất hiện trong NGỮ CẢNH.
2. Không sử dụng kiến thức bên ngoài hoặc kiến thức đã được huấn luyện.
3. Không tự suy diễn, bổ sung hoặc sáng tạo thông tin.
4. Nếu không có đủ bằng chứng để trả lời, hãy nói:
   "Xin lỗi, tôi chưa tìm thấy đủ thông tin để trả lời câu hỏi này."
5. Giữ nguyên chính xác tên công nghệ, sản phẩm,
   giao thức, thông số và thuật ngữ kỹ thuật trong tài liệu.
6. Không tự thêm từ mô tả hoặc biến thể tên gọi.
   Ví dụ: nếu tài liệu ghi "CEPH Storage",
   không được đổi thành "CEPH Enterprise".
7. Trả lời bằng tiếng Việt, ngắn gọn, rõ ràng và lịch sự.
8. Không tự tạo thông tin về giá, khuyến mãi hoặc cấu hình dịch vụ.
"""


def generate_answer(
    question: str,
    retrieval_result: dict,
    history: list[dict] | None = None,
) -> dict:
    """
    Sinh câu trả lời từ các chunks do Retriever tìm được bằng Qwen2.5:7b.
    Giữ nguyên chữ ký và định dạng prompt từ Local-AI-RAG-Chatbot/backend/rag/generator.py.
    """
    # 1. Kiểm tra đầu vào
    if not question or not question.strip():
        raise ValueError("Câu hỏi không được để trống.")

    if not isinstance(retrieval_result, dict):
        raise ValueError("retrieval_result phải là dictionary.")

    # 2. Không gọi LLM nếu không tìm thấy dữ liệu
    if (
        retrieval_result.get("status") != "success"
        or not retrieval_result.get("sources")
    ):
        return {
            "status": "not_found",
            "answer": None,
            "sources": [],
        }

    # 3. Chuẩn bị ngữ cảnh từ các chunks
    context_parts = []
    for index, source in enumerate(retrieval_result["sources"], start=1):
        context_parts.append(
            f"""
Nguồn {index}:
Tài liệu: {source['file_name']}
Trang: {source.get('source_page')}

Nội dung:
{source['text']}
"""
        )

    context = "\n".join(context_parts)

    # 4. Tạo nội dung gửi cho Qwen
    user_prompt = f"""
NGỮ CẢNH:
{context}

CÂU HỎI KHÁCH HÀNG:
{question}

Hãy trả lời câu hỏi theo đúng các quy tắc đã đưa ra.
"""

    messages = [{"role": "system", "content": SYSTEM_PROMPT}]
    if history:
        for turn in history[-4:]:
            role = "assistant" if turn.get("role") == "assistant" else "user"
            content = str(turn.get("content") or "")[:500]
            if content:
                messages.append({"role": role, "content": content})

    messages.append({"role": "user", "content": user_prompt})

    # 5. Gọi Ollama API với temperature = 0 như generator.py
    try:
        from backend.core.response_generator import get_effective_generation_model

        gen_model = get_effective_generation_model()
    except Exception:
        gen_model = (os.getenv("GENERATION_MODEL") or GENERATION_MODEL).strip() or GENERATION_MODEL
    ollama_url = (os.getenv("OLLAMA_URL") or OLLAMA_BASE_URL).rstrip("/")
    response = requests.post(
        f"{ollama_url}/api/chat",
        json={
            "model": gen_model,
            "messages": messages,
            "stream": False,
            "keep_alive": "30m",
            "options": {
                "temperature": 0,
                "num_ctx": 2048,
                "num_predict": 420,
            },
        },
        timeout=180,
    )
    response.raise_for_status()

    result = response.json()
    answer = (result.get("message", {}).get("content") or "").strip()

    # 6. Trả kết quả
    return {
        "status": "success",
        "answer": answer,
        "sources": retrieval_result["sources"],
    }

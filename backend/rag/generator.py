
import requests

OLLAMA_CHAT_URL = "http://localhost:11434/api/chat"
GENERATION_MODEL = "qwen2.5:7b"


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


def generate_answer(question, retrieval_result):
    """
    Sinh câu trả lời từ các chunks do Retriever tìm được.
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
            "sources": []
        }

    # 3. Chuẩn bị ngữ cảnh từ các chunks
    context_parts = []

    for index, source in enumerate(
        retrieval_result["sources"], start=1
    ):
        context_parts.append(
            f"""
Nguồn {index}:
Tài liệu: {source['file_name']}
Trang: {source['source_page']}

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

    # 5. Gọi Ollama API
    response = requests.post(
        OLLAMA_CHAT_URL,
        json={
            "model": GENERATION_MODEL,
            "messages": [
                {
                    "role": "system",
                    "content": SYSTEM_PROMPT
                },
                {
                    "role": "user",
                    "content": user_prompt
                }
            ],
            "stream": False,
             "options": {
        "temperature": 0.2
             }
        },
        timeout=300
    )

    response.raise_for_status()

    result = response.json()

    answer = result["message"]["content"].strip()


    # 6. Trả kết quả
    return {
        "status": "success",
        "answer": answer,
        "sources": retrieval_result["sources"]
    }

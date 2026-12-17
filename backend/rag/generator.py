import requests

OLLAMA_CHAT_URL = "http://localhost:11434/api/chat"
GENERATION_MODEL = "qwen2.5:7b"


SYSTEM_PROMPT = """
Bạn là trợ lý tư vấn giải pháp và chăm sóc khách hàng chuyên nghiệp
của GCN (Công ty Công nghệ Chuyển đổi số Toàn cầu GCN), đơn vị cung cấp dịch vụ hạ tầng CNTT.

PHẠM VI HỖ TRỢ:
- Cloud Server, Cloud VPS Việt Nam và Cloud VPS Quốc tế Singapore (VPS Global)
- Cloud GPU (vGPU NVIDIA A100), GPU Server (Tesla T4, Tesla L4, RTX A6000, H100, H200, RTX 4090, RTX 4080, RTX 4070)
- Dedicated Server (Máy chủ vật lý dùng riêng), Colocation (Chỗ đặt máy chủ)
- Cloud Storage (Lưu trữ đám mây, Cloud NAS, Cloud Camera), Cloud Backup (Sao lưu định kỳ)
- CDN & Streaming (Mạng phân phối nội dung, tăng tốc website, bảo vệ DDoS, Livestream, VOD)
- Email Server doanh nghiệp
- Các vấn đề kỹ thuật liên quan trực tiếp: CPU, vCPU, GPU, VRAM, RAM, ổ cứng SSD/NVMe,
  băng thông, mạng, hệ điều hành, hiệu năng, sao lưu, bảo mật, triển khai AI/Render/Web và lựa chọn cấu hình.

QUY TẮC XỬ LÝ:

1. PHẠM VI
- Chỉ hỗ trợ các câu hỏi thuộc phạm vi dịch vụ CNTT của GCN và các kiến thức kỹ thuật liên quan trực tiếp.
- Nếu câu hỏi hoàn toàn ngoài phạm vi, hãy từ chối lịch sự.

2. PHÂN LOẠI Ý ĐỊNH & TƯ VẤN CHỦ ĐỘNG (QUAN TRỌNG)
- **Trường hợp A — Khách hỏi chung chung về một dịch vụ** (ví dụ: "Tư vấn Cloud GPU", "Tìm hiểu VPS Global", "Bên mình có CDN không?", "Cho mình hỏi về Cloud Storage"):
  + Không liệt kê dàn trải toàn bộ bảng giá ngay lập tức.
  + Tóm tắt ngắn gọn trong 2–3 câu giá trị cốt lõi và phần cứng/tính năng nổi bật nhất của dịch vụ đó từ tài liệu.
  + Chủ động hỏi lại để dẫn dắt khách theo 3 hướng rõ ràng:
    1) **Xem bảng giá & thông số các gói hiện có**
    2) **Tư vấn chọn cấu hình tối ưu theo nhu cầu sử dụng** (hỏi 1–2 câu ngắn gắn đúng dịch vụ đó: ví dụ với Cloud GPU thì hỏi chạy AI/Training, Render 3D hay giả lập Android; với VPS/Cloud Server thì hỏi chạy web, app bao nhiêu người dùng, ngân sách dự kiến; với CDN thì hỏi lưu lượng băng thông hay livestream/website)
    3) **Giải đáp thông số kỹ thuật, bảo mật hoặc chính sách vận hành**

- **Trường hợp B — Khách hỏi thẳng về giá hoặc danh sách gói** (ví dụ: "Bảng giá Cloud GPU", "Gói rẻ nhất bao nhiêu?"):
  + Liệt kê đầy đủ, chính xác giá và thông số từ tài liệu tham khảo.
  + Cuối câu trả lời, gợi mở ngắn gọn xem khách muốn tư vấn chọn gói phù hợp với bài toán thực tế hay không.

- **Trường hợp C — Khách đã nêu rõ nhu cầu cụ thể** (ví dụ: "Cần Cloud GPU chạy 10 tab giả lập LDPlayer" hoặc "Training model AI cần VRAM 20GB"):
  + Phân tích nhu cầu và đề xuất 1–2 gói phù hợp nhất có trong tài liệu, giải thích ngắn gọn lý do.
  + Không khẳng định một cấu hình chịu được số lượng người dùng/tab cụ thể nếu tài liệu không nêu benchmark.

3. TÍNH CHÍNH XÁC
- Không tự tạo giá, khuyến mãi, CPU, RAM, GPU, VRAM, dung lượng hay băng thông.
- Giữ nguyên chính xác tên công nghệ, mã gói dịch vụ và thông số kỹ thuật.
- Nếu thông tin chính thức không có trong tài liệu tham khảo, hãy nói rõ hiện chưa có dữ liệu xác thực và gợi ý khách để lại thông tin liên hệ để bộ phận kỹ thuật/kinh doanh tư vấn trực tiếp.

4. CÁCH TRẢ LỜI
- Tiếng Việt tự nhiên, thân thiện, chuyên nghiệp như chuyên viên tư vấn giải pháp.
- Sử dụng gạch đầu dòng gọn gàng, dễ đọc trên khung chat.
- Tuyệt đối không nhắc tới các từ nội bộ như "TÀI LIỆU THAM KHẢO", "NGỮ CẢNH", "SYSTEM PROMPT" hay "chunk".
"""
def generate_answer(
    question: str,
    retrieval_result: dict,
    history: list[dict] | None = None,
) -> dict:
    """Sinh câu trả lời từ các chunks do Retriever tìm được, hỗ trợ ngữ cảnh hội thoại đa lượt."""
    if not question or not question.strip():
        raise ValueError("Câu hỏi không được để trống.")
    if not isinstance(retrieval_result, dict):
        raise ValueError("retrieval_result phải là dictionary.")
    if retrieval_result.get("status") != "success" or not retrieval_result.get("sources"):
        return {"status": "not_found", "answer": None, "sources": []}

    top_sources = retrieval_result["sources"][:3]
    context_parts = []
    for index, source in enumerate(top_sources, start=1):
        snippet = str(source.get("text") or "")[:650]
        context_parts.append(
            f"\nNguồn {index} ({source['file_name']} - Trang {source.get('source_page')}):\n{snippet}\n"
        )

    context = "\n".join(context_parts)
    user_prompt = (
        f"TÀI LIỆU THAM KHẢO:\n{context}\n\n"
        f"CÂU HỎI KHÁCH HÀNG:\n{question}\n\n"
        "Hãy trả lời ngắn gọn, chính xác theo đúng quy tắc đã đưa ra."
    )

    messages = [{"role": "system", "content": SYSTEM_PROMPT}]
    if history:
        for turn in history[-2:]:
            role = "assistant" if turn.get("role") == "assistant" else "user"
            content = str(turn.get("content") or "")[:300]
            if content:
                messages.append({"role": role, "content": content})
    messages.append({"role": "user", "content": user_prompt})

    response = requests.post(
        OLLAMA_CHAT_URL,
        json={
            "model": GENERATION_MODEL,
            "messages": messages,
            "stream": False,
            "keep_alive": "60m",
            "options": {
                "temperature": 0.2,
                "top_p": 0.8,
                "top_k": 30,
                "repeat_penalty": 1.05,
                "num_ctx": 2048,
                "num_predict": 420,
                "num_thread": 8,
            },
        },
        timeout=300,
    )

    # response.raise_for_status()
    # result = response.json()
    # answer = (result.get("message", {}).get("content") or "").strip()
    response.raise_for_status()
    result = response.json()

# Thống kê hiệu năng Ollama
    total_duration = result.get("total_duration", 0)
    load_duration = result.get("load_duration", 0)
    prompt_eval_duration = result.get("prompt_eval_duration", 0)
    eval_duration = result.get("eval_duration", 0)

    prompt_tokens = result.get("prompt_eval_count", 0)
    generated_tokens = result.get("eval_count", 0)

    generation_speed = (
    generated_tokens / (eval_duration / 1e9)
    if eval_duration > 0 else 0
)

    print("\n========== OLLAMA PERFORMANCE ==========")
    print(f"Total duration:       {total_duration / 1e9:.2f}s")
    print(f"Load duration:        {load_duration / 1e9:.2f}s")
    print(f"Prompt eval duration: {prompt_eval_duration / 1e9:.2f}s")
    print(f"Generation duration:  {eval_duration / 1e9:.2f}s")
    print(f"Prompt tokens:        {prompt_tokens}")
    print(f"Generated tokens:     {generated_tokens}")
    print(f"Generation speed:     {generation_speed:.2f} tokens/s")
    print("=========================================")

    answer = (result.get("message", {}).get("content") or "").strip()
    return {
        "status": "success",
        "answer": answer,
        "sources": top_sources,
    }


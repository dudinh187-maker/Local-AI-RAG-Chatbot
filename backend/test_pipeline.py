
from rag.pipeline import answer_question


questions = [
    "Cloud Server sử dụng công nghệ lưu trữ nào?",
    "Hệ thống backup tự động bao lâu một lần?",
    "Dữ liệu backup được lưu ở đâu?",
    "Hệ thống có hỗ trợ Kubernetes không?"
]

for question in questions:
    print("\n" + "=" * 60)
    print("CÂU HỎI:", question)

    result = answer_question(
        question,
        include_draft=True
    )

    print("TRẠNG THÁI:", result["status"])
    print("CÂU TRẢ LỜI:", result["answer"])
    print("SỐ NGUỒN:", len(result["sources"]))

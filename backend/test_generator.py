
from rag.retriever import retrieve
from rag.generator import generate_answer


questions = [
    "Nền tảng nào được sử dụng để lưu trữ dữ liệu Cloud Server?",
    "Hệ thống backup tự động bao lâu một lần?",
    "Hệ thống có hỗ trợ Kubernetes không?",
    "Dữ liệu backup được lưu ở đâu?"
]

for question in questions:
    print("\n" + "=" * 60)
    print("CÂU HỎI:", question)

    # include_draft=True để kiểm thử tài liệu đang ở trạng thái draft
    retrieval_result = retrieve(
        question,
        include_draft=True
    )

    result = generate_answer(
        question,
        retrieval_result
    )

    print("\nTRẠNG THÁI:", result["status"])
    print("CÂU TRẢ LỜI:", result["answer"])
    print("SỐ NGUỒN:", len(result["sources"]))

    for source in result["sources"]:
        print(
            f"- {source['file_name']} | "
            f"Trang {source['source_page']} | "
            f"Similarity: {source['similarity']:.4f}"
        )

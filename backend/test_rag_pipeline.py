from backend.rag.pipeline import answer_question

QUESTIONS = [
    "Cloud Server sử dụng công nghệ lưu trữ nào?",
    "Hệ thống backup tự động bao lâu một lần?",
    "Dữ liệu backup được lưu ở đâu?",
    "Hệ thống có hỗ trợ Kubernetes không?",
]

if __name__ == "__main__":
    for q in QUESTIONS:
        print("\n" + "=" * 60)
        print("CÂU HỎI:", q)
        res = answer_question(q, include_draft=False)
        print("TRẠNG THÁI:", res["status"])
        print("CÂU TRẢ LỜI:", res["answer"])
        print("SỐ NGUỒN:", len(res["sources"]))
        for s in res["sources"]:
            print(f"  - {s['file_name']} | Trang {s['source_page']} | Similarity: {s['similarity']:.4f}")

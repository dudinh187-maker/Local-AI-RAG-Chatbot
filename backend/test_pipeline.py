
import time
from dotenv import load_dotenv

load_dotenv()

try:
    from backend.rag.pipeline import answer_question  # noqa: E402
except ImportError:
    from rag.pipeline import answer_question  # noqa: E402


TEST_CASES = [
    # 1. Nhóm trong phạm vi - Hạ tầng & Dịch vụ cốt lõi
    ("Trong phạm vi (Hạ tầng)", "Cloud Server sử dụng công nghệ lưu trữ nào?"),
    ("Trong phạm vi (Backup)", "Hệ thống backup tự động bao lâu một lần và dữ liệu lưu ở đâu?"),
    ("Trong phạm vi (VPS Global)", "VPS Global đặt ở đâu và phù hợp với nhu cầu nào?"),
    ("Trong phạm vi (Cloud GPU)", "Cloud GPU bên mình sử dụng GPU gì và chạy được tác vụ AI nào?"),

    # 2. Nhóm trong phạm vi - Tư vấn CDN (chỉ xử lý qua RAG)
    ("Trong phạm vi (CDN)", "Dịch vụ CDN giúp tăng tốc website và chống DDoS như thế nào?"),
    ("Trong phạm vi (Tư vấn mở)", "Tôi muốn triển khai CDN cho website thương mại điện tử thì cần lưu ý gì?"),

    # 3. Nhóm ngoài phạm vi - Phải bị scope_guard chặn ngay lập tức (< 1ms)
    ("Ngoài phạm vi (Ẩm thực)", "Hướng dẫn tôi cách nấu món phở bò chuẩn vị Hà Nội?"),
    ("Ngoài phạm vi (Đời sống)", "Giá vàng hôm nay bao nhiêu một lượng?"),
    ("Ngoài phạm vi (Giải trí)", "Dự đoán tỷ số trận bóng đá tối nay giúp tôi?"),
]


def main():
    print("BẮT ĐẦU KIỂM THỬ PIPELINE RAG (CÓ SCOPE GUARD)")

    for idx, (group, question) in enumerate(TEST_CASES, start=1):
        print("\n" + "=" * 70)
        print(f"[{idx}/{len(TEST_CASES)}] NHÓM: {group}")
        print("CÂU HỎI:", question)

        t0 = time.perf_counter()
        result = answer_question(question, include_draft=True)
        elapsed = time.perf_counter() - t0

        print(f"TRẠNG THÁI : {result['status']} (Thời gian: {elapsed:.3f}s)")
        print(f"SCOPE      : {result.get('scope_reason')} | Keywords: {result.get('matched_keywords')}")
        print("CÂU TRẢ LỜI:\n", result["answer"])
        print("SỐ NGUỒN   :", len(result["sources"]))

        for source in result["sources"]:
            print(
                f"  - {source['file_name']} | "
                f"Trang {source['source_page']} | "
                f"Similarity: {source['similarity']:.4f}"
            )


if __name__ == "__main__":
    main()
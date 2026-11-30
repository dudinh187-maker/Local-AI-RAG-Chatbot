
import json
from pathlib import Path

# Đường dẫn dự án
PROJECT_ROOT = Path(__file__).resolve().parents[2]

# File đầu vào và đầu ra
INPUT_PATH = PROJECT_ROOT / "02_Data" / "processed" / "extracted_text.jsonl"
OUTPUT_PATH = PROJECT_ROOT / "02_Data" / "processed" / "chunks.jsonl"


def load_pages():
    """Đọc nội dung PDF đã được trích xuất."""
    pages = {}

    with open(INPUT_PATH, "r", encoding="utf-8") as file:
        for line in file:
            if not line.strip():
                continue

            page_data = json.loads(line)
            page_number = page_data["page"]
            pages[page_number] = page_data["text"]

    return pages


def extract_between(text, start_marker, end_marker):
    """Lấy nội dung nằm giữa hai mốc văn bản."""

    start = text.find(start_marker)

    if start == -1:
        raise ValueError(f"Không tìm thấy: {start_marker}")

    end = text.find(end_marker, start)

    if end == -1:
        raise ValueError(f"Không tìm thấy: {end_marker}")

    return text[start:end].strip()


def split_by_headings(text, headings):
    """Chia nội dung theo các tiêu đề chủ đề."""

    positions = []

    for heading in headings:
        position = text.find(heading)

        if position == -1:
            raise ValueError(f"Không tìm thấy tiêu đề: {heading}")

        positions.append((position, heading))

    positions.sort()

    chunks = []

    for i, (start, heading) in enumerate(positions):

        if i + 1 < len(positions):
            end = positions[i + 1][0]
        else:
            end = len(text)

        content = text[start:end].strip()

        if content:
            chunks.append(content)

    return chunks


def create_chunks():
    pages = load_pages()
    all_chunks = []

    # Kiểm tra các trang cần thiết
    required_pages = [2, 3]

    for page in required_pages:
        if page not in pages:
            raise ValueError(f"Không tìm thấy dữ liệu trang {page}")

    # --------------------------------------------------
    # 1. ĐẶC ĐIỂM HẠ TẦNG CLOUD SERVER & VPS
    # --------------------------------------------------

    page_2 = pages[2]

    infrastructure_text = extract_between(
        page_2,
        "3. ĐẶC ĐIỂM HẠ TẦNG KỸ THUẬT CLOUD SERVER & VPS",
        "DỊCH VỤ EMAIL SERVER & CHỖ ĐẶT MÁY CHỦ (COLOCATION)"
    )

    infrastructure_headings = [
        "Công nghệ OpenStack & CEPH Storage",
        "Trung tâm dữ liệu tiêu chuẩn Tier 3",
        "Uptime 99.99% & Cơ chế dự phòng N+1",
        "Bảo mật 2 lớp & Khởi tạo nhanh"
    ]

    infrastructure_chunks = split_by_headings(
        infrastructure_text,
        infrastructure_headings
    )

    for content in infrastructure_chunks:
        all_chunks.append({
            "page": 2,
            "text": (
                "Đặc điểm hạ tầng kỹ thuật Cloud Server & VPS\n"
                + content
            )
        })

    # --------------------------------------------------
    # 2. TÍNH NĂNG KỸ THUẬT EMAIL SERVER
    # --------------------------------------------------

    email_features = extract_between(
        page_2,
        "Tính năng kĩ thuật Email Server:",
        "5. BẢNG GIÁ DỊCH VỤ THUÊ CHỖ ĐẶT MÁY CHỦ"
    )

    all_chunks.append({
        "page": 2,
        "text": (
            "Tính năng kỹ thuật Email Server\n"
            + email_features
        )
    })

    # --------------------------------------------------
    # 3. CHÍNH SÁCH DỊCH VỤ
    # --------------------------------------------------

    page_3 = pages[3]

    for line in page_3.splitlines():
        if "Cam kết dịch vụ:" in line:
            policy = line.strip().lstrip("•").strip()

            all_chunks.append({
                "page": 3,
                "text": "Chính sách dịch vụ\n" + policy
            })

    # --------------------------------------------------
    # 4. ĐÁNH SỐ CHUNK VÀ LƯU FILE
    # --------------------------------------------------

    for index, chunk in enumerate(all_chunks, start=1):
        chunk["chunk_index"] = index
        chunk["chunk_id"] = (
            f"page_{chunk['page']}_chunk_{index}"
        )

    OUTPUT_PATH.parent.mkdir(parents=True, exist_ok=True)

    with open(OUTPUT_PATH, "w", encoding="utf-8") as file:
        for chunk in all_chunks:
            file.write(
                json.dumps(chunk, ensure_ascii=False) + "\n"
            )

    print("Tổng số chunk:", len(all_chunks))
    print("Đã lưu tại:", OUTPUT_PATH)

    for chunk in all_chunks:
        print(
            f"\n--- {chunk['chunk_id']} "
            f"(Trang {chunk['page']}) ---"
        )
        print("Độ dài:", len(chunk["text"]))
        print(chunk["text"])


if __name__ == "__main__":
    create_chunks()

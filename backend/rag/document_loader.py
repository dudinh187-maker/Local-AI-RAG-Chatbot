import json
from pathlib import Path
from pypdf import PdfReader

PROJECT_ROOT = Path(__file__).resolve().parents[2]
PDF_PATH = PROJECT_ROOT / "02_Data" / "raw" / "bang_gia_cloud_vps.pdf"
OUTPUT_PATH = PROJECT_ROOT / "02_Data" / "processed" / "extracted_text.jsonl"


def read_pdf(pdf_path: Path):
    """Đọc PDF và trích xuất nội dung theo từng trang."""
    reader = PdfReader(str(pdf_path))
    pages = []

    for page_number, page in enumerate(reader.pages, start=1):
        text = (page.extract_text() or "").strip()

        # Bỏ qua trang không có văn bản (như trang bìa ảnh hoặc trang trắng)
        if not text:
            continue

        pages.append({
            "source": pdf_path.name,  # Bổ sung lưu tên file theo đề xuất
            "page": page_number,
            "text": text
        })

    # Kiểm tra trường hợp toàn bộ file là PDF scan (không trích xuất được chữ nào)
    if not pages:
        raise ValueError(
            f"File '{pdf_path.name}' có thể là PDF scan hoặc không có lớp văn bản. "
            "Hệ thống hiện chưa hỗ trợ OCR."
        )

    return pages


def save_pages(pages, output_path: Path):
    """Lưu nội dung từng trang dưới dạng JSONL."""
    output_path.parent.mkdir(parents=True, exist_ok=True)

    with open(output_path, "w", encoding="utf-8") as file:
        for page in pages:
            file.write(json.dumps(page, ensure_ascii=False) + "\n")


def main():
    if not PDF_PATH.exists():
        print(f"Không tìm thấy file PDF: {PDF_PATH}")
        return

    try:
        pages = read_pdf(PDF_PATH)
    except ValueError as e:
        print(f"Lỗi trích xuất: {e}")
        return

    save_pages(pages, OUTPUT_PATH)

    print(f"File nguồn: {PDF_PATH.name}")
    print(f"Số trang trích xuất có nội dung: {len(pages)}")
    print(f"Đã lưu tại: {OUTPUT_PATH}")

    for page in pages:
        print(f"\n--- {page['source']} | Trang {page['page']} ---")
        print(page["text"][:500])


if __name__ == "__main__":
    main()
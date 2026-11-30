
import json
from pathlib import Path

from pypdf import PdfReader


# Xác định thư mục gốc của project
PROJECT_ROOT = Path(__file__).resolve().parents[2]

# Đường dẫn PDF đầu vào
PDF_PATH = PROJECT_ROOT / "02_Data" / "raw" / "bang_gia_cloud_vps.pdf"

# Đường dẫn lưu nội dung đã trích xuất
OUTPUT_PATH = (
    PROJECT_ROOT
    / "02_Data"
    / "processed"
    / "extracted_text.jsonl"
)


def read_pdf(pdf_path: Path):
    """Đọc PDF và trích xuất nội dung theo từng trang."""

    reader = PdfReader(str(pdf_path))
    pages = []

    for page_number, page in enumerate(reader.pages, start=1):
        text = page.extract_text() or ""

        pages.append({
            "page": page_number,
            "text": text.strip()
        })

    return pages


def save_pages(pages, output_path: Path):
    """Lưu nội dung từng trang dưới dạng JSONL."""

    output_path.parent.mkdir(parents=True, exist_ok=True)

    with open(output_path, "w", encoding="utf-8") as file:
        for page in pages:
            file.write(
                json.dumps(page, ensure_ascii=False) + "\n"
            )


def main():
    if not PDF_PATH.exists():
        print(f"Không tìm thấy file PDF: {PDF_PATH}")
        return

    pages = read_pdf(PDF_PATH)
    save_pages(pages, OUTPUT_PATH)

    print(f"So trang PDF: {len(pages)}")
    print(f"So trang trich xuat: {len(pages)}")
    print(f"Da luu tai: {OUTPUT_PATH}")

    for page in pages:
        print(f"\n--- Trang {page['page']} ---")
        print(page["text"][:500])


if __name__ == "__main__":
    main()

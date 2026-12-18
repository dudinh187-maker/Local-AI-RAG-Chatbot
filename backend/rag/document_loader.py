import io
import json
from pathlib import Path
from pypdf import PdfReader

PROJECT_ROOT = Path(__file__).resolve().parents[2]


def read_pdf(pdf_path: Path) -> list[dict]:
    """Đọc PDF từ đường dẫn tệp và trích xuất nội dung theo từng trang (giữ nguyên từ document_loader.py)."""
    reader = PdfReader(str(pdf_path))
    pages = []
    for page_number, page in enumerate(reader.pages, start=1):
        text = (page.extract_text() or "").strip()
        pages.append({"page": page_number, "text": text})
    return pages


def extract_uploaded_pages(filename: str, raw_bytes: bytes) -> list[dict]:
    """
    Trích xuất danh sách trang [{"page": int, "text": str}] từ tệp PDF, DOCX, TXT, MD
    do Quản trị viên tải lên trang /admin (US-07).
    """
    lower = (filename or "").lower()

    if lower.endswith(".pdf"):
        reader = PdfReader(io.BytesIO(raw_bytes))
        pages = []
        for idx, page in enumerate(reader.pages, start=1):
            text = (page.extract_text() or "").strip()
            if text:
                pages.append({"page": idx, "text": text})
        return pages

    if lower.endswith(".docx"):
        from docx import Document

        doc = Document(io.BytesIO(raw_bytes))
        paragraphs = [p.text.strip() for p in doc.paragraphs if p.text and p.text.strip()]
        full_text = "\n\n".join(paragraphs).strip()
        return [{"page": 1, "text": full_text}] if full_text else []

    if lower.endswith((".txt", ".md")):
        text = raw_bytes.decode("utf-8", errors="replace").strip()
        return [{"page": 1, "text": text}] if text else []

    raise ValueError("Định dạng tệp chưa hỗ trợ. Hãy chọn PDF, DOCX, TXT hoặc Markdown (.md).")


def save_pages(pages: list[dict], output_path: Path) -> None:
    output_path.parent.mkdir(parents=True, exist_ok=True)
    with open(output_path, "w", encoding="utf-8") as file:
        for page in pages:
            file.write(json.dumps(page, ensure_ascii=False) + "\n")

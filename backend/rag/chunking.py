import io
import re
from pypdf import PdfReader


def extract_uploaded_pages(filename: str, raw_bytes: bytes) -> list[dict]:
    """Trích xuất trang văn bản từ PDF, DOCX, TXT, MD phục vụ tải tài liệu trên trang /admin."""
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
        from docx.table import Table

        blocks = []
        for block in doc.iter_inner_content():
            if not isinstance(block, Table):
                if block.text.strip():
                    blocks.append(block.text.strip())
                continue
            rows = []
            for row in block.rows:
                cells = [" ".join(c.text.split()).replace("|", r"\|") for c in row.cells]
                if any(cells):
                    rows.append([""] * row.grid_cols_before + cells + [""] * row.grid_cols_after)
            if rows:
                rows.insert(1, ["---"] * len(rows[0]))
                blocks.append("\n".join("| " + " | ".join(row) + " |" for row in rows))
        full_text = "\n\n".join(blocks)
        return [{"page": 1, "text": full_text}] if full_text else []

    if lower.endswith((".txt", ".md")):
        text = raw_bytes.decode("utf-8", errors="replace").strip()
        return [{"page": 1, "text": text}] if text else []

    raise ValueError("Định dạng tệp chưa hỗ trợ. Hãy chọn PDF, DOCX, TXT hoặc Markdown (.md).")


def extract_between(text: str, start_marker: str, end_marker: str) -> str:
    """Lấy nội dung nằm giữa hai mốc văn bản (kế thừa từ chunking.py gốc)."""
    start = text.find(start_marker)
    if start == -1:
        raise ValueError(f"Không tìm thấy: {start_marker}")
    end = text.find(end_marker, start)
    if end == -1:
        raise ValueError(f"Không tìm thấy: {end_marker}")
    return text[start:end].strip()


def split_by_headings(text: str, headings: list[str]) -> list[str]:
    """Chia nội dung theo các tiêu đề chủ đề (kế thừa từ chunking.py gốc)."""
    positions = []
    for heading in headings:
        pos = text.find(heading)
        if pos == -1:
            raise ValueError(f"Không tìm thấy tiêu đề: {heading}")
        positions.append((pos, heading))

    positions.sort()
    chunks = []
    for i, (start, _) in enumerate(positions):
        end = positions[i + 1][0] if i + 1 < len(positions) else len(text)
        content = text[start:end].strip()
        if content:
            chunks.append(content)
    return chunks


def _split_markdown_section(
    raw_text: str,
    page_num: int | None,
    max_chars: int = 750,
    overlap_lines: int = 1,
) -> list[dict]:
    """Cắt nội dung Markdown theo tiêu đề (#, ##, ###) và gắn Context Header vào đầu mỗi chunk."""
    lines = raw_text.splitlines()
    current_h1 = ""
    current_h2 = ""
    sections: list[tuple[str, list[str]]] = []
    buffer: list[str] = []

    def _build_header(h1: str, h2: str) -> str:
        parts = []
        if h1:
            parts.append(f"Dịch vụ: {h1}")
        if h2:
            parts.append(f"Mục: {h2}")
        return f"[{' | '.join(parts)}]" if parts else ""

    def _flush():
        nonlocal buffer
        cleaned = [ln.strip() for ln in buffer if ln.strip() and ln.strip() != "---"]
        if cleaned:
            sections.append((_build_header(current_h1, current_h2), cleaned))
        buffer = []

    for raw_line in lines:
        line = raw_line.strip()
        if line.startswith("# ") and not line.startswith("##"):
            _flush()
            current_h1 = line[2:].strip()
            current_h2 = ""
        elif line.startswith("## "):
            _flush()
            current_h2 = line[3:].strip()
        elif line.startswith("### "):
            _flush()
            base_h2 = current_h2.split(" - ")[0] if current_h2 else ""
            sub_h3 = line[4:].strip()
            current_h2 = f"{base_h2} - {sub_h3}" if base_h2 else sub_h3
        else:
            buffer.append(raw_line)
    _flush()

    md_chunks: list[dict] = []
    for header, sec_lines in sections:
        prefix = f"{header}\n" if header else ""
        # Group contiguous Markdown table rows (`| ... |`) as atomic blocks so tables aren't split mid-row
        blocks: list[list[str]] = []
        i = 0
        while i < len(sec_lines):
            if sec_lines[i].startswith("|"):
                tbl: list[str] = []
                while i < len(sec_lines) and sec_lines[i].startswith("|"):
                    tbl.append(sec_lines[i])
                    i += 1
                blocks.append(tbl)
            else:
                blocks.append([sec_lines[i]])
                i += 1

        current_lines: list[str] = []
        current_len = len(prefix)

        for block in blocks:
            block_len = sum(len(x) + 1 for x in block)
            if current_lines and (current_len + block_len > max_chars):
                text_out = f"{prefix}" + "\n".join(current_lines)
                if len(text_out) >= 15:
                    md_chunks.append({"page": page_num, "text": text_out})
                # Avoid carrying broken table rows as overlap
                carry = (
                    current_lines[-overlap_lines:]
                    if overlap_lines > 0 and not current_lines[-1].startswith("|")
                    else []
                )
                current_lines = list(carry)
                current_len = len(prefix) + sum(len(x) + 1 for x in current_lines)

            current_lines.extend(block)
            current_len += block_len

        if current_lines:
            text_out = f"{prefix}" + "\n".join(current_lines)
            if len(text_out) >= 15:
                md_chunks.append({"page": page_num, "text": text_out})

    return md_chunks


def split_pages_into_chunks(
    pages: list[dict],
    max_chars: int = 900,
    overlap_chars: int = 120,
) -> list[dict]:
    """
    Tách danh sách trang [{"page": int, "text": str}] thành các đoạn chunk sạch,
    hỗ trợ tách theo tiêu đề Markdown (#, ##, ###) hoặc đoạn văn bản cho trang /admin (US-07).
    """
    chunks: list[dict] = []

    for item in pages:
        page_num = item.get("page")
        raw_text = (item.get("text") or "").replace("\r\n", "\n").strip()
        if not raw_text:
            continue

        if re.search(r"(?m)^#{1,3}\s+\S+", raw_text):
            chunks.extend(_split_markdown_section(raw_text, page_num, max_chars=750, overlap_lines=1))
            continue

        blocks = [b.strip() for b in re.split(r"\n\s*\n+", raw_text) if b.strip()]
        buffer = ""

        for block in blocks:
            candidate = f"{buffer}\n\n{block}".strip() if buffer else block
            if len(candidate) <= max_chars:
                buffer = candidate
            else:
                if buffer:
                    chunks.append({"page": page_num, "text": buffer})
                if len(block) <= max_chars:
                    buffer = block
                else:
                    # Tách thêm các đoạn quá dài theo kích thước cửa sổ trượt
                    step = max(200, max_chars - overlap_chars)
                    for idx in range(0, len(block), step):
                        sub = block[idx : idx + max_chars].strip()
                        if len(sub) >= 15:
                            chunks.append({"page": page_num, "text": sub})
                    buffer = ""

        if buffer and len(buffer) >= 15:
            chunks.append({"page": page_num, "text": buffer})

    return chunks

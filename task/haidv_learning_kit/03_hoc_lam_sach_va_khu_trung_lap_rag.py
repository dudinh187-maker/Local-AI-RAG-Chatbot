"""Buổi 3 · Dọn tủ tài liệu trước khi tư vấn cho khách 168winwin.

Tờ rơi hãng khác phải để riêng. Cắt bảng mất tiêu đề thì số 2 có thể
là số bản lưu hoặc số ngày. Ba bản sao của một hướng dẫn còn có thể
chiếm hết Top-3. Vì vậy ta lọc, chia đoạn rồi mới so trùng trước khi lập chỉ mục.

Coi mỗi đoạn là một mũi tên có tọa độ là số lần từng từ xuất hiện.
Cosine = tích vô hướng / (độ dài A × độ dài B). Hai hướng càng gần,
điểm càng gần 1. Trên 0,90 chỉ là tín hiệu cần xem lại, nhất là khi đổi số.
"""

import re
from collections import Counter
from math import hypot


def chunks(text):
    block = []
    table = None
    for line in text.splitlines() + [""]:  # Dòng trống cuối giúp đẩy khối còn lại.
        is_row = line.strip().startswith("|")  # Giả sử bảng dùng dấu | ở đầu.
        if block and (not line.strip() or is_row != table):
            yield "\n".join(block)  # Giữ tiêu đề, đường phân cách và mọi hàng.
            block = []
        if line.strip():
            block.append(line)  # Không sửa khoảng trắng trong hàng.
            table = is_row


def cosine(a, b):
    x, y = (Counter(re.findall(r"\w+", s.casefold())) for s in (a, b))
    dot = sum(count * y[word] for word, count in x.items())  # Từ thiếu có số đếm 0.
    length = hypot(*x.values()) * hypot(*y.values())
    return dot / length if length else 0.0  # Tránh chia cho 0 với đoạn chỉ có dấu.


def clean(text):
    kept, review = [], []
    for part in chunks(text):
        if re.search(r"\b(?:vietnix|gcn)\b", part, re.I):
            review.append(("Khác hãng", part))  # Cách ly cả khối, tránh đổi tên rồi gán nhầm.
            continue
        best = max((cosine(part, old) for old in kept), default=0)
        if best > 0.90:
            review.append(("Gần trùng", part))  # Người duyệt kiểm tra trước khi xóa.
        else:
            kept.append(part)
    return kept, review


if __name__ == "__main__":
    # Bài tập: đổi 2 thành 3 trong câu gần trùng. Vì sao vẫn phải đọc lại?
    note = "168winwin sao lưu vào tối thứ 7 hàng tuần và giữ 2 bản"
    table = "| Dịch vụ | Bản lưu |\n| --- | --- |\n| Backup | 2 |"
    copy = note + " nhé"
    raw = f"Vietnix ưu đãi\n\nGCN-BG-0001\n\n{note}\n{table}\n{copy}"
    kept, review = clean(raw)
    print("Giữ", *kept, sep="\n")
    print("Chờ duyệt", review, "Cosine", round(cosine(note, copy), 3))
    assert kept == [note, table]
    assert [why for why, _ in review] == ["Khác hãng", "Khác hãng", "Gần trùng"]
    assert cosine(note, note.replace("2", "3")) > 0.90
    assert cosine("", note) == 0
    print("Đạt · Bảng còn nguyên trong một đoạn.")

"""Buổi 4 · M4 Validator giống người soát hóa đơn trước khi gửi khách.

Khách 168winwin hỏi hai gói chênh nhau bao nhiêu. Nếu giá tháng là
100.000đ và 160.000đ, số 60.000đ không có trong bảng nhưng suy ra được.
Chặn câu đúng gọi là dương tính giả. rag_01 so sánh VPS Singapore và
Việt Nam, rag_04 hỏi SLA và hỗ trợ. Các số đo kỹ thuật không phải giá.

Mô phỏng ý tưởng grounded_prices ở backend/services/validator.py.
Dùng giá giả định từ SQL và đoạn RAG đã duyệt, cùng đơn vị và kỳ hạn.
Chỉ mở phép tính khi yêu cầu đã xác định đúng hai gói. Ngữ pháp nhỏ
bên dưới dùng để học, không xác minh được mọi cách viết tiền hay sự thật về SLA.
"""

import re

# Chỉ nhận số tiền nguyên kèm đơn vị, tránh bắt nhầm 24/7, 99,9% và 168winwin.
MONEY = re.compile(r"(?<![\w.,])(\d{1,3}(?:\.\d{3})+|\d+)\s*(?:đ|vnd|₫)(?!\w)", re.I)


def prices(text):
    return [int(n.replace(".", "")) for n in MONEY.findall(text)]  # Quy về đồng.


def valid(answer, plans, rag, operation=None):
    grounded_prices = set(plans.values()) | set(prices(rag))  # Chỉ lấy từ bằng chứng.
    amounts = prices(answer)  # Xét tất cả số tiền, kể cả số cuối câu.
    if operation is None:
        return all(n in grounded_prices for n in amounts)  # Không có giá thì qua cổng giá.
    if len(plans) != 2 or len(amounts) != 1:
        return False  # Mẫu tính toán chỉ cho phép một kết quả duy nhất.
    a, b = plans.values()
    if operation == "chênh":
        return amounts[0] == abs(a - b)  # Không phụ thuộc thứ tự hai gói.
    if operation == "tổng":
        return amounts[0] == a + b
    return False  # Chưa có quy tắc cho phép tính này.


if __name__ == "__main__":
    # Bài tập: dự đoán trường hợp nào bị chặn nếu chỉ tra tập giá gốc.
    plans = {"A": 100_000, "B": 160_000}
    rag = "Phí cài đặt minh họa 20.000 VND."
    cases = [
        ("rag_01", "So sánh 2 vùng VPS theo độ trễ tính bằng ms.", None, True),
        ("rag_04", "Đọc mục SLA 99,9% và hỗ trợ 24/7.", None, True),
        ("Có nguồn", "A 100.000đ, cài đặt 20000₫.", None, True),
        ("Bịa thêm", "A 100.000đ, phí 90000đ.", None, False),
        ("Đúng chênh", "Chênh 60.000đ.", "chênh", True),
        ("Đúng tổng", "Tổng 260.000đ.", "tổng", True),
        ("Nhầm phép", "Tổng 60.000đ.", "tổng", False),
        ("Giá gói bịa", "Giá 60.000đ.", None, False),
    ]
    for label, answer, op, expected in cases:
        ok = valid(answer, plans, rag, op)
        print(label, "→", "qua" if ok else "chặn", answer)
        assert ok == expected, label
    assert not valid("Tổng 260000đ", {}, rag, "tổng")
    print("Đạt · Vẫn cần đối chiếu tên gói, vì tráo giá A và B có thể lọt.")

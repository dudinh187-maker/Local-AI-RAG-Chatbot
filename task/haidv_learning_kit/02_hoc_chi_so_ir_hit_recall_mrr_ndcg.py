"""Buổi 2 · Đánh giá như tìm giấy tờ trong ba ngăn đầu.

Khách 168winwin hỏi cả SLA lẫn sao lưu. Tìm thấy SLA ở ngăn hai là
đã trúng (Hit = 1), nhưng mới đủ một nửa (Recall = 1/2) và chỉ một
trong ba ngăn hữu ích (Precision = 1/3). RR = 1/2 vì phải mở hai ngăn.
MRR lấy trung bình RR của nhiều câu, kể cả câu trượt có RR = 0.

nDCG thưởng nguồn đúng ở gần đầu. Với nhãn đúng/sai, mỗi nguồn đúng
đóng góp 1/log2(hạng + 1). Chia tổng này cho tổng tốt nhất có thể ở K.
"""

from math import isclose, log2


def evaluate(ranking, gold, k):
    if k < 1 or not gold:
        raise ValueError("Cần K dương và ít nhất một nguồn chuẩn")
    seen = set()  # Một tài liệu có thể xuất hiện dưới nhiều chunk.
    ranks = []
    for i, source in enumerate(ranking, 1):
        if source in gold and source not in seen:
            ranks.append(i)  # Vẫn giữ vị trí thật, bản lặp làm phí một chỗ.
            seen.add(source)
    top = [i for i in ranks if i <= k]  # Chỉ xét cửa sổ K cho bốn chỉ số @K.
    n = len(top)
    dcg = sum(1 / log2(i + 1) for i in top)
    ideal = sum(1 / log2(i + 1) for i in range(1, min(k, len(gold)) + 1))
    return {
        "Hit": int(n > 0),  # Chỉ cần một nguồn đúng.
        "Recall": n / len(gold),  # Mẫu số là số nguồn cần tìm.
        "Precision": n / k,  # Thiếu kết quả vẫn tính chỗ trống.
        "RR": 1 / ranks[0] if ranks else 0,  # Xét toàn danh sách.
        "nDCG": dcg / ideal,
    }


def mrr(results):
    return sum(row["RR"] for row in results) / len(results)  # Mỗi câu một phiếu.


if __name__ == "__main__":
    # Bài tập: chuyển backup từ hạng 4 lên đầu rồi so sánh nDCG.
    gold = {"sla", "backup"}
    a = evaluate(["giá", "sla", "sla", "backup"], gold, 3)
    b = evaluate(["backup", "sla", "giá"], gold, 3)
    miss = evaluate([], gold, 3)
    print("Trước", a, "Sau", b, "MRR ba câu", mrr([a, b, miss]))
    assert a["Hit"] == 1 and a["Recall"] == 0.5 and a["Precision"] == 1 / 3
    assert isclose(a["nDCG"], 0.3868528072) and b["nDCG"] == 1
    assert mrr([a, b, miss]) == 0.5
    late = evaluate(["a", "b", "c", "sla"], gold, 3)
    assert late["Hit"] == 0 and late["RR"] == 0.25
    print("Đạt · Hit không đo độ đầy đủ.")

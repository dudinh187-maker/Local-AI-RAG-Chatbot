"""Buổi 1 · Khách 168winwin hỏi 'VPS Singapore chậm do đâu?'.

Một bạn tìm theo ý (dense), hiểu 'chậm' gần với 'độ trễ'. Bạn kia dò
từ khóa, rất giỏi tìm đúng tên Singapore nhưng cũng nhặt cả quảng cáo.
RRF cho mỗi bạn một phiếu 1/(60 + hạng), hạng đầu là 1. Cộng phiếu
giúp tránh cộng trực tiếp hai loại điểm khác thang đo.

Ta cho sẵn điểm như vừa lấy từ hai máy tìm kiếm để cô lập bước trộn.
BM25 tính đến độ hiếm, số lần gặp từ và độ dài văn bản. Trong dự án,
FTS của PostgreSQL dùng ts_rank_cd, khác công thức BM25. Xem
backend/rag/retriever.py, hàm _fuse_hybrid_rrf. Ở đây hai trọng số bằng 1.
"""

# Mỗi dòng gồm tên đoạn, điểm dense giả lập, điểm từ khóa và số từ được thưởng.
ROWS = [
    ("Độ trễ đường truyền", 0.99, 2, 0),
    ("VPS Singapore khuyến mãi", 0.80, 9, 2),
    ("VPS Singapore bảng giá", 0.70, 8, 2),
    ("VPS Singapore tuyển dụng", 0.10, 6, 2),
]
GOLD = ROWS[0][0]  # Chỉ đoạn này giải thích nguyên nhân.


def fuse(cap):
    scores = {}  # Gom phiếu theo cùng một đoạn.
    for column in (1, 2):  # Lần lượt lấy điểm dense rồi từ khóa.
        ordered = sorted(ROWS, key=lambda row: row[column], reverse=True)
        for rank, row in enumerate(ordered, start=1):  # Hạng nhỏ được nhiều điểm.
            name = row[0]
            scores[name] = scores.get(name, 0) + 1 / (60 + rank)
    for name, _, _, hits in ROWS:
        scores[name] += min(cap, hits * 0.002)  # Chỉ thưởng một lần sau khi trộn.
    return sorted(scores.items(), key=lambda pair: pair[1], reverse=True)


if __name__ == "__main__":
    # Bài tập: thử trần 0.0001 trước khi xem đáp án. Đoạn đúng còn ở đâu?
    for limit in (0, 0.0001, 0.02):
        print(f"Trần {limit} | dấu * là nguồn đúng")
        for i, (name, score) in enumerate(fuse(limit), 1):
            print(i, f"{score:.6f}", name, "*" if name == GOLD else "")
    pure = dict(fuse(0))
    assert pure[GOLD] == 1 / 61 + 1 / 64
    gap = pure[GOLD] - pure[ROWS[-1][0]]  # Khoảng cách với đối thủ yếu nhất.
    assert 0.0001 < gap < 0.004
    assert GOLD in dict(fuse(0.0001)[:3])
    assert GOLD not in dict(fuse(0.02)[:3])  # Cả ba đoạn nhiễu đều vượt lên.
    print("Đạt · Khoảng cách trước thưởng", round(gap, 6))

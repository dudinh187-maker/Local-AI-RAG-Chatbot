"""Buổi 5 · Dạy nhân viên 168winwin cách hỏi tiếp, giữ bảng giá ở SQL.

Cho học viên luyện đúng đề thi rồi chấm lại sẽ làm điểm cao giả tạo.
OPT-10 cần tách Bộ 30 câu và tập kiểm tra riêng trước khi huấn luyện.
QLoRA giữ cố định mô hình nền đã lượng tử hóa và học các ma trận nhỏ
LoRA. Bài này chỉ chuẩn bị hội thoại, mỗi dòng JSONL chứa một mẫu.

Ví dụ dùng dữ liệu giả. Loại cả hội thoại nghi có thông tin cá nhân (PII).
Regex chỉ bắt một số mẫu phổ biến. Cần duyệt tay cả tên, địa chỉ, mã lạ,
câu diễn đạt lại và đáp án sao chép trước khi dùng dữ liệu thật.
"""

import json
import re
import unicodedata
from hashlib import sha256


def fingerprint(text):
    lower = text.casefold().replace("đ", "d")  # Đưa chữ về dạng thường.
    split = unicodedata.normalize("NFD", lower)  # Tách dấu khỏi chữ cái.
    key = re.sub("[^a-z0-9]+", "", split)  # Bỏ dấu, khoảng trắng và dấu câu.
    return sha256(key.encode()).hexdigest()  # Dùng so khớp, không dùng để bảo mật PII.


# Q01 đến Q30 theo frozen30_questions_ref.json ngày 31/12/2026.
FROZEN = """
b31e4d53fdc86f804b2c8232bc936f0d73090ce2841e3ff942395c0d6766585d
dab6a61534b762182bfb655ecf1e026f0fd0e407edc8b765ee83da41f1326da9
a900f9e5a66887e57c9fc775e24be1b63a68f5c984b9254d72779e1139638fcc
2e95538e3a59518fb4f74e399036743981314b61f6039b2349eac2f01a49b174
dd9056e404c04e46dc34faa3281e6359de2939aa1fe2f9ee910e667cff90c737
7a016dfa867f47cbee0583895a68d0fe33badf125216f74983bcc1cce3d41d26
5d4f3948d81b912b87317641ff311615cee6707f8245dd05c66e1ea9ae7c5255
16419de47dc5c5347a8e767ee64f1858ebb5ea1de173265829538d1945b4b585
67d5fa02289a47074122e9d4f8dc460b8019a42424aa3504775eff30adf61b6a
6746b24f4be68f9d8a714c01df20f7430902d1d6f22b23e6852bc9a04eee13a3
ee9b51aac02656991b00d5209989b3e5b7333de6dc65e9e260207c211d27470f
8bda94478869c3bf3294973f298f821adfda96b29e51f48188cc1c48d3e8be7b
03bbd9bdec07be18d89b2197850c6e28fd25d49e4d8857b2e34e3644811df7c3
00507f2d661e6d6f73ccdf2922ebbad4cd49ac7ea5e086fc5165d0be55816986
2bd8008af2c9527936f9088d06920ce5ef9e61bb2e7c866f6589115fea23b5e8
a2bd04a5248c14161de5c88cdd363f10503cb68549d517c7f4708b7e01ebb289
c556a00ef1cf8bf4e799aa20d5072b39f2dc2a713df413c78868be00c305a9a6
3aa845b8593d0534bbde2fe4c3da2f2244dbac7c374140a63524ab70b3fc0968
22636c40751439a7c32d84e8f55d5d6f602371adf1f277ac46e915d9934f6ed8
f7da9081c63f5bd26b6391713df1e0d4ce86e842ba3cc56f1521617878a6ae34
c4ee8e3b42ce26a2cb428f30ad5bd67c926f0d747cc717cd0ddb43ca60b2e163
343ed073905a14834a610c965e2551769e5bd75f9eb7b263d695bf7fd05c9321
94d067b4d680a8d1b0eb3a6060c95cc533ed030df55b0874fcaa3361d77a023e
86d30d71b1330a48dae244f12bd5ce9580f6841d19e126d11ac2b01b6c8cbaa3
27fbc5b792efdf30e7f74bc3a608ee02a865238c0e13408d205df9b2b3d15b71
3658284de6adb06adfbc8c97a0066756146ffb8da8494e0b1b6d65c042f91344
8895180c2f5a5d6665f3e47bee86c283aa5447f74c6760cf61368b708901aae8
eee1c8a7d279018877d7ba429d9acfee2e9e947c9567a1ab7c5ab583151ebdc5
c93a56c679c9ccdb4622138b6af8a26109b65c4132cafcc20f08d9b2c5e93ba2
19f72d86f073009503fb7ccb43b03db34ab3546530d92a68986d5002b8946960
""".split()

PII = re.compile(
    r"[\w.+-]+@[\w.-]+\.\w+"  # Địa chỉ email.
    r"|(?<!\d)(?:0|\+?84)(?:[ .()-]*\d){9,10}(?!\d)"  # Điện thoại.
    r"|\b(?:hợp đồng|hop dong|hđ|hd|hnsv)[\s:#-]*[a-z_-]*\d",  # Mã hợp đồng.
    re.I,
)


def prepare(dialogues, held_out):
    excluded = set(FROZEN) | {fingerprint(q) for q in held_out.values()}
    lines = []
    for family, turns in dialogues:
        if family in FROZEN_IDS or family in held_out:  # Giữ cả họ câu ngoài tập học.
            continue
        if not turns or len(turns) % 2:
            raise ValueError("Mỗi lượt khách cần có một câu trả lời")
        if any(PII.search(t) or fingerprint(t) in excluded for t in turns):
            continue  # Soát cả lời khách lẫn lời bot, kể cả lượt sau.
        messages = [{"role": "system", "content": "Bạn tư vấn cho 168winwin."}]
        for i, text in enumerate(turns):
            role = "user" if i % 2 == 0 else "assistant"  # Khách hỏi trước.
            messages.append({"role": role, "content": text})
        lines.append(json.dumps({"messages": messages}, ensure_ascii=False))
    return "\n".join(lines)  # Chỉ tạo chuỗi trong RAM, không ghi log khách hàng.


FROZEN_IDS = {f"Q{i:02}" for i in range(1, 31)}  # Gắn mã nguồn trước khi viết lại câu.


if __name__ == "__main__":
    # Bài tập: thử đưa email vào lượt cuối hoặc đổi chữ hoa của câu kiểm tra.
    safe = ["Tôi hay bị lỗi khi tải ảnh.", "Anh gặp lỗi trên thiết bị nào ạ?",
            "Điện thoại.", "Anh cho em xin nội dung báo lỗi trên điện thoại nhé."]
    held = {"H01": "Làm sao đổi tên máy chủ?"}
    examples = [
        ("T01", safe),
        ("T02", ["VPS LA GI!!!", "Đây là câu Q07 bỏ dấu."]),
        ("Q07", ["Máy chủ ảo nghĩa là sao?", "Câu viết lại có mã nguồn."]),
        ("T03", ["Xin giúp", "Gửi tới test@example.invalid"]),
        ("T04", ["Gọi +84 900 000 000", "Vâng"]),
        ("T05", ["Tra hợp đồng HD-123", "Vâng"]),
        ("T06", safe + ["Làm sao đổi tên máy chủ?", "Để em kiểm tra."]),
    ]
    result = prepare(examples, held)
    rows = [json.loads(line) for line in result.splitlines()]  # Thử đọc lại từng dòng.
    assert len(set(FROZEN)) == 30 and fingerprint("VPS là gì?") == FROZEN[6]
    assert len(rows) == 1 and [m["content"] for m in rows[0]["messages"][1:]] == safe
    assert [m["role"] for m in rows[0]["messages"]] == ["system"] + ["user", "assistant"] * 2
    print(result)
    print("Đạt · Giữ 1 mẫu, loại 6 mẫu.")

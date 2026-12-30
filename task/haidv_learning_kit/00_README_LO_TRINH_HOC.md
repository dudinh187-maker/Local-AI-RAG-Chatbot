# V6-T08 · Haidv tự luyện bảo vệ Đồ án 1

Khách hỏi “Gói nào rẻ hơn và có sao lưu không?”. Hãy vẽ hai nhánh lên giấy. SQL tìm đúng gói và giá, RAG tìm đoạn chính sách. Ghép bằng chứng cho bước trả lời, rồi để M4 kiểm tra trước khi gửi. Khi câu trả lời sai, lần ngược từng bước xem sai từ dữ liệu, tìm kiếm, tính toán hay diễn đạt.

## Cách học

Mở PowerShell từ thư mục dự án. Chạy bằng Python 3.12 như lúc kiểm thử, không dùng `-O` vì sẽ tắt `assert`. Chỉ cần thư viện chuẩn. Mỗi bài độc lập, kể cả khi chép riêng ra máy khác.

```powershell
Set-Location task/haidv_learning_kit
python 01_hoc_hybrid_rrf_va_boost.py
python 02_hoc_chi_so_ir_hit_recall_mrr_ndcg.py
python 03_hoc_lam_sach_va_khu_trung_lap_rag.py
python 04_hoc_validator_va_chong_ao_giac.py
python 05_hoc_chuan_bi_dataset_finetune_jsonl.py
```

Mỗi buổi dành 10 phút đọc ví dụ, 15 phút tính tay trước khi chạy, 15 phút đổi một đầu vào trên bản sao và 5 phút nói lại không nhìn mã. Nếu gặp `AssertionError`, đối chiếu dự đoán với dòng kiểm tra bị sai. Các số trong bài là minh họa, không dùng làm kết quả đo hệ thống hay báo giá.

## Năm buổi theo tiêu chí giảng viên

Theo phần tổng hợp P1–P5 trong báo cáo đánh giá dự án, không tự gán trọng số. Thứ tự học đi từ truy vấn đến dữ liệu huấn luyện.

| Buổi | Tiêu chí | Thực hành và bằng chứng cần trình bày |
|---|---|---|
| 1 · Bài 01 | P1 · Tốc độ truy vấn kiến thức | Lập bảng hạng dense, FTS và RRF. Giải thích vì sao tăng số ứng viên từ 10 lên 15 có thể tăng công việc trộn. Khi đo thật, giữ nguyên câu hỏi và trạng thái cache, ghi thời gian từ lúc bắt đầu truy vấn đến lúc có nguồn. |
| 2 · Bài 02 | P3 · Độ chính xác câu trả lời | Tính năm chỉ số, chỉ ra nguồn còn thiếu. Đọc câu trả lời và đối chiếu từng ý với đáp án chuẩn. Ghi riêng lỗi thiếu nguồn và lỗi có nguồn nhưng trả lời sai. |
| 3 · Bài 03 | P4 · Chất lượng dữ liệu đầu vào | Cho xem bảng trước và sau khi chia. Đọc hai câu chỉ khác số bản lưu, giải thích vì sao cần người duyệt chính sách. |
| 4 · Bài 04 | P2 · Tốc độ phản hồi tin nhắn và P3 | Vẽ mốc gửi tin → có nguồn → kiểm tra → hiển thị. Giả sử gửi ở 0 ms, có nguồn ở 80 ms, hiện chữ đầu ở 450 ms, xong ở 900 ms. Báo riêng 450 ms và 900 ms. Nếu kiểm tra lại làm chậm 50 ms sau chữ đầu, chỉ mốc cuối tăng lên 950 ms. |
| 5 · Bài 05 | P5 · Training và RAG | Đọc một dòng JSONL, giải thích sáu mẫu bị loại và thử thêm một mẫu viết lại có mã Q07. Phân biệt học cách hỏi tiếp với tra cứu giá mới. |

Khi bảo vệ P1 và P2, lấy số từ cùng lần chạy thật, ghi rõ máy, mô hình và cache. Sắp thời gian tăng dần để báo trung vị và P95 (mốc bao phủ khoảng 95% lượt). Các script này không gọi máy chủ nên không đo được độ trễ của chatbot.

## Mười câu phản biện và gợi ý trả lời

1. **Vì sao cần tìm theo cả nghĩa và từ khóa?** Dense nối “chậm” với “độ trễ”. Từ khóa giữ lợi thế khi khách gõ chính xác mã gói. Hai danh sách có thể bổ sung nguồn cho nhau.
2. **Số 60 trong RRF có phải lấy 60 đoạn?** Đây là hằng số làm dịu chênh lệch giữa các hạng. Hạng 1 được 1/61, hạng 2 được 1/62. Số đoạn lấy và số đoạn giữ lại là hai tham số riêng.
3. **Tăng thưởng từ khóa có luôn tốt?** Bài 01 có khoảng cách chỉ 0,00052 giữa đoạn đúng và đoạn cuối. Thưởng 0,004 đẩy đoạn đúng từ hạng 2 xuống 4. Muốn chọn trần, chạy cùng bộ câu với và không có thưởng rồi so cả chất lượng lẫn thời gian.
4. **Hit@3 đạt 100% thì đã tìm đủ chưa?** Nếu mỗi câu cần hai nguồn và chỉ tìm đúng một, Hit@3 vẫn đạt 100% còn Recall@3 chỉ đạt 50%. Precision@3 là 1/3 nếu mỗi câu có đúng một kết quả hữu ích.
5. **Khi nào MRR bỏ sót cải thiện?** Giữ nguồn đúng đầu ở hạng 1, đưa nguồn đúng thứ hai từ hạng 4 lên 2. RR vẫn bằng 1 nhưng nDCG@3 tăng. Cả hai đều chưa chứng minh bot diễn giải đúng.
6. **Truy vấn nhanh sao khách vẫn phải đợi?** Sau khi lấy nguồn còn có tạo câu, kiểm tra và truyền dữ liệu. So thời gian từng bước với lúc hiện chữ đầu và lúc nhận đủ để xác định chỗ chậm.
7. **Cosine trên 0,90 có đủ để xóa?** Hai chính sách trái nhau có thể chỉ khác một chữ số. Cách ly, kiểm tra ngày hiệu lực và nguồn có thẩm quyền. Với bảng quá dài, chia theo hàng và lặp tiêu đề ở mỗi phần.
8. **Vì sao M4 có thể chặn nhầm rag_01 và rag_04?** Nếu coi mọi con số là tiền, số vùng hoặc phần trăm SLA dễ bị gắn cờ. Bài 04 mô phỏng rủi ro này bằng hai câu theo chủ đề trong `backend/eval_set.json`. Qua kiểm tra giá vẫn phải kiểm tra nội dung kỹ thuật.
9. **Cho phép số tiền mới có mở đường bịa giá?** Với đúng hai gói cùng kỳ hạn, chỉ chấp nhận kết quả tính lại theo yêu cầu. Chênh 60.000đ hợp lệ không cho phép báo giá gói 60.000đ. Cần kiểm tra thêm từng cặp mã gói và giá để tránh tráo giá.
10. **Làm sao chứng minh QLoRA có ích?** Tách trước Bộ 30 câu và tập kiểm tra độc lập theo nhóm hội thoại. So mô hình gốc với mô hình có adapter trên cùng nguồn, chấm riêng giọng văn, khả năng hỏi tiếp và độ đúng dữ kiện. OPT-10 hướng tới 300–500 mẫu sạch. Bài 05 chỉ chuẩn bị mẫu, chưa huấn luyện.

## Điểm cần kiểm lại khi chuyển sang dữ liệu thật

Bài 05 dùng dấu vân tay của 30 câu trong `reports/Danh_gia_bao_cao/31-12-2026/03_Benchmark/frozen30_questions_ref.json`. Khi đề thay đổi phải cập nhật danh sách. Mã nhóm giúp loại câu viết lại nếu biết xuất xứ. Với câu không rõ nguồn, cần so nghĩa và duyệt thủ công cả hai vai để tìm thông tin cá nhân hoặc nội dung lộ đề. Không đưa hội thoại thật chưa duyệt vào bản trình diễn.

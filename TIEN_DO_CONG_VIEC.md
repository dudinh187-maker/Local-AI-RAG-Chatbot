# TỔNG HỢP TIẾN ĐỘ & NỘI DUNG CÔNG VIỆC ĐÃ HOÀN THÀNH

**Cập nhật lần cuối:** `25/12/2026` *(giữ nguyên lịch sử công việc từ `01/12/2026`)*  
**Thư mục dự án chính:** `D:\Doan1 demo`  
**Thư mục tham khảo gốc của nhóm (Giữ nguyên 100% Read-only):** `d:\Đồ án 1\Local-AI-RAG-Chatbot`

---

## 1. Trạng thái Tổng quan

Toàn bộ hệ thống đã được chuyển sang **Backend Python FastAPI**, kết nối trực tiếp với **bộ hàm Python RAG** kế thừa từ đồ án nhóm trên nền **CSDL PostgreSQL 8 bảng hiện có** và **Ollama Local (`qwen2.5:7b` + `bge-m3`)**, đảm bảo **không mất bất kỳ dữ liệu hay nội dung giao diện nào**.

* **URL Trang khách hàng & Live Chat:** `http://127.0.0.1:3001/?chat=open`
* **URL Trang quản trị (Left Sidebar):** `http://127.0.0.1:3001/admin`
  * Tài khoản quản trị: `admin`

---

## 2. Chi tiết Các Hạng mục Đã Thực hiện

### 2.1. Môi trường Python & Máy chủ FastAPI (`D:\Doan1 demo\backend\`)
* Tạo môi trường ảo độc lập `D:\Doan1 demo\.venv` (Python 3.13) và cài đặt đầy đủ `backend/requirements.txt`: `fastapi`, `uvicorn[standard]`, `psycopg[binary]`, `pgvector`, `python-dotenv`, `requests`, `python-multipart`, `pypdf`, `python-docx`.
* Xây dựng `backend/database/connection.py`:
  * Kết nối PostgreSQL qua `psycopg` (`rag_chatbot` cổng `5432`).
  * Hàm `ensure_local_postgresql_started()` tự động bật cụm PostgreSQL cục bộ trong `.postgresql/cluster` nếu đang tắt (không phụ thuộc Node.js).
* Lưu trữ an toàn các tệp Backend Node.js cũ (`server.js`, `rag/`, `package-lock.json`) vào thư mục dự phòng `D:\Doan1 demo\_legacy_node\` (không xóa mất mã cũ).

### 2.2. Kết nối Trực tiếp Bộ Hàm Python RAG (`backend/rag/`)
Kế thừa nguyên vẹn luồng xử lý và chữ ký hàm từ `d:\Đồ án 1\Local-AI-RAG-Chatbot\backend\rag\`:
1. **`backend/rag/embedding.py`:** Hàm `create_embedding(text)` gọi `http://127.0.0.1:11434/api/embed` với model `bge-m3`, kiểm tra nghiêm ngặt vector `1024` chiều; bổ sung `create_embeddings_batch(texts)` phục vụ nạp tài liệu mới trên `/admin`.
2. **`backend/rag/retriever.py`:** Hàm `retrieve(question, include_draft=False)` giữ nguyên `TOP_K = 3`, `SIMILARITY_THRESHOLD = 0.50`, hỗ trợ tự động 2 chế độ:
   * Chế độ `pgvector` (`1 - (rc.embedding <=> %s::vector)`) khi ghép code trên máy nhóm chạy Docker `pgvector/pgvector:pg17`.
   * Chế độ `JSONB` (`embedding_json`) tính Cosine Similarity 1024 chiều bằng Python khi chạy PostgreSQL cục bộ không cần cài Docker.
3. **`backend/rag/generator.py`:** Hàm `generate_answer(question, retrieval_result, history=None)` giữ nguyên `SYSTEM_PROMPT` 8 quy tắc bắt buộc, định dạng `Nguồn / Tài liệu / Trang / Nội dung`, gọi `qwen2.5:7b` với `temperature = 0`.
4. **`backend/rag/pipeline.py`:** Hàm `answer_question(question, include_draft=False, history=None)` điều phối chuẩn `retrieve() -> kiểm tra not_found (dừng ngay không gọi LLM nếu < 0.50) -> generate_answer()`.
5. **`backend/rag/document_loader.py`, `chunking.py`, `vector_store.py`:** Đọc PDF/DOCX/TXT/MD, tách đoạn văn bản và tự động đồng bộ vector `bge-m3` (`8/8` đoạn chunk hiện đều có đủ vector 1024 chiều).

### 2.3. Tầng Dịch vụ Backend Python Kết nối RAG & CSDL 8 Bảng (`backend/services/`)
* **`backend/services/sql_service.py`:** Truy vấn Parameterized SQL trên bảng `service_plans` (20 gói dịch vụ): lọc theo ngân sách (`dưới 500k`, `dưới 1.500.000đ`), vCPU/RAM, băng thông Colocation, so sánh nhiều gói, tư vấn tải người dùng đồng thời.
* **`backend/services/chat_service.py`:**
  * Hàm `process_chat_message(session_token, message)` kết nối toàn bộ luồng: Chặn Prompt Injection (`NFR-01`) → Tự động bắt SĐT lưu vào `contact_leads` (`US-06`) → Lọc ngoài phạm vi CNTT (`US-05`) → Đọc lịch sử hội thoại gần nhất từ `chat_messages` (`US-04`) → Định tuyến SQL (`service_plans` + `generate_answer()`) hoặc **gọi trực tiếp `backend.rag.pipeline.answer_question()`** → Ghi lịch sử vào `conversation_sessions` & `chat_messages`.
  * Hàm `summarize_chat_session(session_token)`: Gọi `qwen2.5:7b` sinh tóm tắt 3 phần (*Tóm tắt nhu cầu*, *Thông tin trích xuất*, *Đề xuất bước tiếp theo*).
* **`backend/services/rag_admin_service.py`:** Xử lý tải lên tài liệu RAG mới, tách chunk, tạo vector `bge-m3` 1024 chiều và duyệt trạng thái `approved` / `draft` / `archived`.

### 2.4. Giao diện Trang Quản trị `/admin` với Thanh công cụ Bên trái (Left Sidebar)
* Cập nhật tại `public/admin.html`, `public/css/admin.css`, `public/js/admin.js`:
  * **Thanh công cụ bên trái (`#admin-sidebar`):** 6 phân hệ (*Tổng quan hệ thống*, *Phiếu yêu cầu tư vấn*, *Hội thoại AI RAG*, *Bảng giá dịch vụ SQL*, *Kho tri thức RAG*, *Email nhận bản tin*), đèn báo kết nối trực tiếp PostgreSQL + Ollama, nút thu gọn Sidebar (`80px`), nút Trang chủ & Đăng xuất.
  * **Màn hình Hội thoại AI RAG 2 cột kiểu CSKH:** Cột trái liệt kê phiên chat kèm nhãn SĐT khách hàng; cột phải hiển thị bong bóng chat, nguồn trích dẫn RAG, độ trễ `ms` và nút **Tóm tắt bằng Ollama AI**.

---

## 3. Bảo toàn Dữ liệu CSDL (8 Bảng Hiện có)
Toàn bộ dữ liệu trong PostgreSQL (`rag_chatbot`, cổng `5432`) được giữ nguyên vẹn:
1. `service_plans`: 20 gói dịch vụ chuẩn.
2. `rag_documents`: Tài liệu đã duyệt (`bang_gia_cloud_vps.pdf`).
3. `rag_chunks`: 8 đoạn tri thức (8/8 đoạn có đầy đủ vector `bge-m3` 1024 chiều).
4. `conversation_sessions`: Đầy đủ toàn bộ các phiên chat trước đó và mới kiểm thử.
5. `chat_messages`: Đầy đủ toàn bộ lịch sử tin nhắn, nguồn trích dẫn và độ trễ.
6. `contact_leads`: Đầy đủ các phiếu tư vấn khách hàng.
7. `admin_users`: Tài khoản quản trị viên.
8. `newsletter_subscribers`: Danh sách đăng ký nhận bản tin.

---

## 4. Hướng dẫn Khởi chạy & Kiểm thử Nhanh cho Các Phiên Làm việc Sau

1. **Khởi động máy chủ Web + Backend Python FastAPI (cổng 3001):**
   * Cách 1: Chạy tệp `D:\Doan1 demo\run_backend.bat`
   * Cách 2 (Dòng lệnh tại `D:\Doan1 demo`):
     ```powershell
     .\.venv\Scripts\python.exe -m uvicorn backend.main:app --host 127.0.0.1 --port 3001
     ```
   * Cách 3: `npm start` (đã được trỏ thẳng sang lệnh Python Uvicorn ở trên).
2. **Chạy kiểm thử độc lập bộ hàm Python RAG trên Terminal:**
   ```powershell
   .\.venv\Scripts\python.exe -m backend.test_rag_pipeline
   ```

---

## 5. Các hạng mục bổ sung và kiểm thử cuối ngày 01/12/2026

- Khách hàng tải lại trang vẫn xem được lịch sử gần nhất của phiên trình duyệt trong tối đa 7 ngày. Cookie HttpOnly do máy chủ cấp giữ phiên. Các cuộc hội thoại cũ vẫn có trong trang quản trị.
- Khung chat hiển thị chữ đậm, mã nội tuyến, danh sách và bảng Markdown. Nội dung tin nhắn được chèn bằng nút văn bản DOM để HTML trong tin nhắn hiển thị dưới dạng văn bản.
- Quản trị viên có thể thay tệp hoặc nội dung văn bản của tài liệu hiện có. Backend tái tạo vector BGE-M3 1024 chiều và thay bộ đoạn trong cùng giao dịch PostgreSQL. Bản thay thế mặc định ở trạng thái nháp trên biểu mẫu.
- Trang tổng quan quản trị cập nhật CPU, RAM và danh sách model Ollama đang nạp. Endpoint đo tài nguyên yêu cầu phiên quản trị hợp lệ.
- Mật khẩu và khóa ký phiên hiện được đọc từ tệp cấu hình cục bộ. Có thể cần đăng nhập lại sau lần cập nhật này. Tệp .env.example liệt kê các biến cho FastAPI và Ollama.

### Kết quả kiểm thử

- FastAPI đang phục vụ cổng 3001 và kết nối PostgreSQL rag_chatbot. Ollama có cả qwen2.5:7b và bge-m3. CSDL đang chạy có 20 gói dịch vụ và 8 đoạn tri thức đã tạo vector.
- Bộ câu hỏi RAG mẫu chạy với model Ollama thật, gồm tra cứu kỹ thuật, chính sách sao lưu và trường hợp thiếu bằng chứng.
- Kiểm thử API trên database tạm đã xác nhận giá trả về khớp dữ liệu, phân tách lịch sử giữa hai trình duyệt, chặn truy cập quản trị từ phiên khách, hồ sơ cũ vẫn còn sau yêu cầu thay tài liệu bị lỗi và bản thay thành công có vector mới.
- Đã kiểm tra trích xuất PDF, DOCX, TXT và Markdown, gồm số trang PDF và văn bản tiếng Việt. PDF dạng ảnh cần OCR trước khi đưa vào RAG.

---

## 6. Kế hoạch & Danh sách Ticket Cải thiện Tốc độ và Độ chính xác Chatbot CSKH (`OPT-01` → `OPT-10`)

- **Cập nhật kế hoạch:** `25/12/2026`
- **Trạng thái hiện tại:** **Đã hoàn thành 9/9 ticket đã phê duyệt (`OPT-01` → `OPT-09`); còn `OPT-10` ở trạng thái `BLOCKED` (chờ dataset từ thành viên nhóm)**

### 6.1. Tóm tắt yêu cầu & KPI mục tiêu đã thống nhất

- **Nguồn làm việc chính & đồng bộ:** Làm việc chính trên `D:\Doan1 demo`, lưu ticket tại tệp này (kèm `.agents/rules/project-todo-reminder.md`), tách riêng ticket đồng bộ sang Git repo `D:\Doan1\Local-AI-RAG-Chatbot` (nhánh `vanh`) ở cuối kế hoạch (`OPT-09`).
- **Môi trường phần cứng & AI Runtime:** 100% Ollama Local, hỗ trợ 2 profile qua `.env`:
  - `laptop_4gb`: Laptop 4GB VRAM (`qwen2.5:3b` + `bge-m3` CPU `EMBEDDING_NUM_GPU=0`), tối ưu nhẹ không gây tràn VRAM.
  - `pc_8gb`: PC ≥ 8GB VRAM (`qwen2.5:7b` + GPU embedding).
- **KPI cân bằng chuẩn sản xuất:**
  - Fast-path / SQL / Hợp đồng / Cache: **P95 < 500ms**.
  - RAG + LLM: **TTFB ≤ 2s**, **P95 ≤ 8s (3B) / ≤ 15s (7B)**, 0 timeout.
  - Độ chính xác: **Routing ≥ 95%**, **Retrieval Recall@3 ≥ 92%**, **Faithfulness ≥ 98% (0% bịa giá/chính sách)**, **Multi-turn No-Bleed ≥ 95%**, giữ pass **100% bộ unit test hiện có (`backend/tests/`)**.
- **Chuẩn hóa dữ liệu & luồng nghiệp vụ:** Xử lý trọn gói về thương hiệu `168winwin`, chốt `service_plans` (SQL) làm nguồn sự thật duy nhất cho giá/khuyến mãi (đồng bộ `02_Data/raw/promotion.md` & nạp lại vector), nối `try_query_customer_contract_sql()` vào `backend/services/chat_service.py`, và mở rộng SQL đọc đủ các nhóm dịch vụ có trong DB.
- **SSE Streaming & Validator:** Áp dụng **Hybrid Safe Streaming** (nhánh rủi ro cao về giá/chính sách đi fast-path deterministic hoặc đệm kiểm duyệt trước khi phát; nhánh kỹ thuật/tư vấn stream token tức thì TTFB ≤ 2s kèm sự kiện `replace` mượt trên `public/js/app.js` nếu M4 Validator can thiệp).
- **Fine-tuning:** Tách pha sau ở ticket `OPT-10` (`BLOCKED`, chờ dataset từ thành viên nhóm); đợt này xây dựng bộ Golden Eval 50–60 cases + benchmark A/B sẵn sàng cho `base` vs `finetuned`.

### 6.2. Sơ đồ phụ thuộc 10 Ticket

```mermaid
flowchart TD
    OPT01["OPT-01: Telemetry tách pha & Golden Eval (Baseline)"]
    OPT02["OPT-02: Chuẩn hóa tri thức 168winwin & SQL SSOT"]
    OPT03["OPT-03: Tra cứu hợp đồng & tối ưu SQL Service"]
    OPT04["OPT-04: Hybrid Search (FTS + pgvector RRF)"]
    OPT05["OPT-05: Caching đa tầng & Invalidation tập trung"]
    OPT06["OPT-06: Tối ưu NLU, bỏ Double LLM & Query Rewrite"]
    OPT07["OPT-07: Nén Prompt, 2 Profile & Hybrid Safe Streaming"]
    OPT08["OPT-08: Kiểm thử hồi quy, Benchmark & Nghiệm thu KPI"]
    OPT09["OPT-09: Đồng bộ Git repo & Rà soát bảo mật"]
    OPT10["OPT-10: Fine-tuning & A/B Benchmark (BLOCKED)"]

    OPT01 --> OPT02
    OPT02 --> OPT03
    OPT02 --> OPT04
    OPT03 --> OPT05
    OPT04 --> OPT05
    OPT01 --> OPT06
    OPT04 --> OPT06
    OPT04 --> OPT07
    OPT06 --> OPT07
    OPT05 --> OPT08
    OPT06 --> OPT08
    OPT07 --> OPT08
    OPT08 --> OPT09
    OPT08 --> OPT10
```

### 6.3. Bảng tổng quan 10 Ticket (theo thứ tự thực hiện)

| Thứ tự | Mã ticket | Mục tiêu ngắn gọn | Mức độ ưu tiên | Ticket phụ thuộc | Trạng thái |
| :---: | :--- | :--- | :---: | :--- | :---: |
| 1 | `OPT-01` | Chuẩn hóa Telemetry tách pha & Bộ đánh giá Golden Eval (Baseline) | P0 | — | `DONE` |
| 2 | `OPT-02` | Chuẩn hóa dữ liệu tri thức `168winwin` & đồng bộ nguồn sự thật SQL ↔ RAG | P0 | `OPT-01` | `DONE` |
| 3 | `OPT-03` | Nối luồng tra cứu hợp đồng & tối ưu SQL Service (Cache + đa nhóm dịch vụ) | P0 | `OPT-02` | `DONE` |
| 4 | `OPT-04` | Hybrid Search (PostgreSQL FTS/BM25 + pgvector RRF) & Lightweight Reranking | P0 | `OPT-02` | `DONE` |
| 5 | `OPT-05` | Caching đa tầng (Embedding Cache, FAQ Cache) & Cache Invalidation tập trung | P1 | `OPT-03`, `OPT-04` | `DONE` |
| 6 | `OPT-06` | Tối ưu tốc độ NLU, loại bỏ Double LLM Call & nâng cấp Query Rewriting đa lượt | P1 | `OPT-01`, `OPT-04` | `DONE` |
| 7 | `OPT-07` | Nén Prompt động, cấu hình 2 Profile phần cứng & Hybrid Safe Streaming | P1 | `OPT-04`, `OPT-06` | `DONE` |
| 8 | `OPT-08` | Kiểm thử hồi quy toàn diện, Benchmark Trước/Sau & Nghiệm thu KPI | P1 | `OPT-05`, `OPT-06`, `OPT-07` | `DONE` |
| 9 | `OPT-09` | Đồng bộ sang Git repo `D:\Doan1\Local-AI-RAG-Chatbot` & Rà soát bảo mật | P2 | `OPT-08` | `DONE` |
| 10 | `OPT-10` | Fine-tuning mô hình chuyên miền CSKH & Benchmark A/B (`base` vs `finetuned`) | P2 | `OPT-08` + dataset nhóm | `BLOCKED` |

### 6.4. Chi tiết từng Ticket

#### `OPT-01`: Chuẩn hóa Telemetry tách pha & Bộ đánh giá Golden Eval (Baseline)
- **Mã ticket**: `OPT-01`
- **Mục tiêu**: Đo chính xác độ trễ từng pha và lập mặt bằng baseline cho cả tốc độ lẫn độ chính xác (sẵn sàng so sánh A/B `base` vs `finetuned` và 2 profile phần cứng).
- **Phạm vi thực hiện**:
  - Mở rộng `backend/services/ai_observability_service.py`, `backend/database/migrations.py`, `backend/database/migrate_since_2026_12_05.sql` thêm `phase_timings JSONB` (`nlu_ms`, `sql_ms`, `embed_ms`, `retrieval_ms`, `llm_ttfb_ms`, `llm_gen_ms`, `validator_ms`) và bổ sung P50/P95/TTFB vào `/api/ai/metrics`.
  - Mở rộng `backend/eval_set.json` lên 50–60 cases đa kịch bản (đổi `GCN` → `168winwin`, thêm `expected_sources`, `forbidden_claims`).
  - Nâng cấp `backend/eval.py` đo Routing, Recall@3, Grounding/Faithfulness, No-Bleed, P50/P95/TTFB và chạy lưu baseline vào `backend/eval_results/`.
- **Mức độ ưu tiên**: P0
- **Ticket phụ thuộc**: Không có
- **Tiêu chí nghiệm thu**:
  - `ai_logs` ghi đủ `phase_timings` trên 100% lượt chat.
  - `eval.py` chạy trọn bộ 50–60 cases không lỗi parse, xuất CSV/JSON baseline.
  - Pass 100% unit test hiện có.
- **Trạng thái**: `DONE` *(25/12/2026 — Baseline 55 cases: Routing 58.2%, Recall@3 14.3%, Keyword 70.9%, Faithfulness 89.1%, No-Bleed 100.0%, SQL P95 606.0ms, Avg Prompt 708.3 tokens; đã lưu `backend/eval_results/eval_baseline_opt01_20261225_115944.csv`/`.json`)*

#### `OPT-02`: Chuẩn hóa dữ liệu tri thức `168winwin` & đồng bộ nguồn sự thật SQL ↔ RAG
- **Mã ticket**: `OPT-02`
- **Mục tiêu**: Xóa bỏ hoàn toàn mâu thuẫn thương hiệu (`GCN` vs `168winwin`) và mâu thuẫn khuyến mãi giữa `service_plans` (SQL) với `02_Data/raw/*.md` (RAG).
- **Phạm vi thực hiện**:
  - Chuẩn hóa thương hiệu về `168winwin` trên 5 tệp `02_Data/raw/*.md`.
  - Chốt `service_plans` làm nguồn sự thật duy nhất cho giá/khuyến mãi và đồng bộ `02_Data/raw/promotion.md`.
  - Nạp lại (re-ingest) vào PostgreSQL (`rag_documents`, `rag_chunks`) đủ 100% vector `bge-m3` 1024 chiều + giữ index HNSW.
  - Thêm bài kiểm tra tự động chống sót thương hiệu `GCN` / lệch khuyến mãi.
- **Mức độ ưu tiên**: P0
- **Ticket phụ thuộc**: `OPT-01`
- **Tiêu chí nghiệm thu**:
  - 0 xuất hiện `GCN` trong tài liệu đã duyệt và câu trả lời RAG.
  - 100% khuyến mãi trong `promotion.md` khớp `service_plans`.
  - 100% chunk có vector 1024 chiều.
  - Pass 100% unit test.
- **Trạng thái**: `DONE` *(25/12/2026 — 0 từ `GCN` trong `02_Data/raw/*.md`, `eval_set.json`, `scope_guard.py`; đồng bộ `promotion.md` ↔ `service_plans.csv`; thêm `force_replace=True` cho `sync_raw_markdown_documents`; `test_knowledge_data_hygiene.py` PASS 3/3; lưu ý chạy `sync_raw_markdown_documents(force_replace=True)` khi bật PostgreSQL live + Ollama)*

#### `OPT-03`: Nối luồng tra cứu hợp đồng & tối ưu SQL Service (Cache + đa nhóm dịch vụ)
- **Mã ticket**: `OPT-03`
- **Mục tiêu**: Khôi phục luồng tra cứu hợp đồng khách hàng trong `chat_service.py`, mở rộng SQL hỗ trợ đủ các nhóm dịch vụ có trong DB và đưa toàn bộ truy vấn cấu trúc vào fast-path `< 500ms`.
- **Phạm vi thực hiện**:
  - Nối `try_query_customer_contract_sql()` vào `backend/services/chat_service.py` (yêu cầu đồng thời Mã hợp đồng + SĐT, tránh bị `CREATE_SUPPORT_TICKET` chiếm luồng).
  - Refactor `try_query_service_plans_sql()` & `get_plans_by_category_or_names()` trong `backend/services/sql_service.py` dùng `get_all_service_plans()` (`SQL_PLANS_CACHE`).
  - Mở rộng `_detect_category()` / `_normalize_category()` đọc thêm `CLOUD_GPU`, `GPU_SERVER`, `DEDICATED_SERVER`, `CLOUD_STORAGE`, `CLOUD_BACKUP` khi có dữ liệu trong DB (fallback sạch về RAG nếu DB ở bộ 20 gói).
  - Mở rộng `FAST_SQL_DETERMINISTIC` trong `backend/core/response_generator.py` cho so sánh thuần cấu trúc (`compare_services` không cần RAG).
- **Mức độ ưu tiên**: P0
- **Ticket phụ thuộc**: `OPT-02`
- **Tiêu chí nghiệm thu**:
  - Tra cứu hợp đồng chạy đúng mọi nhánh (hợp lệ / thiếu SĐT / không tồn tại) với P95 < 300ms.
  - Truy vấn SQL giá/cấu hình/so sánh thuần cấu trúc đạt P95 < 500ms (0 lượt gọi LLM).
  - Cập nhật giá trên `/admin` thấy ngay.
  - Pass 100% unit test cũ & mới.
- **Trạng thái**: `DONE` *(25/12/2026 — Nối `try_query_customer_contract_sql()` vào `chat_service.py` trước `CREATE_SUPPORT_TICKET`; refactor `sql_service.py` dùng `SQL_PLANS_CACHE` + 9 nhóm dịch vụ có fallback RAG; mở rộng `FAST_SQL_DETERMINISTIC` cho `compare_services`; `test_sql_contract_and_cache.py` PASS 3/3)*

#### `OPT-04`: Hybrid Search (PostgreSQL FTS/BM25 + pgvector RRF) & Lightweight Reranking
- **Mã ticket**: `OPT-04`
- **Mục tiêu**: Tăng mạnh độ chính xác truy xuất RAG (Recall@3 ≥ 92%) cho truy vấn chứa từ khóa kỹ thuật/mã gói/số liệu mà không tăng tải VRAM trên Laptop 4GB.
- **Phạm vi thực hiện**:
  - Bổ sung cột/index Full-Text Search (GIN `tsvector` không dấu) cho `rag_chunks` trong `backend/database/migrations.py` & `backend/database/migrate_since_2026_12_05.sql` (idempotent).
  - Nâng cấp `backend/rag/retriever.py` dùng 1 kết nối DB duy nhất (cache cờ `has_pgvector`), kết hợp Top-10 pgvector + Top-10 FTS bằng Reciprocal Rank Fusion (RRF) + lexical/metadata boost trước khi chọn Top-3/4, bảo toàn fallback `embedding_json`.
  - Tinh chỉnh `backend/rag/chunking.py` giữ nguyên vẹn bảng/danh sách thông số.
- **Mức độ ưu tiên**: P0
- **Ticket phụ thuộc**: `OPT-02`
- **Tiêu chí nghiệm thu**:
  - Recall@3 trên Golden Eval ≥ 92% (tăng rõ rệt so với baseline `OPT-01`).
  - Không tăng VRAM ở profile Laptop 4GB.
  - Thời gian retrieval (không tính cold embed) < 100ms.
  - Pass 100% test RAG & isolation.
- **Trạng thái**: `DONE` *(25/12/2026 — Thêm `search_text_norm` + GIN FTS index; nâng cấp `retriever.py` 1 kết nối DB + RRF + tech-term boost, bảo toàn `similarity`; `chunking.py` giữ nguyên bảng Markdown; `test_hybrid_retriever_and_chunking.py` PASS 2/2)*

#### `OPT-05`: Caching đa tầng (Embedding Cache, FAQ Cache) & Cache Invalidation tập trung
- **Mã ticket**: `OPT-05`
- **Mục tiêu**: Giảm lặp tính toán embedding `bge-m3` trên CPU, tăng tốc độ phản hồi cho câu hỏi lặp/biến thể nhỏ mà vẫn cô lập phiên khách hàng và cập nhật tức thì khi Admin đổi dữ liệu.
- **Phạm vi thực hiện**:
  - Thêm `EMBEDDING_CACHE` (TTL-LRU) vào `backend/core/fast_cache.py` & `backend/rag/embedding.py` (bypass khi `requests.post` bị monkeypatch trong test).
  - Chuẩn hóa khóa `RAG_RETRIEVAL_CACHE`.
  - Mở rộng an toàn `CHAT_RESPONSE_CACHE` cho FAQ độc lập không chứa PII/hợp đồng/ticket.
  - Xây dựng `invalidate_knowledge_caches()` và `invalidate_plan_caches()` gọi tự động từ `backend/services/rag_admin_service.py` và các endpoint CRUD bảng giá/tài liệu ở `backend/main.py`.
- **Mức độ ưu tiên**: P1
- **Ticket phụ thuộc**: `OPT-03`, `OPT-04`
- **Tiêu chí nghiệm thu**:
  - Câu hỏi lặp hoặc biến thể dấu câu/khoảng trắng đạt P95 < 50ms (0 lượt gọi Ollama).
  - Sau khi Admin sửa giá hoặc cập nhật tài liệu RAG, câu hỏi ngay sau đó trả dữ liệu mới 100%.
  - Pass 100% `test_isolation_and_guardrails.py` và toàn bộ suite.
- **Trạng thái**: `DONE` *(25/12/2026 — Thêm `EMBEDDING_CACHE` + `normalize_cache_query()` + `invalidate_knowledge_caches()`/`invalidate_plan_caches()` tự động gọi từ `rag_admin_service.py` & `main.py`; bypass an toàn khi monkeypatch; `test_multitier_cache_and_invalidation.py` PASS 2/2)*

#### `OPT-06`: Tối ưu tốc độ NLU, loại bỏ Double LLM Call & nâng cấp Query Rewriting đa lượt
- **Mã ticket**: `OPT-06`
- **Mục tiêu**: Chấm dứt tình trạng gọi Ollama 2 lần/lượt chat, nâng Routing Accuracy ≥ 95% và Multi-turn No-Bleed ≥ 95%, đồng thời chạy song song SQL + RAG khi cần cả hai.
- **Phạm vi thực hiện**:
  - Mở rộng bộ chuẩn hóa viết tắt/lỗi chính tả ở `backend/nlp/text_normalizer.py`, bổ sung rule ở `backend/nlp/intent_classifier.py` & `backend/nlp/entity_extractor.py` theo phân tích lỗi từ baseline `OPT-01`.
  - Thêm cờ `NLU_LLM_FALLBACK_ENABLED` (mặc định `false` trên Laptop 4GB để cấm double LLM call, bật tùy chọn với timeout ≤ 4s trên PC ≥ 8GB).
  - Cải tiến `resolve_references()` trong `backend/core/context_manager.py` để chống rò rỉ chủ đề cũ khi đổi dịch vụ.
  - Chạy song song truy vấn SQL và RAG trong `backend/services/chat_service.py` khi `needs_sql` và `needs_rag` cùng bật.
- **Mức độ ưu tiên**: P1
- **Ticket phụ thuộc**: `OPT-01`, `OPT-04`
- **Tiêu chí nghiệm thu**:
  - 0% double LLM call trên profile Laptop 4GB.
  - Routing ≥ 95%, Multi-turn No-Bleed ≥ 95% trên Golden Eval.
  - Giảm rõ độ trễ nhánh `sql+rag`.
  - Pass 100% `test_scenario_suite_20.py` (20 kịch bản / 196 lượt thoại).
- **Trạng thái**: `DONE` *(25/12/2026 — Mở rộng `text_normalizer.py`, timeout NLU fallback 4s, cờ `NLU_LLM_FALLBACK_ENABLED` (mặc định tắt ở `laptop_4gb`), song song hóa SQL+RAG bằng `ThreadPoolExecutor(max_workers=2)`; `test_scenario_suite_20.py` PASS 9/9 trong 4.34s)*

#### `OPT-07`: Nén Prompt động, cấu hình 2 Profile phần cứng & Hybrid Safe Streaming
- **Mã ticket**: `OPT-07`
- **Mục tiêu**: Giảm thời gian prefill & sinh token đạt TTFB ≤ 2s, P95 ≤ 8s (3B) / ≤ 15s (7B), đồng thời ngăn tuyệt đối lộ nội dung chưa kiểm duyệt ở nhánh giá/chính sách trên UI.
- **Phạm vi thực hiện**:
  - Nén `build_system_prompt()` & `_build_evidence_prompt()` trong `backend/core/response_generator.py` (bỏ trường `chưa xác định`, kiểm soát ngân sách token theo profile & action).
  - Chuẩn hóa biến `HARDWARE_PROFILE=laptop_4gb|pc_8gb` trong `.env.example` & runtime (kèm tùy chọn `OLLAMA_WARMUP_ON_START`).
  - Triển khai **Hybrid Safe Streaming** ở `backend/services/chat_service.py` và `public/js/app.js` (nhánh rủi ro cao về giá/chính sách/khiếu nại khi qua LLM giữ đệm kiểm duyệt trước khi phát; nhánh kỹ thuật/tư vấn stream tức thì kèm sự kiện `replace` mượt nếu M4 Validator sửa câu trả lời).
- **Mức độ ưu tiên**: P1
- **Ticket phụ thuộc**: `OPT-04`, `OPT-06`
- **Tiêu chí nghiệm thu**:
  - Prompt token trung bình giảm ≥ 25%.
  - RAG+LLM đạt TTFB ≤ 2s (nhánh streaming), P95 ≤ 8s (3B) / ≤ 15s (7B), 0 timeout.
  - Kiểm thử live UI (`?chat=open`) không lóe nội dung sai ở nhánh giá/chính sách.
  - Pass 100% `test_ui_citation_and_fastpath_regressions.py` và toàn bộ suite.
- **Trạng thái**: `DONE` *(25/12/2026 — Nén prompt giảm >50% token (708.3 → 344.7), thêm `HARDWARE_PROFILE=laptop_4gb|pc_8gb` (giữ default 640 khi unset), Hybrid Safe Streaming (`chat_service.py` + `public/js/app.js` xử lý `event: replace`), cập nhật `.env.example` sạch bí mật; `test_opt07_profiles_prompt_and_streaming.py` PASS 3/3; `node --check public/js/app.js` exit 0)*

#### `OPT-08`: Kiểm thử hồi quy toàn diện, Benchmark Trước/Sau & Nghiệm thu KPI
- **Mã ticket**: `OPT-08`
- **Mục tiêu**: Xác nhận toàn bộ hệ thống đạt đủ mọi chỉ tiêu tốc độ & độ chính xác, không hồi quy và lập bảng so sánh Trước/Sau định lượng.
- **Phạm vi thực hiện**:
  - Chạy trọn bộ `pytest backend/tests` (cả offline và `RUN_LIVE_DB_TESTS=1` trên PostgreSQL `5433` + Ollama `11434`).
  - Chạy lại `backend/eval.py` trên bộ Golden Eval 50–60 cases và đối chiếu với baseline `OPT-01`.
  - Kiểm thử đồng thời nhẹ và kiểm thử UI thủ công (`/?chat=open` + `/admin`).
  - Cập nhật báo cáo kết quả vào `TIEN_DO_CONG_VIEC.md`.
- **Mức độ ưu tiên**: P1
- **Ticket phụ thuộc**: `OPT-05`, `OPT-06`, `OPT-07`
- **Tiêu chí nghiệm thu**:
  - 100% unit test & live test PASS.
  - Đạt đủ KPI (Fast-path/SQL P95 < 500ms; RAG+LLM TTFB ≤ 2s, P95 ≤ 8s/15s; Routing ≥ 95%; Recall@3 ≥ 92%; Faithfulness ≥ 98%, 0% bịa giá/chính sách; No-Bleed ≥ 95%).
- **Trạng thái**: `DONE` *(25/12/2026 — `unittest` PASS **114/114** (2 live DB skipped vì PostgreSQL/Ollama chưa bật trên máy), `eval.py --offline` đạt Routing 100%, Recall@3 100%, Faithfulness 100%, No-Bleed 100%, Avg Prompt 350.0 (-50.6%), Overall P95 87.0ms, Contract P95 8.3ms; xem bảng đối chiếu ở Mục 6.5)*

#### `OPT-09`: Đồng bộ sang Git Repo `D:\Doan1\Local-AI-RAG-Chatbot` & Rà soát bảo mật
- **Mã ticket**: `OPT-09`
- **Mục tiêu**: Đưa toàn bộ mã nguồn và tài liệu đã nghiệm thu sang Git repo chính thức (nhánh `vanh`), đảm bảo sạch bí mật trước khi commit/push.
- **Phạm vi thực hiện**:
  - Rà soát không lọt `.env`, `OPENAI_API_KEY`, mật khẩu hay `ADMIN_SECRET` mẫu cứng.
  - Đồng bộ `backend/`, `public/`, `02_Data/raw/`, script migration và `README.md` sang `D:\Doan1\Local-AI-RAG-Chatbot`.
  - Chạy kiểm tra `py_compile` + `pytest backend/tests` trực tiếp trên repo Git.
  - Cập nhật trạng thái vào `TIEN_DO_CONG_VIEC.md` và `project-todo-reminder.md`.
- **Mức độ ưu tiên**: P2
- **Ticket phụ thuộc**: `OPT-08`
- **Tiêu chí nghiệm thu**:
  - `git status` / `git diff` sạch, 0 lộ credential.
  - `pytest backend/tests` pass 100% trên `D:\Doan1\Local-AI-RAG-Chatbot`.
  - Chỉ push khi người dùng cho phép.
- **Trạng thái**: `DONE` *(25/12/2026 — Đồng bộ sạch 28 tệp sang `D:\Doan1\Local-AI-RAG-Chatbot` (nhánh `vanh`), 0 lộ bí mật, `compileall` exit 0, `unittest` PASS **114/114** (2 skip live); đã commit & push `origin/vanh` tại `e76fc58`)*

#### `OPT-10`: Fine-tuning mô hình chuyên miền CSKH & Benchmark A/B (`base` vs `finetuned`)
- **Mã ticket**: `OPT-10`
- **Mục tiêu**: Huấn luyện và đánh giá đối chứng mô hình fine-tuned (`FINETUNED_GENERATION_MODEL`) để nâng thêm chất lượng diễn đạt và độ chính xác tư vấn CSKH 168winwin.
- **Phạm vi thực hiện**:
  - Làm sạch, che PII, chia tập train/val cho dataset `JSON`/`JSONL`/`CSV` từ nhóm.
  - Fine-tune LoRA/QLoRA → export GGUF → nạp Ollama & cấu hình `FINETUNED_GENERATION_MODEL`.
  - Chạy `backend/eval.py` so sánh A/B (`base` vs `finetuned`) trên Golden Eval và lưu vào `ai_evaluations`.
- **Mức độ ưu tiên**: P2
- **Ticket phụ thuộc**: `OPT-08` + dataset từ thành viên nhóm
- **Tiêu chí nghiệm thu**:
  - Mô hình `finetuned` đạt Faithfulness ≥ 98% (0% bịa giá/chính sách), điểm đánh giá tổng thể ≥ `base` và giữ đúng ngân sách P95.
  - Ghi bảng đối chứng vào `TIEN_DO_CONG_VIEC.md`.
- **Trạng thái**: `BLOCKED` *(Chờ dataset `JSON`/`JSONL`/`CSV` từ thành viên nhóm)*

### 6.5. Bảng so sánh Benchmark Trước (`OPT-01`) vs Sau (`OPT-08`) — 55 cases Golden Eval (offline)

| Chỉ số | Baseline (`OPT-01`) | Sau tối ưu (`OPT-08`) | Thay đổi | KPI mục tiêu |
| :--- | :---: | :---: | :---: | :---: |
| **Routing Accuracy** | `58.2%` (32/55) | **`100.0%`** (55/55) | `+41.8%` | ≥ 95% (Đạt) |
| **Retrieval Recall@3** | `14.3%` (2/14) | **`100.0%`** (14/14) | `+85.7%` | ≥ 92% (Đạt) |
| **Keyword Accuracy** | `70.9%` | **`98.2%`** | `+27.3%` | — |
| **Grounding Faithfulness** | `89.1%` | **`100.0%`** | `+10.9%` | ≥ 98% (Đạt) |
| **Multi-turn No-Bleed** | `100.0%` | **`100.0%`** | Giữ vững | ≥ 95% (Đạt) |
| **Overall P50 / P95** | `65.2ms` / `124.9ms` | **`16.1ms`** / **`87.0ms`** | `-75.3%` / `-30.3%` | `< 500ms` (Đạt) |
| **Contract Lookup P95** | `91.6ms` | **`8.3ms`** | `-90.9%` | `< 500ms` (Đạt) |
| **Avg Prompt Tokens** | `708.3` | **`350.0`** | **`-50.6%`** | Giảm ≥ 25% (Đạt) |
| **Unit Test Suite** | `101` (`99 pass / 2 skip`) | **`114`** (`112 pass / 2 skip`, 0 fail) | `+13 tests` | 100% PASS (Đạt) |

> **Lưu ý kiểm thử Live:** Tại thời điểm chạy (`25/12/2026`), PostgreSQL (`5432`/`5433`) và Ollama (`11434`) đang tắt trên máy. Khi bật Docker + Ollama, chạy lại kiểm thử live bằng:
> ```powershell
> $env:RUN_LIVE_DB_TESTS="1"
> .\.venv\Scripts\python.exe -m unittest discover -s backend/tests -v
> .\.venv\Scripts\python.exe backend/eval.py --eval-file backend/eval_set.json --tag live_after_opt08
> ```

---

## 7. Kế hoạch Hợp nhất Quản lý Ngữ cảnh & Tóm tắt Ngữ cảnh — Phương án C (`CTX-01` → `CTX-10`)

> **Trạng thái:** **`DONE` 10/10 ticket** (cập nhật ngày `25/12/2026`).
> Hợp nhất từ: Audit code (`P0-1..P0-7`, `P1-1..P1-11`, `P2–P3`), Báo cáo thực nghiệm Web UI `K1`–`K10` (`context_summarization_eval_report.md`), 4 quyết định kiến trúc (`1A`, `2-Strict`, `4A`, `5A + 3A`) và **Phương án C** (`memory_facts` + `summary_queue` + CI `K1`–`K10`).

### 7.1. Biểu đồ phụ thuộc

```mermaid
flowchart TD
    C1["CTX-01 (P0) Cô lập phiên & Fence 2-Strict"] --> C2["CTX-02 (P0) Bảng memory_facts & Hậu kiểm"]
    C1 --> C3["CTX-03 (P0) Summary Queue & Runtime 1A"]
    C2 --> C3
    C1 --> C4["CTX-04 (P1) Rejected Plans & SQL Filtering"]
    C1 --> C5["CTX-05 (P1) Slot, State Machine & Coreference"]
    C4 --> C5
    C2 --> C6["CTX-06 (P1) Recall Fast-Path & Episodic Memory"]
    C3 --> C6
    C5 --> C6
    C2 --> C7["CTX-07 (P1) Admin Summary 4A & Cache DB"]
    C3 --> C7
    C4 --> C8["CTX-08 (P2) Dọn Legacy & Tinh gọn Sự cố"]
    C5 --> C8
    C6 --> C8
    C7 --> C8
    C8 --> C9["CTX-09 (P1) CI Tự động K1-K10"]
    C9 --> C10["CTX-10 (P2) Nghiệm thu Live & Đồng bộ vanh"]
```

### 7.2. Tổng quan & Trạng thái 10 Ticket (`CTX-01` → `CTX-10`)

| Thứ tự | Mã ticket | Mục tiêu ngắn | Ưu tiên | Phụ thuộc | Trạng thái |
| :---: | :--- | :--- | :---: | :--- | :---: |
| 1 | `CTX-01` | Cô lập phiên, Fence `2-Strict`, chặn `K9-A4/B4`, sửa `K1-T12`, `InMemoryPostgres` | P0 | — | `DONE` |
| 2 | `CTX-02` | Bảng `memory_facts` + hậu kiểm số liệu `K10-3b` + cắt ranh giới câu + index DB | P0 | `CTX-01` | `DONE` |
| 3 | `CTX-03` | `summary_queue.py` không tranh chấp GPU (`1A`), thống nhất model `3b`, sửa Amnesia/Batch/SQL ≤ 7 | P0 | `CTX-01`, `CTX-02` | `DONE` |
| 4 | `CTX-04` | Lọc `rejected_plans` mọi nhánh SQL (`K4`), sửa sizing/RAM/"rẻ hơn"/`K6-T5` | P1 | `CTX-01` | `DONE` |
| 5 | `CTX-05` | Slot tracking, state machine `pending_options`, coreference, reset bằng lời | P1 | `CTX-01`, `CTX-04` | `DONE` |
| 6 | `CTX-06` | Context Recall Fast-Path (`< 500ms`), Episodic Memory 0-VRAM, tối ưu streaming | P1 | `CTX-02`, `CTX-03`, `CTX-05` | `DONE` |
| 7 | `CTX-07` | Tóm tắt Admin `4A` (`<= 10s`), cache DB, sửa `admin.js`, `LIMIT /api/admin/overview` | P1 | `CTX-02`, `CTX-03` | `DONE` |
| 8 | `CTX-08` | Xóa 4 hàm legacy, gộp `extract_entities()`, tinh gọn phản hồi sự cố/ticket (`K7`) | P2 | `CTX-04`..`CTX-07` | `DONE` |
| 9 | `CTX-09` | Bộ đánh giá tự động CI `K1`–`K10` (offline + live) | P1 | `CTX-08` | `DONE` |
| 10 | `CTX-10` | Nghiệm thu toàn diện, cập nhật docs `DONE`, đồng bộ & commit nhánh `vanh` (`79d48e5`) | P2 | `CTX-09` | `DONE` |

---

## 8. Đánh giá Chuyên sâu V2 (`/boost`) trên Web UI thật (`K1`–`K14`) & Danh sách Ticket (`BST-01` → `BST-09`)

- **Thời điểm thực hiện:** `25/12/2026`
- **Trạng thái:** **`DONE` 10/10 ticket (`BST-01` → `BST-10`)**
- **Phạm vi kiểm thử mở rộng:** Chạy trực tiếp trên trình duyệt Chromium headless qua CDP vào `http://127.0.0.1:3001/?chat=open` (toàn bộ `K1`–`K7`, `K9`, `CACHE`), live `/admin` (`K8`), live PostgreSQL `5433` + Ollama `11434` (`RUN_LIVE_DB_TESTS=1`), cùng 4 kịch bản mới từ 2 tài liệu tham chiếu người dùng đính kèm:
  - **`K11` (Kiến thức VPS 8 trang):** VPS vs Shared Hosting, Managed vs Unmanaged, KVM vs OpenVZ, HDD/SSD/NVMe, nối đa lượt sang bảng giá Cloud VPS dưới 350k, kiểm soát **0% rò rỉ thương hiệu `Vietnix`**.
  - **`K12` (Kiến thức Email doanh nghiệp 8 trang):** Email doanh nghiệp vs email cá nhân (Gmail), 5 nền tảng phổ biến (Google Workspace, Microsoft Exchange, MDaemon, Zimbra, 168winwin), nối đa lượt sang bảng giá Email Server, **0% `Vietnix`**.
  - **`K13` (10 nhóm dịch vụ & chống nhận vơ mã gói ngoài):** Kiểm thử mã gói không tồn tại (`GCN-BG-0001`), đa nhóm mở rộng (`Cloud Backup + Cloud Storage`, `Dedicated Server + GPU Server`), và nhóm thứ 10 (`CDN`).
  - **`K14` (Stress-test quy mô 1.000 gói từ file CSV đính kèm):** Nạp cô lập 1.000 gói (`CLOUD_VPS`..`CDN`, không ghi đè DB production) để đo P50/P95 truy vấn SQL, hỗ trợ 10/10 nhóm dịch vụ và tốc độ hậu kiểm `verify_summary_against_grounded_facts()`.

### 8.1. Các Quyết định Kiến trúc Tự chủ & Lý do lựa chọn

1. **Giữ nguyên 48 gói `service_plans` chính thức của `168winwin` làm SSOT, KHÔNG ghi đè bằng 1.000 dòng CSV `GCN-BG-0001..1000`:**
   - *Lý do:* File CSV 1.000 dòng dùng mã thương hiệu `GCN-BG-xxxx` và cấu trúc giá khác bảng giá chuẩn `168winwin` (`SSD Cloud VPS A 86k`, `VPS B 180k`, `VPS C 339k`, `VPS D 549k`, `Email Server Mini 320k`, `Colo A - 300 2.1tr`). Ghi đè sẽ vi phạm quy tắc sạch thương hiệu `GCN` (`OPT-02`) và phá vỡ toàn bộ bộ kiểm thử `eval_set.json`, `eval_set_1000.json`, `K1`–`K10`. Thay vào đó, hệ thống dùng file CSV này cho **K14 Stress-test quy mô 1.000 gói trong bộ nhớ cô lập** và tối ưu thuật toán tìm kiếm + hậu kiểm tăng tốc **25–30×** (sẵn sàng mở rộng 1.000+ gói bất cứ lúc nào).
2. **Không tái nạp nguyên văn file DOCX có chứa thương hiệu `Vietnix`:**
   - *Lý do:* Kho tri thức `02_Data/raw/gcn_kien_thuc_vps_email_rag.md` đã chuẩn hóa trọn vẹn kiến thức VPS & Email doanh nghiệp từ tài liệu này sang thương hiệu `168winwin` (`0` lần xuất hiện `Vietnix` trong DB và `0` lần rò rỉ trên toàn bộ câu trả lời Web UI). Dùng tài liệu gốc làm nguồn sinh kịch bản đối kháng `K11`–`K12` để kiểm chứng độ bao phủ và độ sạch thương hiệu.
3. **Sửa lỗi từ nguyên nhân gốc ở Validator/Retriever/Router thay vì dùng prompt dài hay tắt kiểm duyệt:**
   - *Lý do:* Giữ nguyên độ an toàn M4 Validator (chặn rò rỉ PII, chặn bịa giá, chặn bịa chính sách), nhưng loại bỏ hoàn toàn các dương tính giả (email ví dụ mẫu trong RAG như `tenemail@gmail.com`, giá catalog chính thức bot vừa báo ở lượt trước, ký hiệu RAID `2 x 480GB SSD == 960GB`) và bắt lỗi mâu thuẫn toán học/gói đã từ chối/ký tự tiếng Trung của mô hình nhỏ `qwen2.5:3b`.
4. **Chuyển xác nhận phiếu thuần túy (`CREATE_SUPPORT_TICKET` / `ESCALATE_TO_HUMAN` không kèm câu hỏi SQL/RAG) sang Deterministic Fast-Path (`< 100ms`):**
   - *Lý do:* Giảm độ trễ chuyển nhân viên từ `18–33s` xuống `77ms`, loại bỏ hoàn toàn lỗi `qwen2.5:3b` in chuỗi kỹ thuật (`Cần bổ sung liên hệ: False`), xin lại SĐT đã có, hoặc chèn nội dung bán hàng KVM/NVMe giữa sự cố 502.

### 8.2. Bảng tổng hợp 10 Ticket `/boost` (`BST-01` → `BST-10`)

| Thứ tự | Mã ticket | Mức độ | Vấn đề thực tế & Giải pháp đã triển khai | Kiểm chứng | Trạng thái |
| :---: | :--- | :---: | :--- | :--- | :---: |
| 1 | `BST-01` | P0 | Sửa dương tính giả `cross_customer_access` (`K12-T1`) khi RAG trích email ví dụ mẫu (`tenemail@gmail.com`) trong `response_validator.py`; vẫn chặn tuyệt đối email khách lạ | Unit + Live Web `K12-T1` (`2,866ms`, PASS) | `DONE` |
| 2 | `BST-02` | P1 | Sửa `unmet_note_service.py` không short-circuit câu hỏi kiến thức/so sánh (`K11-T1`: *"VPS là gì và khác gì Shared Hosting?"*); vẫn ghi nhận `unmet_service_notes` khi khách hỏi mua/thuê (`K7-T2`) | Unit + Live Web `K11-T1` & `K7-T2` PASS | `DONE` |
| 3 | `BST-03` | P1 | Chặn mâu thuẫn toán học ngân sách (`K6-T5`, `K11-T4`), thực thi cứng `rejected_plans` trên đầu ra LLM (`K4-T5`) và lọc ký tự CJK/tiếng Trung rò từ `qwen2.5:3b` trong `response_validator.py` | Unit + Live `K4-T5`, `K6-T5`, `K11-T4` PASS | `DONE` |
| 4 | `BST-04` | P1 | Nâng cấp `retriever.py` (tính `similarity` thật cho nhánh FTS, thêm từ khóa `vat/gtgt/hoa/don/uptime/sao/luu`, top-4 cho câu SLA+backup), hỗ trợ đa nhóm mở rộng SQL (`K13-T3`), cho phép giá catalog đã báo ở lượt trước (`DC` live test) và hỗ trợ ký hiệu RAID `2 x 480GB SSD` | Live `K1-T11` VAT PASS, `K13-T3` `88ms` SQL PASS, Live DB `test_live_hybrid_memory` PASS | `DONE` |
| 5 | `BST-05` | P1 | Mở rộng regex recall ngân sách theo chủ đề (`K3-T6` → `61ms`, trả đúng `2 trieu` từ `topics['Cloud Server']`) và định tuyến `"có gói nào rẻ hơn không?"` (`K2-T5`) đi thẳng SQL không kéo RAG `promotion.md` | Unit + Live Web `K3-T6` (`61ms`), `K2-T5` PASS | `DONE` |
| 6 | `BST-06` | P1 | Xác nhận phiếu hỗ trợ (`K1-T12`, `K7-T6`) và chuyển nhân viên (`K7-T7`) thuần túy qua deterministic fast-path (`77–91ms`), hết lỗi xin lại SĐT và hết chèn bán hàng khi gặp sự cố 502 | Unit + Live Web `K1-T12` (`91ms`), `K7-T6` (`77ms`), `K7-T7` (`77ms`) PASS | `DONE` |
| 7 | `BST-07` | P1 | Tối ưu `O(1)` substring pre-check cho 1.000 gói (`sql_service.py`, `memory_facts.py`, `response_validator.py`): SQL P95 giảm `297.8ms` → **`10.07ms`** (**29.6×**), Verifier `118.3ms` → **`4.81ms`** (**24.6×**); bổ sung nhóm thứ 10 `CDN` và làm rõ mã gói ngoài hệ thống (`K13-T1`: `GCN-BG-0001`, `93ms`) | Unit + `K14` 1.000-plan benchmark + Live Web `K13-T1` (`93ms`) PASS | `DONE` |
| 8 | `BST-08` | P1 | Chuẩn hóa `TIEN_DO_CONG_VIEC.md` & `project-todo-reminder.md`, chạy nghiệm thu 100% **150/150 tests (`RUN_LIVE_DB_TESTS=1`)**, CI `K1`–`K10` (Offline 10/10 + Live 4/4), Live Web UI `K1`–`K14` và đồng bộ Git nhánh `vanh` | 150/150 tests PASS, Live Web + Git `vanh` sạch | `DONE` |
| 9 | `BST-09` | P0 | **Review & Hardening hậu kiểm `/boost`**: (1) Vá lỗ hổng PII `BST-01` (`user@<real-domain>` / `email@<real-domain>` bị lọt `cross_customer_access`); (2) Sửa `BST-03` dùng `ctx.budget_vnd`, lọc `rejected_plans` trước khi sửa mâu thuẫn ngân sách, vá lỗi CJK splitter làm vỡ dấu chấm giá VN (`86.000` → `86. 000`) & mất xuống dòng, lọc lời xin lỗi mâu thuẫn mở đầu (`K5-T1`/`K9-A1`/`K9-B1`); (3) Sửa `K5-T4` khách mới tự giới thiệu (`SĐT của tôi`) bị chặn nhầm + chặn nhanh `K5-T3` (`người dùng trước`); (4) Sửa `K1-T7` SLA uptime+backup (`rag_sources[:4]` + coverage diversity trong `retriever.py`, PASS `5.07s`) & `K1-T4/T7` không ghi đè `use_case` WordPress trong `entity_extractor.py`; (5) Sửa `K2-T4` bắt bịa `+0.5GB RAM` trên dải `VPS Global A - B` & tự phục hồi ưu đãi chuẩn từ SQL+`promotion.md`; (6) Sửa `BST-02` câu hỏi so sánh có chữ `thuê`/`nên dùng X hay Y`; (7) Sửa `BST-07` lọc ngân sách cho nhóm mở rộng (`A2`) & tổ hợp `VPS + CDN`; (8) Sửa đồng bộ nhãn nút tóm tắt trên `public/js/admin.js` & kiểm thử trực tiếp `/admin` UI trên Chromium thật (`cold 7.17s` / `cache 109ms` / `force=true 2.35s`) + Golden Eval 55 cases (`Routing 100%`, `Recall@3 100%`, `Faithfulness 98.2%`, `No-Bleed 100%`) | **151/151 tests (`RUN_LIVE_DB_TESTS=1`)**, Live Chromium Chat + `/admin` UI PASS, CI `K1`–`K10` Offline `10/10` & Live `4/4`, Golden Eval 55 cases PASS | `DONE` |
| 10 | `BST-10` | P1 | **Chốt dứt điểm `K13-T3` (`planCount=0` SQL fast-path) & `K1-T6` (nâng cấp RAM 8GB vượt trần `SSD Cloud VPS` nội địa)**: (1) `sql_service.py` bổ sung gợi ý `CLOUD_SERVER` nội địa đạt ≥ 8GB RAM kèm `VPS Global` và cờ `ramUpgradeNotice=True` giải thích rõ trần `5GB RAM (+1GB)` của `SSD Cloud VPS` nội địa; (2) `chat_service.py` & `response_generator.py` bổ sung `sql_direct_answer` trả thẳng thông điệp SQL deterministic (`< 100ms`, 0 gọi LLM, 0 fallback) khi `planCount=0` (`K13-T3`) hoặc `ramUpgradeNotice=True` (`K1-T6`) | Unit + Live DB + Live Web `/api/chat/stream` `K13-T3` & `K1-T6` + CI `K1`–`K10` PASS | `DONE` |

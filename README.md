# Cài đặt và chạy chatbot 168winwin trên Windows

Hướng dẫn dành cho thành viên nhóm sau khi lấy mã nguồn từ GitHub. Dự án chạy FastAPI trên Windows, PostgreSQL 17 và pgvector trong Docker, còn Ollama chạy Qwen và BGE-M3 trên máy.

## 1. Cài công cụ

- Cài Git và **Python 3.13**. [Git cho Windows](https://git-scm.com/install/windows) · [Python cho Windows](https://www.python.org/downloads/windows/)
- Cài **Docker Desktop** với backend WSL 2. Mở Docker Desktop và chờ Engine chạy. Nếu Windows chưa có WSL 2, mở PowerShell bằng quyền quản trị, chạy `wsl --install --no-distribution`, rồi khởi động lại theo thông báo của Windows. [Docker Desktop cho Windows](https://docs.docker.com/desktop/setup/install/windows-install/) · [Lệnh WSL của Microsoft](https://learn.microsoft.com/en-us/windows/wsl/basic-commands)
- Cài và mở **Ollama**. DBeaver là công cụ tùy chọn để xem các bảng và chạy SQL. [Ollama cho Windows](https://docs.ollama.com/windows) · [DBeaver](https://dbeaver.io/download/)

Mở PowerShell mới và kiểm tra lệnh sau.

```powershell
git --version
py -3.13 --version
docker compose version
docker info --format '{{.OSType}}'
ollama --version
```

Docker phải trả về `linux` ở lệnh `docker info`.

## 2. Lấy mã nguồn

Lần đầu, lấy URL HTTPS trong nút **Code** của repository demo trên GitHub. Nếu repository riêng tư, đăng nhập bằng tài khoản đã được nhóm cấp quyền.

```powershell
$repoUrl = Read-Host 'Dan URL clone cua repo GitHub'
git clone $repoUrl rag-chatbot
Set-Location rag-chatbot
```

Nếu đã clone, mở terminal ở thư mục dự án và cập nhật nhánh đang làm việc.

```powershell
git status --short
git pull --ff-only
```

Nếu có thay đổi cục bộ chưa lưu, cất hoặc commit phần đang làm trước khi pull. Nếu Git báo hai nhánh đã phân kỳ, trao đổi với nhóm để hợp nhất thay đổi.

## 3. Tạo môi trường Python và cấu hình

Chạy các lệnh từ thư mục chứa `docker-compose.yml`. Khi pull bản cập nhật, dùng lệnh cài requirements nếu tệp phụ thuộc có thay đổi.

```powershell
if (-not (Test-Path '.venv\Scripts\python.exe')) {
    py -3.13 -m venv .venv
}
.\.venv\Scripts\python.exe -m pip install -r backend/requirements.txt
if (-not (Test-Path '.env')) {
    Copy-Item .env.example .env
}
notepad .env
```

Giữ các biến Ollama có sẵn trong mẫu. Điền `ADMIN_PASS` bằng mật khẩu quản trị do bạn chọn, rồi thêm cấu hình PostgreSQL dưới đây vào `.env`.

```dotenv
DB_RUNTIME=docker
DB_HOST=127.0.0.1
DB_PORT=5433
DB_NAME=rag_chatbot
DB_USER=rag_app
DB_PASSWORD=THAY_BANG_MAT_KHAU_POSTGRESQL_CUA_BAN
```

Thay giá trị mẫu của `DB_PASSWORD` trước khi chạy Docker. `.env` chứa mật khẩu cục bộ và thuộc danh sách bỏ qua của Git. Nếu máy đã cấu hình `.postgresql/connection.env`, backend đọc tệp đó trước. Khi đó, tiếp tục dùng thông tin kết nối hiện có và thêm `--env-file .postgresql/connection.env` ngay sau `docker compose` trong các lệnh bên dưới. Khi chạy `psql`, dùng tên người dùng và database đã cấu hình trên máy.

## 4. Khởi động và khởi tạo PostgreSQL

```powershell
docker compose up -d --wait
docker compose ps
```

Dịch vụ `postgres` phải hiển thị `healthy` và ánh xạ cổng `127.0.0.1:5433->5432/tcp`.

Với database trống vừa tạo, chạy các lệnh sau để tạo 8 bảng và bật pgvector. Các lệnh dùng `rag_app` và `rag_chatbot` như ở bước 3.

```powershell
docker compose cp backend/database/schema.sql postgres:/tmp/rag-schema.sql
docker compose cp backend/database/enable_pgvector.sql postgres:/tmp/rag-vector.sql
docker compose exec -T postgres psql -U rag_app -d rag_chatbot -v ON_ERROR_STOP=1 -f /tmp/rag-schema.sql -f /tmp/rag-vector.sql
docker compose exec -T postgres psql -U rag_app -d rag_chatbot -c '\dt' -c "SELECT extversion FROM pg_extension WHERE extname = 'vector';"
```

### Cập nhật đầy đủ 15 bảng (bổ sung 7 bảng mới từ sau 05/12/2026)

Nếu database của bạn mới tạo theo `schema.sql` ở trên hoặc đang dùng bản database cũ từ trước ngày 05/12/2026, hãy chạy thêm tệp migration sau để tạo đủ **7 bảng mới** (`customer_profiles`, `support_tickets`, `unmet_service_notes`, `customer_contracts`, `ai_logs`, `ai_feedback`, `ai_evaluations`), cập nhật cột/ràng buộc cho `conversation_sessions`, `service_plans` và index HNSW (an toàn khi chạy lại nhiều lần, không mất dữ liệu cũ):

```powershell
docker compose cp backend/database/migrate_since_2026_12_05.sql postgres:/tmp/migrate_since_2026_12_05.sql
docker compose exec -T postgres psql -U rag_app -d rag_chatbot -v ON_ERROR_STOP=1 -f /tmp/migrate_since_2026_12_05.sql
docker compose exec -T postgres psql -U rag_app -d rag_chatbot -c '\dt'
```

- Nếu Docker/Postgres trên máy dùng tài khoản `postgres` thay vì `rag_app`, đổi `-U rag_app` thành `-U postgres` (hoặc chạy trực tiếp `psql -v ON_ERROR_STOP=1 -h 127.0.0.1 -p 5433 -U rag_app -d rag_chatbot -f backend/database/migrate_since_2026_12_05.sql`).
- *(Tùy chọn)* Để nạp thêm 12 hợp đồng mẫu vào bảng `customer_contracts`, chạy tiếp:

```powershell
docker compose cp backend/database/seed_customer_contracts.sql postgres:/tmp/seed_customer_contracts.sql
docker compose exec -T postgres psql -U rag_app -d rag_chatbot -v ON_ERROR_STOP=1 -f /tmp/seed_customer_contracts.sql
```

GitHub chứa mã nguồn và schema. Dữ liệu của mỗi máy nằm trong Docker volume của máy đó. Nếu cần dùng dữ liệu chung, lấy bản dữ liệu mẫu đã được nhóm duyệt.

Để thử bảng giá trên database mới, có thể thêm một gói minh họa. Giá trong câu lệnh chỉ dùng cho demo.

```powershell
docker compose exec -T postgres psql -U rag_app -d rag_chatbot -v ON_ERROR_STOP=1 -c "INSERT INTO service_plans (plan_code, service_category, plan_name, price_vnd, vcpu, ram_base_gb, storage_gb, source_page) VALUES ('DEMO-VPS-1', 'CLOUD_VPS', 'Cloud VPS Demo', 99000, 1, 2, 20, 1) ON CONFLICT (plan_code) DO NOTHING;"
```

## 5. Tải model và mở chương trình

```powershell
ollama pull qwen2.5:7b
ollama pull bge-m3
ollama list
```

Qwen sinh câu trả lời và BGE-M3 tạo vector cho tài liệu lẫn câu hỏi. [Qwen 2.5 7B](https://ollama.com/library/qwen2.5:7b) · [BGE-M3](https://ollama.com/library/bge-m3)

Nếu `ollama list` báo không kết nối được, mở lại Ollama hoặc chạy `ollama serve` trong một cửa sổ PowerShell riêng. Sau đó chạy backend và giữ terminal này mở.

```powershell
.\run_backend.bat
```

- Mở [trang khách hàng](http://127.0.0.1:3001) để xem bảng giá và mở chatbot.
- Mở [trang quản trị](http://127.0.0.1:3001/admin) và đăng nhập bằng `ADMIN_USER` và `ADMIN_PASS` trong `.env`.
- Mở [kiểm tra hệ thống](http://127.0.0.1:3001/api/health) và kiểm tra `diagnostics.postgresBridge.available` là `true`, cổng là `5433`. `ragConnected` sẽ thành `true` khi đã có tài liệu duyệt và có đoạn văn bản trong database.

## 6. Thử chatbot và nạp tài liệu

1. Nếu đã thêm gói minh họa, mở chatbot và hỏi **Cho tôi xem giá gói Cloud VPS Demo.** Kiểm tra câu trả lời hiển thị gói đã tạo.
2. Vào **Quản trị → Kho tri thức RAG**, chọn nguồn **Tệp từ máy**. Có thể dùng PDF có lớp văn bản, DOCX, TXT hoặc Markdown, tối đa 10 MB. Với PDF dạng ảnh, chạy OCR để tạo lớp văn bản trước khi tải.
3. Để tự thử, tạo tệp UTF-8 `sao-luu-demo.txt` với nội dung **Trong môi trường demo, bản sao lưu được giữ trong 7 ngày.** Chọn **Approved (Cho phép RAG trả lời)** trước khi bấm **Nạp tài liệu & Tạo Vector**, rồi kiểm tra số đoạn và số vector đã tạo.
4. Hỏi chatbot **Trong môi trường demo, bản sao lưu được giữ bao lâu?** Kiểm tra câu trả lời và tài liệu trích dẫn. Tải lại trang trong cùng trình duyệt để kiểm tra lịch sử phiên chat.

Để xem bảng trong DBeaver, tạo kết nối **PostgreSQL** bằng host `127.0.0.1`, cổng `5433`, database `rag_chatbot`, người dùng `rag_app` và mật khẩu `DB_PASSWORD` trong `.env`. Sau khi **Test Connection**, mở **Schemas → public → Tables** và làm mới danh sách nếu cần.

## 7. Chạy lại sau mỗi lần pull

1. Dừng backend bằng `Ctrl+C`, rồi chạy `git pull --ff-only`.
2. Cài lại dependencies nếu `backend/requirements.txt` thay đổi. Bổ sung biến mới từ `.env.example` vào `.env` nếu bản cập nhật cần.
3. Mở Docker Desktop và Ollama, chạy `docker compose up -d --wait`. Nếu bản cập nhật có thay đổi schema (như lần bổ sung bảng từ sau 05/12/2026), chạy lại script migration ở mục 4 (`docker compose cp backend/database/migrate_since_2026_12_05.sql postgres:/tmp/migrate_since_2026_12_05.sql` rồi `docker compose exec -T postgres psql -U rag_app -d rag_chatbot -v ON_ERROR_STOP=1 -f /tmp/migrate_since_2026_12_05.sql`), sau đó chạy `.\run_backend.bat`.

Khi ngừng làm việc, nhấn `Ctrl+C` ở terminal backend và chạy `docker compose stop`. Lệnh `docker compose down -v` xóa volume PostgreSQL, vì vậy chỉ dùng khi chủ động muốn xóa database thử nghiệm.

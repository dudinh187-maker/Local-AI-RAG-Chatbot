# Hướng Dẫn Chạy Giao Diện Web & Backend FastAPI

## 1. Yêu cầu môi trường
- **Python 3.10+**
- **PostgreSQL + pgvector** (khởi chạy bằng `docker compose up -d` ở thư mục gốc dự án, mặc định cổng `5433`)
- **Ollama** chạy cục bộ với 2 model:
  ```bash
  ollama pull bge-m3
  ollama pull qwen2.5:7b
  ```

## 2. Cấu hình và cài đặt thư viện

1. Tạo tệp `.env` ở thư mục gốc từ tệp mẫu `.env.example`:
   ```powershell
   Copy-Item .env.example .env
   ```
   *(Kiểm tra lại `DB_PORT=5433` nếu dùng Docker của nhóm hoặc `5432` nếu dùng PostgreSQL cài trực tiếp trên máy, và đặt `ADMIN_PASS` cho trang quản trị).*

2. Cài đặt thư viện Python:
   ```powershell
   pip install -r backend/requirements.txt
   ```

## 3. Khởi động hệ thống

Chạy tệp `run_backend.bat` hoặc dùng lệnh từ thư mục gốc dự án:

```powershell
python -m uvicorn backend.main:app --host 127.0.0.1 --port 3001
```

> **Tự động khởi tạo CSDL:** Khi khởi động, Backend tự động bổ sung bảng/cột còn thiếu (`IF NOT EXISTS`) mà không ảnh hưởng dữ liệu hiện có. Nếu bảng `service_plans` và `rag_documents` đang trống (`0` dòng), hệ thống sẽ tự nạp 20 gói dịch vụ và 8 đoạn tri thức mẫu từ `02_Data/processed/`.

## 4. Địa chỉ truy cập
- **Trang khách hàng & Live Chat AI RAG:** `http://127.0.0.1:3001/?chat=open`
- **Trang quản trị CSKH & Kho tri thức RAG:** `http://127.0.0.1:3001/admin`
- **Kiểm tra trạng thái hệ thống (Health API):** `http://127.0.0.1:3001/api/health`

@echo off
cd /d "%~dp0"
echo Starting 168winwin Python FastAPI + Ollama RAG Server on http://127.0.0.1:3001 ...
if exist ".venv\Scripts\python.exe" (
    ".venv\Scripts\python.exe" -m uvicorn backend.main:app --host 127.0.0.1 --port 3001
) else if exist "backend\.venv\Scripts\python.exe" (
    "backend\.venv\Scripts\python.exe" -m uvicorn backend.main:app --host 127.0.0.1 --port 3001
) else if exist "venv\Scripts\python.exe" (
    "venv\Scripts\python.exe" -m uvicorn backend.main:app --host 127.0.0.1 --port 3001
) else (
    python -m uvicorn backend.main:app --host 127.0.0.1 --port 3001
)

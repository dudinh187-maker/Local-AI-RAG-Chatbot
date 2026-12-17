@REM  @echo off
@REM  cd /d "%~dp0"
@REM  echo Starting Python FastAPI + Ollama RAG Server on http://127.0.0.1:3001 ...
@REM  if exist ".venv\Scripts\python.exe" (
@REM      ".venv\Scripts\python.exe" -m uvicorn backend.main:app --host 127.0.0.1 --port 3001
@REM  ) else if exist "venv\Scripts\python.exe" (
@REM      "venv\Scripts\python.exe" -m uvicorn backend.main:app --host 127.0.0.1 --port 3001
@REM  ) else (
@REM      python -m uvicorn backend.main:app --host 127.0.0.1 --port 3001
@REM  )

@echo off
echo Starting Python FastAPI + Ollama RAG Server on http://127.0.0.1:3001 ...
cd /d "%~dp0"
backend\.venv\Scripts\python.exe -m uvicorn backend.main:app --reload --host 127.0.0.1 --port 3001
pause
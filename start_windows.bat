@echo off
setlocal
echo ============================================================
echo   Aureva - Intelligent Promotion & Inventory Alignment Platform
echo   Clarity for every retail decision.
echo ============================================================
echo.

cd /d "%~dp0"

echo [1/2] Initializing database, synthetic dataset, ML model, and RAG index...
python scripts\init_db.py
if %ERRORLEVEL% NEQ 0 (
    echo ERROR: Initialization failed. Verify Python 3.11+ and dependencies in requirements.txt.
    pause
    exit /b 1
)

echo.
echo [2/2] Starting Aureva server at http://127.0.0.1:8000 ...
echo Press Ctrl+C to stop the server.
python -m uvicorn app.main:app --host 127.0.0.1 --port 8000
endlocal

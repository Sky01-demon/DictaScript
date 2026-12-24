@echo off
setlocal
set "PYTHONUTF8=1"
set "PYTHONIOENCODING=utf-8"
set "PYTHONUNBUFFERED=1"
"%~dp0..\src-python\.venv\Scripts\python.exe" "%~dp0agent.py" --ui %*

@echo off
chcp 65001 >nul
setlocal
set "ROOT=%~dp0"
set "PKG=%ROOT%release-voice\DictaScript-Voice\DictaScript 语音助手.exe"
if exist "%PKG%" (
  start "" "%PKG%" --ui %*
  exit /b 0
)
if exist "%ROOT%src-python\.venv\Scripts\pythonw.exe" (
  start "" "%ROOT%src-python\.venv\Scripts\pythonw.exe" "%ROOT%desktop-agent\agent.py" --ui %*
  exit /b 0
)
echo DictaScript 语音助手未找到。请运行 python desktop-agent\build_voice_exe.py 或保留 src-python\.venv。
pause
exit /b 1

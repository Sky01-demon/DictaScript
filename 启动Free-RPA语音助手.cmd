@echo off
setlocal
set "ROOT=%~dp0"
set "PKG=%ROOT%release-voice\Free-RPA-Voice-Assistant\Free-RPA-Voice-Assistant.exe"
if exist "%PKG%" (
  start "" "%PKG%" --ui %*
  exit /b 0
)
if exist "%ROOT%src-python\.venv\Scripts\pythonw.exe" (
  start "" "%ROOT%src-python\.venv\Scripts\pythonw.exe" "%ROOT%desktop-agent\agent.py" --ui %*
  exit /b 0
)
echo Free-RPA voice assistant not found. Build it with: python desktop-agent\build_voice_exe.py -- or keep src-python\.venv.
pause
exit /b 1

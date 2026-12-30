@echo off
title DictaScript - 启动中...
cd /d "%~dp0"

echo ============================================
echo     DictaScript - 可视化流程自动化平台（开发预览）
echo ============================================
echo.
echo 正在启动开发服务器...
echo 启动后浏览器会自动打开，如未打开请手动访问:
echo   http://localhost:5173
echo.
echo 按 Ctrl+C 可停止服务器
echo ============================================
echo.

where node >nul 2>nul
if errorlevel 1 (
  echo 未找到 Node.js，请安装 Node.js 20+ 后重试。
  pause
  exit /b 1
)
node node_modules\vite\bin\vite.js --open

pause

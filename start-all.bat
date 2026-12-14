@echo off
chcp 65001 >nul
cd /d "%~dp0"
title 智慧停车 - 一键启动（后端 + 前端开发）

echo ==========================================
echo   智慧停车 - 后端 + 前端开发模式
echo ==========================================
echo.
echo 只有需要改前端代码时才用这个脚本（需要 Node.js）。
echo 单纯运行系统请双击 start.bat。
echo.
echo 正在打开两个窗口 ...
echo.

start "智慧停车-后端 8000" "%~dp0start-backend.bat"
timeout /t 3 >nul
start "智慧停车-前端 5173" "%~dp0start-frontend.bat"

echo.
echo 已打开两个窗口。
echo   后端  http://localhost:8000
echo   前端  http://localhost:5173
echo.
echo 本窗口 8 秒后自动关闭。
timeout /t 8 >nul

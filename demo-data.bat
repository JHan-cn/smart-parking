@echo off
chcp 65001 >nul
setlocal
title 智慧停车 - 生成演示数据
cd /d "%~dp0backend"

echo ==========================================
echo   生成近 7 天演示数据
echo   （停车记录 + 支付流水，让图表有内容）
echo ==========================================
echo.

if not exist ".venv\Scripts\python.exe" goto novenv

echo 提示：如果服务正在运行且用的是 SQLite，建议先关掉服务窗口再执行，
echo       避免数据库被占用导致等待。用 MySQL 的话可以直接跑。
echo.

".venv\Scripts\python.exe" "scripts\seed_demo.py"
if errorlevel 1 goto fail

echo.
echo 完成。回到 http://localhost:8000/ 刷新，即可看到 7 日收入趋势、
echo 收费流水、停车记录等数据。
echo.
pause
exit /b 0

:novenv
echo [提示] 还没有初始化运行环境。
echo        请先双击 start.bat 跑一次（它会自动装好依赖），然后再执行本脚本。
echo.
pause
exit /b 1

:fail
echo.
echo [错误] 生成失败，请查看上方输出。
pause
exit /b 1

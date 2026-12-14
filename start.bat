@echo off
chcp 65001 >nul
title 智慧停车 - 一键启动 (http://localhost:8000)
cd /d "%~dp0"

echo ==========================================
echo   智慧停车 - 无人值守收费系统
echo ==========================================
echo.
echo 本脚本会自动完成：查找/安装 Python 3.13 - 建虚拟环境 - 装依赖
echo                  选择数据库（有 MySQL 用 MySQL，没有就用 SQLite）
echo.
echo 无需安装 Node.js、无需配置数据库账号，直接可用。
echo.

start /min "" powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0scripts\open-when-ready.ps1" -Port 8000 -Url "http://localhost:8000"

call "%~dp0scripts\run-backend.bat"

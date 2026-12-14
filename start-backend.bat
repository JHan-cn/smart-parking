@echo off
chcp 65001 >nul
title 智慧停车 - 后端服务 (http://localhost:8000)
call "%~dp0scripts\run-backend.bat"

@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0"
title 智慧停车 - 打包分发

echo ==========================================
echo   打包可分发包（自动排除 venv / node_modules）
echo ==========================================
echo.

call "%~dp0scripts\python-env.bat"
if errorlevel 1 goto fail

echo.
"%SP_PY%" "%~dp0tools\package.py"
if errorlevel 1 goto fail

echo.
echo 压缩包在 out\ 目录下，把这个 zip 发出去即可。
pause
exit /b 0

:fail
echo.
echo [错误] 打包失败，请查看上方输出。
pause
exit /b 1

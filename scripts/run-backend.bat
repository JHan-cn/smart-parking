@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0..\backend"

echo ==========================================
echo   智慧停车系统 - 后端服务
echo ==========================================
echo.

call "%~dp0python-env.bat"
if errorlevel 1 goto abort

echo.
echo [2/4] 检查虚拟环境 ...
if not exist ".venv\Scripts\python.exe" goto create_venv
".venv\Scripts\python.exe" -c "import sys" >nul 2>&1
if errorlevel 1 goto rebuild_venv
goto check_deps

:rebuild_venv
echo        检测到不可用的虚拟环境（常见于从别的电脑整包拷贝），正在重建 ...
rmdir /s /q ".venv"

:create_venv
echo        创建虚拟环境 .venv ...
"%SP_PY%" -m venv .venv
if errorlevel 1 goto fail_venv

:check_deps
echo [3/4] 检查依赖 ...
".venv\Scripts\python.exe" -c "import fastapi, sqlalchemy, cv2, onnxruntime, hyperlpr3, jwt, pymysql" >nul 2>&1
if errorlevel 1 goto install_deps
echo        依赖完整
goto check_env

:install_deps
echo        依赖缺失，开始安装（首次约 2-5 分钟，请勿关闭窗口）...
".venv\Scripts\python.exe" -m pip install --upgrade pip -q
".venv\Scripts\python.exe" -m pip install -r requirements.txt
if errorlevel 1 goto fail_deps
".venv\Scripts\python.exe" -m pip install --no-deps hyperlpr3==0.1.3
if errorlevel 1 goto fail_deps

:check_env
if exist ".env" goto run
echo [4/4] 生成配置文件 .env ...
copy .env.example .env >nul

:run
echo.
echo 服务启动中 ...
echo   控制台      http://localhost:8000/
echo   接口文档    http://localhost:8000/api/docs
echo   默认账号    admin / Admin@12345
echo.
echo 关闭本窗口即停止服务。
echo.
".venv\Scripts\python.exe" -m uvicorn app.main:app --host 0.0.0.0 --port 8000
goto stopped

:fail_venv
echo.
echo [错误] 虚拟环境创建失败，请检查 Python 3.13 安装是否完整。
echo        可尝试删除 backend\.venv 目录后重试。
pause
exit /b 1

:fail_deps
echo.
echo [错误] 依赖安装失败，请检查网络、代理或 pip 源设置。
pause
exit /b 1

:stopped
echo.
echo [服务已退出] 若上方有报错信息，请截图反馈。
pause
exit /b 0

:abort
echo.
echo [错误] 环境准备失败，已终止启动。
pause
exit /b 1

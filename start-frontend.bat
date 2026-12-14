@echo off
chcp 65001 >nul
setlocal
title 智慧停车 - 前端开发服务 (http://localhost:5173)
cd /d "%~dp0frontend"

echo ==========================================
echo   智慧停车 - 前端开发服务
echo ==========================================
echo.
echo 注意：这个脚本只是「改前端代码时」用的热更新服务，需要 Node.js 18+。
echo       如果只是想运行系统看效果，请直接双击根目录的 start.bat 即可，
echo       它会用已构建好的界面在 http://localhost:8000 打开，不需要 Node。
echo.

where node >nul 2>&1
if errorlevel 1 goto no_node

echo Node 版本:
node --version
echo.

if exist "node_modules" goto run
echo 首次运行，安装前端依赖（约 1-3 分钟）...
call npm install --no-audit --no-fund
if errorlevel 1 goto fail_install

:run
echo.
echo 前端启动中 ... 访问 http://localhost:5173
echo 后端需同时运行（start.bat 或 start-backend.bat）
echo 关闭本窗口即停止服务。
echo.
call npm run dev
goto stopped

:no_node
echo [错误] 未找到 Node.js。
echo        如果只是运行系统，不需要装 Node，直接双击 start.bat 即可。
echo.
pause
exit /b 1

:fail_install
echo.
echo [错误] 前端依赖安装失败，请检查网络或代理设置。
pause
exit /b 1

:stopped
echo.
echo [服务已退出] 若上方有报错信息，请截图反馈。
pause
endlocal

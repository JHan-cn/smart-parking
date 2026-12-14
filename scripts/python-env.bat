@echo off
chcp 65001 >nul
rem ============================================================
rem  定位可用的 Python 3.13，找不到就自动安装
rem  供其他 bat 以 call 方式调用：成功时设置 SP_PY 并返回 0
rem  故意不使用 setlocal，让 SP_PY 能传回调用方
rem ============================================================

set "SP_PY="
set "SP_VER="

echo [1/4] 查找 Python 3.13 ...

rem ---- 1. 用户自定义环境变量优先 ----
if defined SMART_PARKING_PY call :check "%SMART_PARKING_PY%"
if defined SP_PY goto found

rem ---- 2. 常见安装位置（不写死盘符，逐个探测）----
call :check "%LOCALAPPDATA%\Programs\Python\Python313\python.exe"
if defined SP_PY goto found

call :check "%ProgramFiles%\Python313\python.exe"
if defined SP_PY goto found

call :check "%ProgramFiles(x86)%\Python313\python.exe"
if defined SP_PY goto found

call :check "D:\dev_tools\python3.13\python.exe"
if defined SP_PY goto found

call :check "D:\dev_tools\Python313\python.exe"
if defined SP_PY goto found

call :check "C:\Python313\python.exe"
if defined SP_PY goto found

rem ---- 3. py 启动器登记的 3.13 ----
for /f "delims=" %%p in ('py -3.13 -c "import sys;print(sys.executable)" 2^>nul') do call :check "%%p"
if defined SP_PY goto found

rem ---- 4. 都没有：自动安装 ----
echo.
echo [环境] 本机没有找到 Python 3.13，开始自动安装（约 1-3 分钟）...
echo        安装位置：%LOCALAPPDATA%\Programs\Python\Python313
echo.

where winget >nul 2>&1
if errorlevel 1 goto manual_download

echo [环境] 尝试通过 winget 安装 ...
winget install --id Python.Python.3.13 -e --source winget --accept-package-agreements --accept-source-agreements --disable-interactivity
call :check "%LOCALAPPDATA%\Programs\Python\Python313\python.exe"
if defined SP_PY goto found

:manual_download
echo [环境] 改用 Python 官方安装包 ...
set "SP_INST=%TEMP%\sp-python313.exe"
powershell -NoProfile -ExecutionPolicy Bypass -Command "try { Invoke-WebRequest -Uri 'https://www.python.org/ftp/python/3.13.14/python-3.13.14-amd64.exe' -OutFile '%SP_INST%' -UseBasicParsing } catch { exit 1 }"
if not exist "%SP_INST%" goto fail

start /wait "" "%SP_INST%" /quiet InstallAllUsers=0 TargetDir="%LOCALAPPDATA%\Programs\Python\Python313" Include_pip=1 Include_launcher=0 Include_test=0 Include_doc=0 PrependPath=0 Shortcuts=0 AssociateFiles=0

call :check "%LOCALAPPDATA%\Programs\Python\Python313\python.exe"
if defined SP_PY goto found
goto fail

:found
echo [环境] 解释器：%SP_PY%
"%SP_PY%" --version
exit /b 0

:fail
echo.
echo [错误] 未能自动安装 Python 3.13，请手动安装后重试：
echo        1. 打开 https://www.python.org/downloads/release/python-31314/
echo        2. 下载 Windows installer (64-bit)
echo        3. 安装时勾选 "Add python.exe to PATH"，或装到任意目录
echo        4. 若装在自定义目录，可设置环境变量 SMART_PARKING_PY 指向 python.exe
echo.
echo        注意：本项目必须用 3.13，3.14 / 3.15 缺少依赖轮子会装不上。
echo.
exit /b 1

rem ============================================================
rem  子过程：校验候选解释器是否真的是 3.13
rem ============================================================
:check
if "%~1"=="" goto :eof
if not exist "%~1" goto :eof
"%~1" -c "import sys;sys.exit(0 if sys.version_info[:2]==(3,13) else 1)" >nul 2>&1
if errorlevel 1 goto :eof
set "SP_PY=%~1"
goto :eof

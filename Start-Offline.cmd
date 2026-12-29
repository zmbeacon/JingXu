@echo off
setlocal
set "JINGXU_OFFLINE=1"
set "PYTHONUTF8=1"
set "PYTHONDONTWRITEBYTECODE=1"
chcp 65001 >nul
echo 镜序 JingXu - 本机离线演练
set "JXPY="
where.exe py.exe >nul 2>&1
if not errorlevel 1 (
    py.exe -3 -B -c "import sys; sys.exit(sys.version_info < (3,10))" >nul 2>&1
    if not errorlevel 1 set "JXPY=py.exe -3"
)
if not defined JXPY (
    where.exe python.exe >nul 2>&1
    if not errorlevel 1 (
        python.exe -B -c "import sys; sys.exit(sys.version_info < (3,10))" >nul 2>&1
        if not errorlevel 1 set "JXPY=python.exe"
    )
)
if not defined JXPY (
    echo 本机需要 Python 3.10 或更高版本。请把 README.md 交给 Agent 检查。
    pause
    exit /b 1
)
if exist "%~dp0MANIFEST.json" (
    %JXPY% -B -X utf8 "%~dp0install.py"
    if errorlevel 1 (
        echo 校验失败。请将完整发行包解压到空目录后再试。
        pause
        exit /b 2
    )
)
%JXPY% -B -X utf8 "%~dp0demo.py" --open-page
set "JXRC=%ERRORLEVEL%"
echo.
pause
exit /b %JXRC%

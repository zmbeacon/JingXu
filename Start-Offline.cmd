@echo off
setlocal
set "JINGXU_OFFLINE=1"
set "PYTHONUTF8=1"
chcp 65001 >nul
echo JingXu - OFFLINE timing demo
where python.exe >nul 2>&1
if errorlevel 1 (
    echo Python 3.10 or higher required. See README.md.
    pause
    exit /b 1
)
python.exe -B -X utf8 "%~dp0demo.py"
set "JXRC=%ERRORLEVEL%"
echo.
pause
exit /b %JXRC%

@echo off
setlocal
cd /d "%~dp0"
set "PYTHONPATH=%~dp0src"

rem Console output is captured even when the window closes immediately.
set "LOGDIR=%~dp0data\logs"
if not exist "%LOGDIR%" mkdir "%LOGDIR%" >nul 2>nul
if not exist "%LOGDIR%" set "LOGDIR=%TEMP%\WuWaLauncher-logs"
if not exist "%LOGDIR%" mkdir "%LOGDIR%" >nul 2>nul
set "CONSOLELOG=%LOGDIR%\console.log"
>>"%CONSOLELOG%" echo ===== %DATE% %TIME% argv=%* =====

rem Launch elevated once; the GUI writes Win64/XXMI files and injects through XXMI.
net session >nul 2>&1
if errorlevel 1 (
    powershell -NoProfile -ExecutionPolicy Bypass -Command "Start-Process -FilePath '%~f0' -WorkingDirectory '%~dp0' -Verb RunAs"
    exit /b
)

where python >nul 2>nul
if errorlevel 1 (
    set "PY=C:\Users\WINDOWS11\AppData\Local\Programs\Python\Python312\python.exe"
) else (
    set "PY=python"
)

"%PY%" run.py %* >>"%CONSOLELOG%" 2>&1
set "RC=%ERRORLEVEL%"
if not "%RC%"=="0" (
    echo.
    echo [exit %RC%] 以下是本次运行的控制台输出：
    type "%CONSOLELOG%"
    echo.
    echo 完整日志：%CONSOLELOG%
    pause
)
endlocal & exit /b %RC%

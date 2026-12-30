@echo off
setlocal
chcp 65001 >nul
title Сборка патча трекера
for %%I in ("%~dp0..\..") do set "ROOT=%%~fI"
set "PY=%ROOT%\runtime\embedded\python313\python.exe"
if not exist "%PY%" (
    echo [ERROR] Не найден %PY%
    pause
    exit /b 1
)
"%PY%" "%~dp0make_patch.py" %*
set "RC=%ERRORLEVEL%"
echo.
pause
endlocal & exit /b %RC%

@echo off
setlocal
chcp 65001 >nul
title Публикация обновления трекера
set "ROOT=%~dp0.."
set "PY=%ROOT%\runtime\embedded\python313\python.exe"
if not exist "%PY%" (
    echo [ERROR] Не найден %PY%
    pause
    exit /b 1
)
"%PY%" "%ROOT%\tools\build_release.py" %*
echo.
pause
endlocal

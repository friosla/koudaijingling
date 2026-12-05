@echo off
setlocal DisableDelayedExpansion
set "PYTHONUTF8=1"
chcp 65001 >nul
cd /d "%~dp0"

set "PY="
set "PY_ARGS="
if exist "%~dp0.venv\Scripts\python.exe" (
    set "PY=%~dp0.venv\Scripts\python.exe"
) else (
    where py >nul 2>&1
    if not errorlevel 1 (
        set "PY=py"
        set "PY_ARGS=-3"
    ) else (
        where python >nul 2>&1
        if not errorlevel 1 (
            set "PY=python"
        ) else (
            where python3 >nul 2>&1
            if not errorlevel 1 (
                set "PY=python3"
            )
        )
    )
)

if "%PY%"=="" (
    echo [ERROR] Python 3 not found. Please install Python 3 and Pillow first.
    pause
    exit /b 1
)

"%PY%" %PY_ARGS% "%~dp0work\tools\launch_win.py" %*
set "RC=%ERRORLEVEL%"
if not "%RC%"=="0" (
    echo.
    echo Launch exited with code %RC%.
    pause
)
exit /b %RC%

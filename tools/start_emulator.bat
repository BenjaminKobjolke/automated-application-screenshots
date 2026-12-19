@echo off
setlocal
:: Protected standalone startup; Python uses the shared emulator launch policy.
:: Usage: tools\start_emulator.bat [avd_name] [port]

set "REPO_ROOT=%~dp0.."
if not exist "%REPO_ROOT%\pyproject.toml" (
    echo ERROR: could not locate the Screenshots repository from this script.
    exit /b 1
)
where uv >nul 2>nul
if errorlevel 1 (
    echo ERROR: uv is required to start an emulator.
    exit /b 1
)
if not exist "%REPO_ROOT%\.venv\Scripts\python.exe" (
    echo ERROR: repository Python environment is unavailable. Run uv sync first.
    exit /b 1
)
pushd "%REPO_ROOT%" >nul
uv run --no-sync python -m screenshot_tool.emulator_start_cli %*
set "RESULT=%ERRORLEVEL%"
popd
exit /b %RESULT%

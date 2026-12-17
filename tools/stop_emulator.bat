@echo off
setlocal
:: Stop the emulator of one AVD; every other running emulator is left alone.
:: Usage: tools\stop_emulator.bat avd_name

if "%~1"=="" (
    echo ERROR: no AVD given. Usage: tools\stop_emulator.bat avd_name
    exit /b 1
)

set "ADB="
for /f "delims=" %%P in ('where adb 2^>nul') do if not defined ADB set "ADB=%%P"
if not defined ADB if defined ANDROID_HOME if exist "%ANDROID_HOME%\platform-tools\adb.exe" set "ADB=%ANDROID_HOME%\platform-tools\adb.exe"
if not defined ADB if defined ANDROID_SDK_ROOT if exist "%ANDROID_SDK_ROOT%\platform-tools\adb.exe" set "ADB=%ANDROID_SDK_ROOT%\platform-tools\adb.exe"
if not defined ADB (
    echo ERROR: adb not found on PATH, in ANDROID_HOME or in ANDROID_SDK_ROOT.
    exit /b 1
)

powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0stop_emulator.ps1" -Avd "%~1"
exit /b %ERRORLEVEL%

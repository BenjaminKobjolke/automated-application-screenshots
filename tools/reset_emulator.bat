@echo off
setlocal
:: Reset one AVD: stop its emulator, then start it again with wiped user data.
:: Usage: tools\reset_emulator.bat avd_name [port]
:: The name is required: a default would wipe whichever AVD happens to be listed first.

if "%~1"=="" (
    echo ERROR: no AVD given. Usage: tools\reset_emulator.bat avd_name [port]
    exit /b 1
)

rem -wipe-data refuses to run while the AVD is in use, so it must be gone first.
call "%~dp0stop_emulator.bat" %1
if errorlevel 1 exit /b 1

set "EMULATOR_EXTRA_ARGS=-wipe-data"
call "%~dp0start_emulator.bat" %1 %2
exit /b %ERRORLEVEL%

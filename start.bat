@echo off
setlocal
if not defined GARMIN_MONITOR_HOME set "GARMIN_MONITOR_HOME=%USERPROFILE%\.garmin-monitor"
set "VENV=%GARMIN_MONITOR_HOME%\venv"
cd /d "%~dp0"

rem Reinstall only when requirements.txt differs from what was installed last time.
"%SystemRoot%\System32\fc.exe" /b requirements.txt "%VENV%\installed.txt" >nul 2>&1
if not errorlevel 1 goto launch

echo Installing components, please wait...
if exist "%VENV%\Scripts\python.exe" goto install
py -3 -c "import sys; sys.exit(sys.version_info < (3, 12))"
if errorlevel 1 (
    echo Python 3.12 or newer is required: https://www.python.org/downloads/
    pause
    exit /b 1
)
py -3 -m venv "%VENV%"
if errorlevel 1 goto failed

:install
"%VENV%\Scripts\python.exe" -m pip install --quiet --disable-pip-version-check -r requirements.txt
if errorlevel 1 goto failed
copy /y requirements.txt "%VENV%\installed.txt" >nul

:launch
if "%~1"=="" (
    start "" "%VENV%\Scripts\pythonw.exe" -m garmin_monitor
) else (
    "%VENV%\Scripts\python.exe" -m garmin_monitor %*
)
exit /b

:failed
echo Installation failed. Check the network and run start.bat again.
pause
exit /b 1

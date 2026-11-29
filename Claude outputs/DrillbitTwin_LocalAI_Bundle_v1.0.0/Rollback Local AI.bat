@echo off
setlocal
cd /d "%~dp0"
set "APP=%~1"
if "%APP%"=="" if exist "%~dp0..\launcher.py" set "APP=%~dp0.."
if "%APP%"=="" if exist "C:\E-1400-7\DrillbitTwin_Windows_Offline\launcher.py" set "APP=C:\E-1400-7\DrillbitTwin_Windows_Offline"
if "%APP%"=="" set /p "APP=Full path of the DrillbitTwin_Windows_Offline folder: "
if not exist "%APP%\runtime\python\python.exe" ( echo DrillBit Twin application not found in "%APP%". & pause & exit /b 1 )
"%APP%\runtime\python\python.exe" "%~dp0install_local_ai.py" rollback --app "%APP%"
pause

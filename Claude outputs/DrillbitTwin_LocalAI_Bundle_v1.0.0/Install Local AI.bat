@echo off
setlocal
cd /d "%~dp0"
title DrillBit Twin - Install Local AI (offline)
set "APP=%~1"
if "%APP%"=="" if exist "%~dp0..\launcher.py" set "APP=%~dp0.."
if "%APP%"=="" if exist "C:\E-1400-7\DrillbitTwin_Windows_Offline\launcher.py" set "APP=C:\E-1400-7\DrillbitTwin_Windows_Offline"
if "%APP%"=="" set /p "APP=Full path of the DrillbitTwin_Windows_Offline folder: "
if not exist "%APP%\runtime\python\python.exe" (
  echo The DrillBit Twin application was not found in "%APP%".
  echo Run:  "Install Local AI.bat" "C:\path\to\DrillbitTwin_Windows_Offline"
  pause
  exit /b 1
)
"%APP%\runtime\python\python.exe" "%~dp0install_local_ai.py" install --app "%APP%" %2 %3 %4 %5
set RC=%ERRORLEVEL%
echo.
if %RC% NEQ 0 echo Installation did not complete. Any changes were rolled back automatically. See logs\local_ai_install_*.log in the application folder.
pause
exit /b %RC%

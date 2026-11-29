@echo off
setlocal
cd /d "%~dp0"
title DrillBit Twin - install Local AI application part (no model)
set "APP=C:\E-1400-7\DrillbitTwin_Windows_Offline"
echo Stopping DrillBit Twin...
"%APP%\runtime\python\python.exe" "%APP%\launcher.py" stop
"%APP%\runtime\python\python.exe" "%~dp0install_local_ai.py" install --app "%APP%" --model none > "%APP%\logs\local_ai_install_console.txt" 2>&1
set RC=%ERRORLEVEL%
type "%APP%\logs\local_ai_install_console.txt"
echo Starting DrillBit Twin...
"%APP%\runtime\python\python.exe" "%APP%\launcher.py" start
echo INSTALL_EXIT_CODE=%RC%>> "%APP%\logs\local_ai_install_console.txt"
echo Done. You can close this window.
pause

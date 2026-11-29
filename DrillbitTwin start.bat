@echo off
setlocal
cd /d "%~dp0"
title Drillbit Twin - Start
if not exist "runtime\python\python.exe" (
  echo The Windows runtime is missing. Copy the entire Windows Offline folder.
  pause
  exit /b 1
)
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "Create Shortcuts.ps1"
"runtime\python\python.exe" "launcher.py" start
if errorlevel 1 pause

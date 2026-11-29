@echo off
setlocal
cd /d "%~dp0"
title Drillbit Twin - Stop
"runtime\python\python.exe" "launcher.py" stop
if errorlevel 1 pause

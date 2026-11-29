@echo off
setlocal
cd /d "%~dp0"
title DrillBit Twin - Install Local AI (small model, offline)
rem Installs the small model (Qwen2.5-1.5B, about 1.5 GB of memory) whatever the PC RAM. Same checks, backup and rollback as "Install Local AI.bat".
call "%~dp0Install Local AI.bat" "" --model qwen2.5-1.5b

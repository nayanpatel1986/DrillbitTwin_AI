@echo off
rem Read-only check of this PC for a local LLM runtime (no downloads, no changes).
set OUT=%~dp0local_ai_check.txt
echo DrillBit Twin local AI check %DATE% %TIME% > "%OUT%"
echo ==== CPU / RAM / OS ==== >> "%OUT%"
powershell -NoProfile -Command "Get-CimInstance Win32_Processor | Select Name,NumberOfCores,NumberOfLogicalProcessors | Format-List; Get-CimInstance Win32_ComputerSystem | Select @{n='RAM_GB';e={[math]::Round($_.TotalPhysicalMemory/1GB,1)}} | Format-List; Get-CimInstance Win32_OperatingSystem | Select Caption,Version | Format-List" >> "%OUT%" 2>&1
echo ==== GPU ==== >> "%OUT%"
powershell -NoProfile -Command "Get-CimInstance Win32_VideoController | Select Name,@{n='VRAM_GB';e={[math]::Round($_.AdapterRAM/1GB,1)}},DriverVersion | Format-List" >> "%OUT%" 2>&1
where nvidia-smi >> "%OUT%" 2>&1 && nvidia-smi --query-gpu=name,memory.total,memory.free --format=csv >> "%OUT%" 2>&1
echo ==== DISK ==== >> "%OUT%"
powershell -NoProfile -Command "Get-PSDrive -PSProvider FileSystem | Select Name,@{n='FreeGB';e={[math]::Round($_.Free/1GB,0)}},@{n='UsedGB';e={[math]::Round($_.Used/1GB,0)}} | Format-Table" >> "%OUT%" 2>&1
echo ==== LOCAL LLM RUNTIMES ==== >> "%OUT%"
where ollama >> "%OUT%" 2>&1
where llama-server >> "%OUT%" 2>&1
where lms >> "%OUT%" 2>&1
if exist "%LOCALAPPDATA%\Programs\Ollama" echo Ollama folder present: %LOCALAPPDATA%\Programs\Ollama >> "%OUT%"
if exist "%USERPROFILE%\.ollama\models" (echo Ollama models folder: & dir /s /b "%USERPROFILE%\.ollama\models\manifests") >> "%OUT%" 2>&1
if exist "%USERPROFILE%\.lmstudio" echo LM Studio folder present >> "%OUT%"
if exist "%USERPROFILE%\.cache\lm-studio" echo LM Studio cache present >> "%OUT%"
powershell -NoProfile -Command "Get-ChildItem -Path C:\,D:\ -Include *.gguf -Recurse -ErrorAction SilentlyContinue -Depth 4 | Select FullName,@{n='GB';e={[math]::Round($_.Length/1GB,1)}} | Format-Table -AutoSize" >> "%OUT%" 2>&1
echo ==== LISTENING LOCAL ENDPOINTS (11434 ollama, 1234 lmstudio, 8080 llama.cpp) ==== >> "%OUT%"
netstat -ano | findstr /R ":11434 :1234 :8080 " >> "%OUT%" 2>&1
echo done >> "%OUT%"

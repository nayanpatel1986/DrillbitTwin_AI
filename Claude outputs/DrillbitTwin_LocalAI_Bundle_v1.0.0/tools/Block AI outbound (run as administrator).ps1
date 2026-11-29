# Optional hardening: Windows Firewall rule that blocks ANY outbound connection by the local model server.
# The model server listens on 127.0.0.1 only and never needs the network; loopback traffic is not affected by this rule.
# Right-click > Run with PowerShell as Administrator, or:  powershell -ExecutionPolicy Bypass -File "Block AI outbound (run as administrator).ps1" -App "C:\E-1400-7\DrillbitTwin_Windows_Offline"
param([string]$App = "C:\E-1400-7\DrillbitTwin_Windows_Offline")
$exe = Join-Path $App "runtime\llm\llama-server.exe"
if (-not (Test-Path $exe)) { Write-Error "Not found: $exe (install the Local AI first)"; exit 1 }
Get-NetFirewallRule -DisplayName "DrillBit Twin Local AI - block outbound" -ErrorAction SilentlyContinue | Remove-NetFirewallRule
New-NetFirewallRule -DisplayName "DrillBit Twin Local AI - block outbound" -Direction Outbound -Program $exe -Action Block -Profile Any | Out-Null
New-NetFirewallRule -DisplayName "DrillBit Twin Local AI - block inbound from network" -Direction Inbound -Program $exe -Action Block -Profile Any -RemoteAddress Internet,LocalSubnet -ErrorAction SilentlyContinue | Out-Null
Write-Host "Firewall rules added for $exe"

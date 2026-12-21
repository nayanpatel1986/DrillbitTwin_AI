param(
    [Parameter(Mandatory=$true)][string]$TrialIp,
    [Parameter(Mandatory=$true)][string]$SlbSourceIp,
    [Parameter(Mandatory=$true)][string]$ServerCertPem,
    [Parameter(Mandatory=$true)][string]$ServerKeyPem,
    [Parameter(Mandatory=$true)][string]$CaPem
)

$ErrorActionPreference = 'Stop'
$appRoot = Split-Path -Parent (Split-Path -Parent $PSScriptRoot)
$python = Join-Path $appRoot 'runtime\python\python.exe'
$backend = Join-Path $appRoot 'backend'
$wsdl = Join-Path $env:TEMP 'drillbit-witsml-dev\official-devkit\doc\Standards\energyml\api\witsml\v1.4.1\witsml_v1.4.1.1_api\WMLS.WSDL'
$ruleName = 'WITSML 1411 SLB synthetic trial'
$devDb = 'postgresql://witsmltest@127.0.0.1:25432/postgres'

if ($TrialIp -eq $SlbSourceIp) { throw 'SLB source IP must differ from the trial server IP.' }
if (-not (Get-NetIPAddress -AddressFamily IPv4 -IPAddress $TrialIp -ErrorAction SilentlyContinue)) {
    throw 'Trial IP is not assigned to a local IPv4 interface.'
}
if (-not (Test-Path -LiteralPath $wsdl -PathType Leaf)) { throw 'Official WMLS.WSDL is missing.' }
if (Get-NetTCPConnection -LocalPort 18443 -State Listen -ErrorAction SilentlyContinue) {
    throw 'Port 18443 is already in use.'
}
$rule = Get-NetFirewallRule -DisplayName $ruleName -ErrorAction SilentlyContinue
if (-not $rule -or @($rule).Count -ne 1 -or $rule.Enabled -ne 'True' -or $rule.Action -ne 'Allow') {
    throw 'The reviewed, enabled source-restricted Windows Firewall rule is missing.'
}
$port = $rule | Get-NetFirewallPortFilter
$addresses = $rule | Get-NetFirewallAddressFilter
if (@($port.LocalPort).Count -ne 1 -or [string]$port.LocalPort -ne '18443' -or
    [string]$port.Protocol -notin @('TCP', '6') -or
    @($addresses.LocalAddress).Count -ne 1 -or [string]$addresses.LocalAddress -ne $TrialIp -or
    @($addresses.RemoteAddress).Count -ne 1 -or [string]$addresses.RemoteAddress -ne $SlbSourceIp) {
    throw 'Firewall rule must allow only the reviewed source IP to this IP and TCP 18443.'
}
& $python (Join-Path $backend 'tests\check_witsml_trial_certificate.py') `
    --ip $TrialIp --cert $ServerCertPem --key $ServerKeyPem --ca $CaPem
if ($LASTEXITCODE -ne 0) { throw 'Certificate preflight failed.' }

$env:WITSML_DEV_DATABASE_URL = $devDb
$env:WITSML_DEV_WSDL = $wsdl
$env:WITSML_DEV_PUBLIC_ENDPOINT = "https://${TrialIp}:18443/witsml"
Remove-Item Env:DATABASE_URL -ErrorAction SilentlyContinue
Remove-Item Env:JWT_SECRET -ErrorAction SilentlyContinue
Write-Host "Synthetic SOAP trial only: $env:WITSML_DEV_PUBLIC_ENDPOINT"
Write-Host 'Foreground process; press Ctrl+C to stop. No PLC or production DB access.'
Push-Location $backend
try {
    & $python -m uvicorn services.witsml_dev_soap:app --host $TrialIp --port 18443 `
        --ssl-certfile $ServerCertPem --ssl-keyfile $ServerKeyPem `
        --no-proxy-headers --no-access-log
} finally {
    Pop-Location
}

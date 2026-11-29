$ErrorActionPreference = 'Stop'
$shell = New-Object -ComObject WScript.Shell
foreach ($action in @('start', 'stop')) {
    $shortcut = $shell.CreateShortcut((Join-Path $PSScriptRoot "DrillbitTwin $action.lnk"))
    $executable = Join-Path $PSScriptRoot "DrillbitTwin $action.exe"
    $shortcut.TargetPath = if (Test-Path -LiteralPath $executable) {
        $executable
    } else {
        Join-Path $PSScriptRoot "DrillbitTwin $action.bat"
    }
    $shortcut.WorkingDirectory = $PSScriptRoot
    $shortcut.IconLocation = "$executable,0"
    $shortcut.Description = "Drillbit Twin - $action application"
    $shortcut.Save()
}

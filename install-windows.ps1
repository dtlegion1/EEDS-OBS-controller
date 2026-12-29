#Requires -Version 5.1
$ErrorActionPreference = "Stop"
Set-Location -Path $PSScriptRoot

function Find-Python {
    $candidates = @(
        "py -3",
        "python",
        "python3"
    )
    foreach ($candidate in $candidates) {
        try {
            $version = & cmd /c "$candidate -c `"import sys; print(sys.version)`"" 2>$null
            if ($LASTEXITCODE -eq 0 -and $version) {
                return $candidate
            }
        } catch {
            continue
        }
    }
    throw "Python 3.10+ was not found. Install it from https://www.python.org/downloads/windows/ and re-run this script."
}

Write-Host "EEDS OBS + PTZ Controller installer" -ForegroundColor Yellow
$python = Find-Python
Write-Host "Using $python"

if (-not (Test-Path ".venv\Scripts\python.exe")) {
    Write-Host "Creating virtual environment..."
    & cmd /c "$python -m venv .venv"
}

$venvPython = Join-Path $PSScriptRoot ".venv\Scripts\python.exe"
& $venvPython -m pip install --upgrade pip
& $venvPython -m pip install -r (Join-Path $PSScriptRoot "requirements.txt")

$desktop = [Environment]::GetFolderPath("Desktop")
$shortcutPath = Join-Path $desktop "EEDS OBS Controller.lnk"
$shell = New-Object -ComObject WScript.Shell
$shortcut = $shell.CreateShortcut($shortcutPath)
$shortcut.TargetPath = Join-Path $PSScriptRoot "start-controller.bat"
$shortcut.WorkingDirectory = $PSScriptRoot
$shortcut.WindowStyle = 1
$shortcut.Description = "EEDS OBS + PTZ Controller"
$shortcut.Save()
Write-Host "Desktop shortcut created: $shortcutPath"

try {
    $ruleName = "EEDS OBS Controller 8090"
    if (-not (Get-NetFirewallRule -DisplayName $ruleName -ErrorAction SilentlyContinue)) {
        New-NetFirewallRule -DisplayName $ruleName -Direction Inbound -Protocol TCP -LocalPort 8090 -Action Allow -Profile Private | Out-Null
        Write-Host "Allowed inbound TCP 8090 on the Private network profile."
    }
} catch {
    Write-Host "Could not add a firewall rule automatically. Allow Python on private networks if phones cannot connect."
}

Write-Host "Starting controller..."
Start-Process -FilePath (Join-Path $PSScriptRoot "start-controller.bat")
Start-Sleep -Seconds 2
Start-Process "http://127.0.0.1:8090"
Write-Host "Open http://EEDSPC:8090 or the Tailscale IP of this PC from phones and tablets."

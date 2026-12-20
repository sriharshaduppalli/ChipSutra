# ChipSutra local Windows tester: start / stop / status / desktop app.
# Ports, paths and model defaults come from toolchain.json (see scripts\toolchain.ps1).
# Usage (repo root or this folder):
#   .\scripts\chipsutra-local.ps1 -App
#   .\scripts\chipsutra-local.ps1 -Start
#   .\scripts\chipsutra-local.ps1 -Stop
#   .\scripts\chipsutra-local.ps1 -Status
#   .\scripts\chipsutra-local.ps1 -Shortcut
param(
    [switch]$Start,
    [switch]$Stop,
    [switch]$Status,
    [switch]$App,
    [switch]$Shortcut,
    [int]$HealthRetries = 45
)

$ErrorActionPreference = "Stop"
. (Join-Path $PSScriptRoot "toolchain.ps1")
$Cfg = Get-ChipSutraConfig
$Root = $Cfg.Root
$Backend = $Cfg.Backend
$Frontend = $Cfg.Frontend
$Py = $Cfg.VenvPython
$Pyw = $Cfg.VenvPythonw
$RunBackend = Join-Path $Backend "run-backend.ps1"
$FrontendEnv = Join-Path $Frontend ".env"
$FrontendEnvExample = Join-Path $Frontend ".env.example"

function Get-ListenPids([int]$Port) {
    $ids = @()
    try {
        $conns = Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue
        foreach ($c in $conns) {
            if ($c.OwningProcess -and $c.OwningProcess -ne 0) { $ids += [int]$c.OwningProcess }
        }
    } catch {}
    return $ids | Select-Object -Unique
}

function Stop-Port([int]$Port) {
    foreach ($procId in (Get-ListenPids $Port)) {
        try { Stop-Process -Id $procId -Force -ErrorAction SilentlyContinue } catch {}
    }
}

function Ensure-FrontendEnv {
    if (-not (Test-Path $FrontendEnv)) {
        if (Test-Path $FrontendEnvExample) {
            Copy-Item $FrontendEnvExample $FrontendEnv
        } else {
            Set-Content -Path $FrontendEnv -Value "REACT_APP_BACKEND_URL=$($Cfg.BackendUrl)`n" -Encoding ascii
        }
    }
}

function Get-NpmCmd {
    $cmd = Join-Path $env:ProgramFiles "nodejs\npm.cmd"
    if (Test-Path $cmd) { return $cmd }
    $found = Get-Command npm.cmd -ErrorAction SilentlyContinue
    if ($found) { return $found.Source }
    $found = Get-Command npm -ErrorAction SilentlyContinue
    if ($found) { return $found.Source }
    return $null
}

function Start-BackendProc {
    if (Test-Url $Cfg.BackendHealthUrl) {
        Write-Host "[chipsutra] backend already up"
        return
    }
    if (-not (Test-Path $Py)) { throw (Get-VenvHint $Cfg) }
    Set-ChipSutraBackendEnv $Cfg
    Write-Host "[chipsutra] starting backend :$($Cfg.BackendPort)"
    if (Test-Path $RunBackend) {
        Start-Process -FilePath "powershell.exe" -ArgumentList @(
            "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", $RunBackend
        ) -WorkingDirectory $Backend -WindowStyle Minimized | Out-Null
    } else {
        Start-Process -FilePath $Py -ArgumentList @(
            "-m", "uvicorn", "server:app", "--host", "0.0.0.0", "--port", "$($Cfg.BackendPort)"
        ) -WorkingDirectory $Backend -WindowStyle Minimized | Out-Null
    }
}

function Start-FrontendProc {
    if (Test-Url $Cfg.FrontendProbeUrl) {
        Write-Host "[chipsutra] frontend already up"
        return
    }
    Ensure-FrontendEnv
    $npm = Get-NpmCmd
    if (-not $npm) { throw "npm not found. Install Node.js $($Cfg.NodeVersion) from https://nodejs.org" }
    if (-not (Test-Path (Join-Path $Frontend "node_modules"))) {
        Write-Host "[chipsutra] installing frontend packages (first run)..."
        & $npm "install" --prefix $Frontend
        if ($LASTEXITCODE -ne 0) { throw "npm install failed" }
    }
    $env:BROWSER = "none"
    $env:PORT = "$($Cfg.FrontendPort)"
    Write-Host "[chipsutra] starting frontend :$($Cfg.FrontendPort)"
    Start-Process -FilePath $npm -ArgumentList @("start") -WorkingDirectory $Frontend -WindowStyle Minimized | Out-Null
}

function Wait-Healthy {
    $be = $false
    $fe = $false
    for ($i = 1; $i -le $HealthRetries; $i++) {
        $be = Test-Url $Cfg.BackendHealthUrl
        $fe = Test-Url $Cfg.FrontendProbeUrl
        if ($be -and $fe) {
            Write-Host "[chipsutra] ready - $($Cfg.FrontendUrl)   API $($Cfg.BackendUrl)/api/health"
            return $true
        }
        Start-Sleep -Seconds 2
    }
    Write-Warning "[chipsutra] timed out (backend=$be frontend=$fe). Check minimized console windows."
    return $false
}

function Get-AdminHint {
    $envPath = Join-Path $Backend ".env"
    $email = "admin@chipsutra.local"
    if (Test-Path $envPath) {
        foreach ($line in Get-Content $envPath) {
            if ($line -like "ADMIN_EMAIL=*") {
                $raw = $line.Split("=", 2)[1].Trim()
                $email = $raw.Trim([char]34).Trim([char]39)
            }
        }
    }
    return $email
}

function Write-Status {
    $ollama = Test-Url "$($Cfg.OllamaUrl)/api/tags"
    $be = Test-Url $Cfg.BackendHealthUrl
    $fe = Test-Url $Cfg.FrontendProbeUrl
    $obj = [ordered]@{
        backend  = $be
        frontend = $fe
        ollama   = $ollama
        portal   = $Cfg.FrontendUrl
        api      = "$($Cfg.BackendUrl)/api/health"
        admin    = Get-AdminHint
        venv     = (Test-Path $Py)
    }
    $obj | ConvertTo-Json -Compress
}

function New-DesktopShortcut {
    $bat = Join-Path $Root "ChipSutra-Local.bat"
    $lnk = Join-Path ([Environment]::GetFolderPath("Desktop")) "ChipSutra Local.lnk"
    $w = New-Object -ComObject WScript.Shell
    $s = $w.CreateShortcut($lnk)
    $s.TargetPath = $bat
    $s.WorkingDirectory = $Root
    $s.WindowStyle = 7
    $s.Description = "ChipSutra local tester"
    $s.Save()
    Write-Host "[chipsutra] desktop shortcut: $lnk"
}

function Start-App {
    $exe = if (Test-Path $Pyw) { $Pyw } elseif (Test-Path $Py) { $Py } else { $null }
    if (-not $exe) { throw (Get-VenvHint $Cfg) }
    $gui = Join-Path $PSScriptRoot "chipsutra_local_app.py"
    Start-Process -FilePath $exe -ArgumentList @($gui) -WorkingDirectory $Root | Out-Null
}

if ($App) { Start-App; return }
if ($Shortcut) { New-DesktopShortcut; return }
if ($Status) { Write-Status; return }
if ($Stop) {
    Write-Host "[chipsutra] stopping listeners on :$($Cfg.BackendPort) and :$($Cfg.FrontendPort) (Ollama stays up)"
    Stop-Port $Cfg.BackendPort
    Stop-Port $Cfg.FrontendPort
    Start-Sleep -Seconds 1
    Write-Status
    return
}
if ($Start -or (-not ($Start -or $Stop -or $Status -or $App -or $Shortcut))) {
    Start-BackendProc
    Start-FrontendProc
    $ok = Wait-Healthy
    if ($ok) { Start-Process $Cfg.FrontendUrl | Out-Null }
    if ($ok) { exit 0 } else { exit 1 }
}

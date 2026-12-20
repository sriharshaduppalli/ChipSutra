# Start ChipSutra frontend + backend with basic supervision (restart on crash).
# Ports, paths and model defaults come from toolchain.json (see scripts\toolchain.ps1).
# Usage (from repo root):
#   .\scripts\start-chipsutra.ps1
#   .\scripts\start-chipsutra.ps1 -Once   # no restart loop
param(
    [switch]$Once,
    [int]$HealthRetries = 30
)

$ErrorActionPreference = "Stop"
. (Join-Path $PSScriptRoot "toolchain.ps1")
$Cfg = Get-ChipSutraConfig
$Py = if (Test-Path $Cfg.VenvPython) { $Cfg.VenvPython } else { "python" }

function Start-Backend {
    Write-Host "[chipsutra] starting backend :$($Cfg.BackendPort)"
    Set-ChipSutraBackendEnv $Cfg
    return Start-Process -FilePath $Py -ArgumentList @("-m", "uvicorn", "server:app", "--host", "0.0.0.0", "--port", "$($Cfg.BackendPort)") `
        -WorkingDirectory $Cfg.Backend -PassThru -WindowStyle Minimized
}

function Start-Frontend {
    Write-Host "[chipsutra] starting frontend :$($Cfg.FrontendPort)"
    $npm = (Get-Command npm -ErrorAction SilentlyContinue).Source
    if (-not $npm) { throw "npm not found on PATH" }
    $env:PORT = "$($Cfg.FrontendPort)"
    return Start-Process -FilePath $npm -ArgumentList @("start") `
        -WorkingDirectory $Cfg.Frontend -PassThru -WindowStyle Minimized
}

function Wait-Healthy {
    for ($i = 1; $i -le $HealthRetries; $i++) {
        $be = Test-Url $Cfg.BackendHealthUrl
        $fe = Test-Url $Cfg.FrontendProbeUrl
        if ($be -and $fe) {
            Write-Host "[chipsutra] healthy - $($Cfg.FrontendUrl)  (API $($Cfg.BackendUrl)/api/health)"
            return $true
        }
        Start-Sleep -Seconds 2
    }
    Write-Warning "[chipsutra] health check timed out (backend=$be frontend=$fe) - check windows"
    return $false
}

$beProc = $null
$feProc = $null
try {
    if (-not (Test-Url $Cfg.BackendHealthUrl)) {
        $beProc = Start-Backend
    } else {
        Write-Host "[chipsutra] backend already up"
    }
    if (-not (Test-Url $Cfg.FrontendProbeUrl)) {
        $feProc = Start-Frontend
    } else {
        Write-Host "[chipsutra] frontend already up"
    }
    Wait-Healthy | Out-Null

    if ($Once) {
        Write-Host "[chipsutra] -Once: leaving processes running; exiting supervisor"
        return
    }

    Write-Host "[chipsutra] supervisor running - Ctrl+C to stop watching (child processes keep running unless you close them)"
    while ($true) {
        Start-Sleep -Seconds 5
        if (-not (Test-Url $Cfg.BackendHealthUrl)) {
            Write-Warning "[chipsutra] backend down - restarting"
            if ($beProc -and -not $beProc.HasExited) { try { Stop-Process -Id $beProc.Id -Force } catch {} }
            $beProc = Start-Backend
        }
        if (-not (Test-Url $Cfg.FrontendProbeUrl)) {
            Write-Warning "[chipsutra] frontend down - restarting"
            if ($feProc -and -not $feProc.HasExited) { try { Stop-Process -Id $feProc.Id -Force } catch {} }
            $feProc = Start-Frontend
        }
    }
} finally {
    # Leave children running so a closed supervisor does not kill the portal mid-use.
}

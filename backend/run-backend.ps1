# Start the ChipSutra API from the backend venv (Python version from toolchain.json;
# avoids Windows Python 3.14 + Atlas TLS issues).
$ErrorActionPreference = "Stop"
. (Join-Path $PSScriptRoot "..\scripts\toolchain.ps1")
$Cfg = Get-ChipSutraConfig
$Py = $Cfg.VenvPython

if (-not (Test-Path $Py)) {
    Write-Host "Creating $($Cfg.Venv) with Python $($Cfg.PythonVersion)..."
    py "-$($Cfg.PythonVersion)" -m venv $Cfg.Venv
    & $Py -m pip install -r (Join-Path $Cfg.Backend "requirements-oss.txt")
}

Write-Host "Using:" (& $Py --version)
# Prefers the 7B ChipSutra-VLSI tag for TB quality (the router falls back to 3B if missing).
Set-ChipSutraBackendEnv $Cfg
Set-Location $Cfg.Backend
& $Py -m uvicorn server:app --host 0.0.0.0 --port $Cfg.BackendPort @args

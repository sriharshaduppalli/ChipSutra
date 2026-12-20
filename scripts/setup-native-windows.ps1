# ChipSutra on Windows WITHOUT Docker (Docker Hub blocked / EOF pulls).
# Uses: native Ollama + ChipSutra-VLSI model + MongoDB Atlas + local Python/React.
param(
    [switch]$InstallOllama,
    [switch]$BuildModel,
    [switch]$InstallPythonDeps
)

$ErrorActionPreference = 'Stop'
. (Join-Path $PSScriptRoot 'toolchain.ps1')
$Cfg = Get-ChipSutraConfig
$Root = $Cfg.Root
Set-Location $Root

function Test-Cmd($n) { [bool](Get-Command $n -ErrorAction SilentlyContinue) }

& (Join-Path $Root 'scripts\bootstrap.ps1') -Quiet

Write-Host ''
Write-Host '=== ChipSutra native Windows setup (no Docker) ==='
Write-Host ''

if (-not (Test-Cmd ollama)) {
    if ($InstallOllama -and (Test-Cmd winget)) {
        Write-Host 'Installing Ollama via winget...'
        winget install -e --id Ollama.Ollama --accept-package-agreements --accept-source-agreements
        Write-Host 'Open a NEW PowerShell window, then:'
        Write-Host "  cd $Root"
        Write-Host '  .\setup-native.ps1 -BuildModel -InstallPythonDeps'
        exit 0
    }
    Write-Host 'Ollama not found. Run: .\setup-native.ps1 -InstallOllama'
    Write-Host 'Or install from https://ollama.com/download'
    exit 1
}

if ($BuildModel) {
    $mf = Join-Path $Cfg.Modelfiles 'Modelfile.3b'
    if (-not (Test-Path $mf)) { Write-Error "Missing $mf" }
    Write-Host "Pulling base model $($Cfg.ModelFastBase) (Ollama CDN, not Docker Hub)..."
    ollama pull $Cfg.ModelFastBase
    Write-Host "Creating $($Cfg.ModelFast) ..."
    ollama create $Cfg.ModelFast -f $mf
    Write-Host 'Model ready.'
}

$envFile = Join-Path $Cfg.Backend '.env'
$envText = Get-Content $envFile -Raw
if ($envText -match 'MONGO_URL="mongodb://localhost' -or $envText -match 'MONGO_URL=mongodb://localhost') {
    Write-Host ''
    Write-Host 'IMPORTANT: Complete Step 1 - MongoDB Atlas in backend\.env'
    Write-Host '  Guide: https://github.com/sriharshaduppalli/ChipSutra/blob/main/docs/MONGODB_ATLAS_SETUP.md'
    Write-Host '  MONGO_URL="mongodb+srv://<db_user>:<db_password>@cluster....mongodb.net/chipsutra_db?retryWrites=true&w=majority"'
    Write-Host '  Free cluster: https://www.mongodb.com/cloud/atlas/register'
    Write-Host ''
}

if ($envText -notmatch 'OLLAMA_URL') {
    Add-Content $envFile "`nOLLAMA_URL=$($Cfg.OllamaUrl)`nOLLAMA_MODEL=$($Cfg.ModelFast)"
} else {
    Write-Host 'Ensure backend\.env has:'
    Write-Host "  OLLAMA_URL=$($Cfg.OllamaUrl)"
    Write-Host "  OLLAMA_MODEL=$($Cfg.ModelFast)"
}

if ($InstallPythonDeps) {
    Write-Host 'Installing Python dependencies...'
    python -m pip install -r (Join-Path $Cfg.Backend 'requirements-oss.txt')
}

Write-Host ''
Write-Host '=== Start ChipSutra (two terminals) ==='
Write-Host "Terminal 1 - backend (always use the Python $($Cfg.PythonVersion) venv, not the default python):"
Write-Host "  cd $Root\backend"
Write-Host '  .\run-backend.ps1'
Write-Host "  # or: .\.venv\Scripts\Activate.ps1  then  python -m uvicorn server:app --host 0.0.0.0 --port $($Cfg.BackendPort)"
Write-Host ''
Write-Host 'Terminal 2 - frontend:'
Write-Host "  cd $Root\frontend"
Write-Host '  yarn install'
Write-Host '  yarn start'
Write-Host ''
Write-Host "Open $($Cfg.FrontendUrl)  (API health: $($Cfg.BackendUrl)/api/health)"
Write-Host 'Note: Verilator sim needs Linux/Docker; AI Generate works natively on Windows.'

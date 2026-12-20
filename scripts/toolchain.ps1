# Shared settings for the Windows launchers, read from toolchain.json (single source of truth).
# Dot-source it, then ask for the config object:
#   . (Join-Path $PSScriptRoot "toolchain.ps1")
#   $Cfg = Get-ChipSutraConfig

$script:ChipSutraRoot = Split-Path -Parent $PSScriptRoot

function Get-ChipSutraConfig {
    $tc = Get-Content -Raw -Path (Join-Path $script:ChipSutraRoot "toolchain.json") | ConvertFrom-Json
    $root = $script:ChipSutraRoot
    $venv = Join-Path $root $tc.paths.backend_venv
    $be = [int]$tc.ports.backend
    $fe = [int]$tc.ports.frontend
    [pscustomobject]@{
        Root             = $root
        Backend          = Join-Path $root $tc.paths.backend
        Frontend         = Join-Path $root $tc.paths.frontend
        BackendTools     = Join-Path $root $tc.paths.backend_tools
        Modelfiles       = Join-Path $root $tc.paths.modelfiles
        Venv             = $venv
        VenvPython       = Join-Path $venv "Scripts\python.exe"
        VenvPythonw      = Join-Path $venv "Scripts\pythonw.exe"
        PythonVersion    = $tc.runtime.python
        NodeVersion      = $tc.runtime.node
        BackendPort      = $be
        FrontendPort     = $fe
        BackendUrl       = "http://localhost:$be"
        BackendHealthUrl = "http://127.0.0.1:$be/api/health"
        FrontendUrl      = "http://localhost:$fe"
        FrontendProbeUrl = "http://127.0.0.1:$fe"
        OllamaUrl        = "http://127.0.0.1:$($tc.ports.ollama)"
        ModelDefault     = $tc.models.default
        ModelFast        = $tc.models.fast
        ModelFastBase    = $tc.models.fast_base
        ModelFastFile    = Join-Path (Join-Path $root $tc.paths.modelfiles) ("Modelfile." + ($tc.models.fast -split ':', 2)[1])
        OllamaDownloadUrl = $tc.ollama.download_url
        OllamaWingetId   = $tc.ollama.winget_id
        VlsiLlmRepo      = $tc.repos.vlsi_llm
    }
}

function Test-Url([string]$Url) {
    try {
        $r = Invoke-WebRequest -Uri $Url -UseBasicParsing -TimeoutSec 3
        return ($r.StatusCode -ge 200 -and $r.StatusCode -lt 500)
    } catch { return $false }
}

# Defaults for a native backend run; a variable that is already set always wins.
function Set-ChipSutraBackendEnv($Cfg) {
    if (-not $env:OLLAMA_URL) { $env:OLLAMA_URL = $Cfg.OllamaUrl }
    if (-not $env:OLLAMA_MODEL) { $env:OLLAMA_MODEL = $Cfg.ModelDefault }
    if (-not $env:CHIPSUTRA_PREFER_7B) { $env:CHIPSUTRA_PREFER_7B = "true" }
    if (-not $env:CHIPSUTRA_VERIFY_TB) { $env:CHIPSUTRA_VERIFY_TB = "auto" }
    # The WSL Verilator shim (backend\tools\verilator.bat) enables the auto compile gate.
    if ((Test-Path $Cfg.BackendTools) -and ($env:PATH -notlike "*$($Cfg.BackendTools)*")) {
        $env:PATH = "$($Cfg.BackendTools);$env:PATH"
    }
}

function Get-VenvHint($Cfg) {
    "Missing $($Cfg.Venv). Create it with: py -$($Cfg.PythonVersion) -m venv `"$($Cfg.Venv)`" then " +
        "`"$($Cfg.VenvPython)`" -m pip install -r `"$(Join-Path $Cfg.Backend 'requirements-oss.txt')`""
}

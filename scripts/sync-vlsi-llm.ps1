# Export canonical ChipSutra model files to the public ChipSutra-VLSI-LLM mirror.
#
# This script used to copy the OTHER way (mirror -> ChipSutra), from when the LLM
# repo was canonical. That stopped being true: the architecture work landed in
# models/chipsutra-vlsi/ (v1.8.1) while the mirror stalled at v1.2.1. Running the
# old direction would have regressed the product, including back to
# repeat_penalty 1.18 - a measured defect that punished repeated port names.
#
# Kept under the old name so anyone running the familiar command gets the correct
# behaviour instead of a silent downgrade.
#
# Usage:
#   .\scripts\sync-vlsi-llm.ps1                                  # clone mirror, export
#   .\scripts\sync-vlsi-llm.ps1 ..\ChipSutra-VLSI-LLM            # use a local clone
#   .\scripts\sync-vlsi-llm.ps1 -Check                           # drift check only
param(
    [string]$SourceRepo = $env:CHIPSUTRA_VLSI_LLM_REPO,
    [switch]$Check
)

$ErrorActionPreference = 'Stop'
$Root = Split-Path -Parent (Split-Path -Parent $MyInvocation.MyCommand.Path)
$Export = Join-Path $Root 'scripts\export_vlsi_llm.py'
. (Join-Path $Root 'scripts\toolchain.ps1')
$Cfg = Get-ChipSutraConfig

if (-not $SourceRepo) {
    $Tmp = Join-Path $env:TEMP ("chipsutra-vlsi-mirror-" + [guid]::NewGuid().ToString())
    git clone --depth 1 $Cfg.VlsiLlmRepo $Tmp
    $SourceRepo = $Tmp
    Write-Host "[export] cloned mirror to temp"
}

$pyArgs = @($Export, '--repo', $SourceRepo)
if ($Check) { $pyArgs += '--check' }

& py -3 @pyArgs
exit $LASTEXITCODE

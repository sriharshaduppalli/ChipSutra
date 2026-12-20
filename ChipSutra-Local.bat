@echo off
rem Opens the ChipSutra Local control panel. Paths and versions come from toolchain.json
rem (via scripts\toolchain.ps1); a missing venv prints the exact command to create it.
setlocal
cd /d "%~dp0"
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0scripts\chipsutra-local.ps1" -App
if errorlevel 1 (
  echo Then double-click this file again.
  pause
)

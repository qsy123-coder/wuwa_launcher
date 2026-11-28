$ErrorActionPreference = "Stop"

$Root = Split-Path -Parent $MyInvocation.MyCommand.Definition
Set-Location $Root
$env:PYTHONPATH = Join-Path $Root "src"

Write-Host "Installing runtime and build dependencies..." -ForegroundColor Cyan
python -m pip install --disable-pip-version-check -r requirements.txt
python -m pip install --disable-pip-version-check nuitka

Write-Host "Building WuWaDX12Launcher.exe with Nuitka..." -ForegroundColor Cyan
python -m nuitka `
    --standalone `
    --onefile `
    --enable-plugin=tk-inter `
    --windows-console-mode=disable `
    --include-package=customtkinter `
    --include-package=wuwa_dx12_launcher `
    --output-dir=dist `
    --output-filename=WuWaDX12Launcher.exe `
    --assume-yes-for-downloads `
    run.py

Write-Host "Done: dist\WuWaDX12Launcher.exe" -ForegroundColor Green

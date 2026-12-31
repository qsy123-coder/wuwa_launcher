param(
    [string]$XxmiRoot = "F:\XXMI",
    [string]$Win64 = "F:\Wuthering Waves\Wuthering Waves Game\Client\Binaries\Win64",
    [string]$Output = "dist\WuWaLauncher",
    [string]$OvertonePayload = "",
    [string]$TimbreDir = "",
    [string]$Dlss5NrDir = "",
    [switch]$PayloadOnly,
    [switch]$WithShaders
)

$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $MyInvocation.MyCommand.Definition
Set-Location $Root
$env:PYTHONPATH = Join-Path $Root "src"

# Nuitka lives in the launcher's 3.12 install here, while bare `python` may be
# an older interpreter without it.  Let WUWA_PYTHON override the choice.
$Python = $env:WUWA_PYTHON
if (-not $Python) {
    $candidate = Join-Path $env:LOCALAPPDATA "Programs\Python\Python312\python.exe"
    $Python = if (Test-Path $candidate) { $candidate } else { "python" }
}
$env:WUWA_PYTHON = $Python

Write-Host "==> Staging payload" -ForegroundColor Cyan
$payloadArgs = @(
    "tools\build_payload.py",
    "--xxmi-root", $XxmiRoot,
    "--output", ".build\payload"
)
if (Test-Path $Win64) {
    $payloadArgs += @("--win64", $Win64)
}
if ($WithShaders) {
    $payloadArgs += "--with-shaders"
}
if ($OvertonePayload) {
    $payloadArgs += @("--overtone-payload", $OvertonePayload)
}
if ($TimbreDir) {
    $payloadArgs += @("--timbre-dir", $TimbreDir)
}
if ($Dlss5NrDir) {
    $payloadArgs += @("--dlss5-nr-dir", $Dlss5NrDir)
}
& $Python @payloadArgs
if ($LASTEXITCODE -ne 0) { throw "payload build failed" }

$proxy = Join-Path $Root "tools\swapchain_proxy\WuWaSwapchainProxy.dll"
if (-not (Test-Path $proxy)) {
    throw "missing WuWaSwapchainProxy.dll (build tools\swapchain_proxy\build.ps1 first)"
}
Copy-Item -Force $proxy (Join-Path $Root ".build\payload\XXMI\WWMI\WuWaSwapchainProxy.dll")
Write-Host "staged swapchain proxy" -ForegroundColor DarkGray

if ($PayloadOnly) {
    Write-Host "payload only: $Root\.build\payload" -ForegroundColor Green
    exit 0
}

Write-Host "==> Building WuWaLauncher.exe (Nuitka standalone)" -ForegroundColor Cyan
$buildDir = Join-Path $Root ".build\nuitka"
if (Test-Path $buildDir) { Remove-Item -Recurse -Force $buildDir }
& $Python -m nuitka `
    --standalone `
    --enable-plugin=tk-inter `
    --windows-console-mode=disable `
    --windows-uac-admin `
    "--windows-icon-from-ico=$Root\assets\app.ico" `
    --include-package=customtkinter `
    --include-package=darkdetect `
    --include-package=PIL `
    --include-package=psutil `
    --include-package=frida `
    --include-package=cryptography `
    --include-package=wuwa_dx12_launcher `
    --output-dir=$buildDir `
    --output-filename=WuWaLauncher.exe `
    --assume-yes-for-downloads `
    --jobs=2 `
    --low-memory `
    run.py
if ($LASTEXITCODE -ne 0) { throw "Nuitka build failed" }

$distRoot = Join-Path $Root $Output
if (Test-Path $distRoot) { Remove-Item -Recurse -Force $distRoot }
New-Item -ItemType Directory -Path $distRoot | Out-Null
$built = Join-Path $buildDir "run.dist"
if (-not (Test-Path $built)) { $built = Join-Path $buildDir "WuWaLauncher.dist" }
Copy-Item -Recurse -Force (Join-Path $built "*") $distRoot
Copy-Item -Recurse -Force (Join-Path $Root ".build\payload") (Join-Path $distRoot "payload")
if (Test-Path (Join-Path $Root "assets\app.ico")) {
    New-Item -ItemType Directory -Path (Join-Path $distRoot "assets") -Force | Out-Null
    Copy-Item -Force (Join-Path $Root "assets\app.ico") (Join-Path $distRoot "assets\app.ico")
}
Copy-Item -Force (Join-Path $Root "README-PORTABLE.txt") $distRoot

Write-Host "==> Done: $distRoot" -ForegroundColor Green
Write-Host "Zip this folder and ship it. data/ is created on first run." -ForegroundColor Green

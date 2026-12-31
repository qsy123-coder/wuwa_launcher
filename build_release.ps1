param(
    [string]$XxmiRoot = "F:\XXMI",
    [string]$Win64 = "F:\Wuthering Waves\Wuthering Waves Game\Client\Binaries\Win64",
    # 同一天用同一个版本号重打包时，用 -Stamp 20261208b 之类区分，
    # 否则会覆盖已经发出去的那个 zip。
    [string]$Stamp = "",
    [string]$OvertonePayload = "",
    [string]$TimbreDir = "",
    [string]$Dlss5NrDir = "",
    [switch]$SkipAdminBuild,
    [switch]$SkipStandardBuild,
    [switch]$SkipZip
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

$Version = (Select-String -Path (Join-Path $Root "pyproject.toml") -Pattern '^version\s*=\s*"(.+)"').Matches[0].Groups[1].Value
if (-not $Stamp) { $Stamp = Get-Date -Format "yyyyMMdd" }
$Portable = Join-Path $Root "dist\WuWaLauncher"
$StandardDir = Join-Path $Root ".build\nuitka-standard"

Write-Host "==> Release v$Version ($Stamp)" -ForegroundColor Cyan

if (-not $SkipAdminBuild) {
    Write-Host "==> Building admin WuWaLauncher.exe + payload" -ForegroundColor Cyan
    $portableArgs = @(
        "-NoProfile", "-ExecutionPolicy", "Bypass",
        "-File", (Join-Path $Root "build_portable.ps1"),
        "-XxmiRoot", $XxmiRoot, "-Win64", $Win64
    )
    # Passing an empty string to powershell.exe -File drops the value and
    # fails parameter binding; only forward the optional paths when set.
    if ($OvertonePayload) { $portableArgs += @("-OvertonePayload", $OvertonePayload) }
    if ($TimbreDir) { $portableArgs += @("-TimbreDir", $TimbreDir) }
    if ($Dlss5NrDir) { $portableArgs += @("-Dlss5NrDir", $Dlss5NrDir) }
    & powershell.exe @portableArgs
    if ($LASTEXITCODE -ne 0) { throw "admin portable build failed" }
}

if (-not $SkipStandardBuild) {
    Write-Host "==> Building WuWaLauncher-Standard.exe" -ForegroundColor Cyan
    if (Test-Path $StandardDir) { Remove-Item -Recurse -Force $StandardDir }
    & $Python -m nuitka `
        --standalone `
        --enable-plugin=tk-inter `
        --windows-console-mode=disable `
        "--windows-icon-from-ico=$Root\assets\app.ico" `
        --include-package=customtkinter `
        --include-package=darkdetect `
        --include-package=PIL `
        --include-package=psutil `
    --include-package=frida `
        --include-package=cryptography `
        --include-package=wuwa_dx12_launcher `
        --output-dir=$StandardDir `
        --output-filename=WuWaLauncher-Standard.exe `
        --assume-yes-for-downloads `
        --jobs=2 `
        --low-memory `
        run.py
    if ($LASTEXITCODE -ne 0) { throw "standard build failed" }
    $standardExe = Join-Path $StandardDir "run.dist\WuWaLauncher-Standard.exe"
    if (-not (Test-Path $standardExe)) { throw "standard exe not found: $standardExe" }
    # Ship the complete standalone tree, not just the exe: a lone Standard exe
    # in a folder missing _tkinter.pyd / tcl data fails silently.
    Copy-Item -Recurse -Force (Join-Path $StandardDir "run.dist\*") $Portable
}
if (Test-Path (Join-Path $Root "assets\app.ico")) {
    New-Item -ItemType Directory -Path (Join-Path $Portable "assets") -Force | Out-Null
    Copy-Item -Force (Join-Path $Root "assets\app.ico") (Join-Path $Portable "assets\app.ico")
}

if (-not (Test-Path (Join-Path $Portable "WuWaLauncher.exe"))) {
    throw "missing WuWaLauncher.exe in $Portable"
}
if (-not (Test-Path (Join-Path $Portable "WuWaLauncher-Standard.exe"))) {
    throw "missing WuWaLauncher-Standard.exe in $Portable"
}
if (-not (Test-Path (Join-Path $Portable "payload\XXMI"))) {
    throw "missing payload\XXMI in $Portable"
}

Write-Host "==> Cleaning release tree" -ForegroundColor Cyan
$data = Join-Path $Portable "data"
if (Test-Path $data) { Remove-Item -Recurse -Force $data }
Get-ChildItem $Portable -File -ErrorAction SilentlyContinue |
    Where-Object { $_.Name -match 'CloudTestReport|fresh-machine-report|e2e-.*\.log' } |
    Remove-Item -Force

Copy-Item -Force (Join-Path $Root "使用说明.txt") $Portable
Copy-Item -Force (Join-Path $Root "LICENSE") $Portable
Copy-Item -Force (Join-Path $Root "THIRD-PARTY-NOTICES.md") $Portable
Copy-Item -Force (Join-Path $Root "README-PORTABLE.txt") $Portable
Copy-Item -Force (Join-Path $Root "docs\release-notes-$Version.md") (Join-Path $Portable "RELEASE-NOTES.md")

if ($SkipZip) {
    Write-Host "Release tree ready: $Portable" -ForegroundColor Green
    exit 0
}

$zip = Join-Path $Root "dist\WuWaLauncher-portable-$Version-$Stamp.zip"
if (Test-Path $zip) { Remove-Item $zip -Force }
Write-Host "==> Compressing $zip" -ForegroundColor Cyan
# Python writes UTF-8 names; Compress-Archive mangles 使用说明.txt on non-UTF locales.
& $Python (Join-Path $Root "tools\zip_release.py") $Portable $zip
if ($LASTEXITCODE -ne 0) { throw "zip_release.py failed" }

$hash = (Get-FileHash $zip -Algorithm SHA256).Hash.ToLower()
$exeHash = (Get-FileHash (Join-Path $Portable "WuWaLauncher-Standard.exe") -Algorithm SHA256).Hash.ToLower()
$sums = Join-Path $Root "dist\SHA256SUMS-$Version.txt"
@(
    "$hash  $(Split-Path -Leaf $zip)",
    "$exeHash  WuWaLauncher/WuWaLauncher-Standard.exe"
) | Set-Content -Path $sums -Encoding ASCII

Write-Host ""
Write-Host "Release: $zip" -ForegroundColor Green
Write-Host "Size:    $((Get-Item $zip).Length) bytes" -ForegroundColor Green
Write-Host "SHA256:  $hash" -ForegroundColor Green
Write-Host "Sums:    $sums" -ForegroundColor Green

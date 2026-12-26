param(
    [string]$XxmiRoot = "F:\XXMI",
    [string]$Win64 = "F:\Wuthering Waves\Wuthering Waves Game\Client\Binaries\Win64",
    [string]$Source = "dist\WuWaLauncher",
    [string]$Output = "dist\WuWaLauncher-Overtone",
    [switch]$SkipAppBuild,
    [switch]$SkipZip
)

$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $MyInvocation.MyCommand.Definition
Set-Location $Root

$Version = (Select-String -Path (Join-Path $Root "pyproject.toml") -Pattern '^version\s*=\s*"(.+)"').Matches[0].Groups[1].Value
$Stamp = Get-Date -Format "yyyyMMdd"
$Utf8NoBom = New-Object System.Text.UTF8Encoding($false)

if (-not $SkipAppBuild) {
    Write-Host "==> Building the launcher (portable)" -ForegroundColor Cyan
    & powershell.exe -NoProfile -ExecutionPolicy Bypass -File (Join-Path $Root "build_portable.ps1") `
        -XxmiRoot $XxmiRoot -Win64 $Win64
    if ($LASTEXITCODE -ne 0) { throw "portable build failed" }
}

$src = Join-Path $Root $Source
if (-not (Test-Path (Join-Path $src "WuWaLauncher.exe"))) {
    throw "missing $src\WuWaLauncher.exe (run build_portable.ps1 first)"
}
$overtone = Join-Path $src "payload\overtone"
$timbre = Join-Path $src "payload\timbre"
if (-not (Test-Path (Join-Path $overtone "overtone-dxgi.dll"))) {
    throw "missing payload\overtone in $src"
}
if (-not (Test-Path (Join-Path $timbre "timbre.exe"))) {
    throw "missing payload\timbre in $src"
}

$out = Join-Path $Root $Output
Write-Host "==> Assembling Overtone-only bundle" -ForegroundColor Cyan
if (Test-Path $out) { Remove-Item -Recurse -Force $out }
New-Item -ItemType Directory -Path $out | Out-Null

# Everything except payload/data; the slim payload is written below.
Get-ChildItem $src | Where-Object { $_.Name -notin @("payload", "data") } |
    Copy-Item -Destination $out -Recurse -Force
if (Test-Path (Join-Path $Root "assets\app.ico")) {
    New-Item -ItemType Directory -Path (Join-Path $out "assets") -Force | Out-Null
    Copy-Item -Force (Join-Path $Root "assets\app.ico") (Join-Path $out "assets\app.ico")
}

$payload = Join-Path $out "payload"
New-Item -ItemType Directory -Path $payload | Out-Null
Copy-Item -Recurse -Force $overtone (Join-Path $payload "overtone")
Copy-Item -Recurse -Force $timbre (Join-Path $payload "timbre")
$sevenSource = Join-Path $Root "assets\7z"
if (Test-Path $sevenSource) {
    Copy-Item -Recurse -Force $sevenSource (Join-Path $payload "7z")
}

$marker = [ordered]@{
    schema  = 1
    mode    = "overtone"
    version = $Version
    created = (Get-Date -Format "o")
}
[IO.File]::WriteAllText(
    (Join-Path $payload "overtone-only.json"),
    ($marker | ConvertTo-Json),
    $Utf8NoBom
)

# Subset manifest: the launcher verifies only the files this bundle carries.
$files = @()
Get-ChildItem $payload -Recurse -File | Where-Object { $_.Name -ne "manifest.json" } | ForEach-Object {
    $relative = $_.FullName.Substring($payload.Length + 1).Replace("\", "/")
    $files += [ordered]@{
        path   = $relative
        sha256 = (Get-FileHash $_.FullName -Algorithm SHA256).Hash.ToLower()
        size   = $_.Length
    }
}
$manifest = [ordered]@{
    schema  = 1
    version = ((Get-Date -Format "yyyy.MM.dd.HHmm") + "-overtone")
    created = (Get-Date -Format "s")
    files   = $files
}
[IO.File]::WriteAllText(
    (Join-Path $payload "manifest.json"),
    ($manifest | ConvertTo-Json -Depth 6),
    $Utf8NoBom
)

# Notes written for this variant, then the shared legal/readme files.
$notes = Join-Path $out "使用说明-Overtone.txt"
$lines = @(
    "鸣潮 DX12 Overtone 专用版 v$Version",
    "",
    "这个包只包含 DX12 Overtone 模式（Overtone 运行时 + 描述服务），",
    "不带 XXMI / DX11 / ReShade / DLSS 运行时。",
    "",
    "1. 解压到任意目录（路径建议全英文）。",
    "2. 运行 WuWaLauncher.exe，按提示选择 Wuthering Waves Game 目录。",
    "3. 点「启动 DX12 Overtone」。",
    "",
    "Mod 放在包内 data\XXMI\WWMI\Mods（首次启动后生成），",
    "或把已有 Mod 文件夹复制进去。",
    "",
    "说明：",
    "- 需要 DX11 XXMI 或 DX12 ReShade 时请使用完整便携包。",
    "- Overtone 设置与衣柜语言写在 %APPDATA%\Overtone\settings.ini。",
    "- 自动导入过程不会弹出描述工具的窗口。"
)
[IO.File]::WriteAllText($notes, ($lines -join "`r`n"), $Utf8NoBom)

foreach ($name in @("LICENSE", "THIRD-PARTY-NOTICES.md", "README-PORTABLE.txt", "README.md")) {
    $source = Join-Path $Root $name
    if (Test-Path $source) { Copy-Item -Force $source (Join-Path $out $name) }
}
$release = Join-Path $Root "docs\release-notes-$Version.md"
if (Test-Path $release) { Copy-Item -Force $release (Join-Path $out "RELEASE-NOTES.md") }

if ($SkipZip) {
    Write-Host "Bundle ready: $out" -ForegroundColor Green
    exit 0
}

$zip = Join-Path $Root "dist\WuWaLauncher-Overtone-$Version-$Stamp.zip"
if (Test-Path $zip) { Remove-Item $zip -Force }
Write-Host "==> Compressing $zip" -ForegroundColor Cyan
$Python = $env:WUWA_PYTHON
if (-not $Python) {
    $candidate = Join-Path $env:LOCALAPPDATA "Programs\Python\Python312\python.exe"
    $Python = if (Test-Path $candidate) { $candidate } else { "python" }
}
& $Python (Join-Path $Root "tools\zip_release.py") $out $zip
if ($LASTEXITCODE -ne 0) { throw "zip_release.py failed" }

$hash = (Get-FileHash $zip -Algorithm SHA256).Hash.ToLower()
$sums = Join-Path $Root "dist\SHA256SUMS-$Version-overtone.txt"
@(
    "$hash  $(Split-Path -Leaf $zip)",
    "$((Get-FileHash (Join-Path $out 'WuWaLauncher.exe') -Algorithm SHA256).Hash.ToLower())  WuWaLauncher-Overtone/WuWaLauncher.exe"
) | Set-Content -Path $sums -Encoding ASCII

Write-Host ""
Write-Host "Overtone bundle: $zip" -ForegroundColor Green
Write-Host "Size:    $((Get-Item $zip).Length) bytes" -ForegroundColor Green
Write-Host "SHA256:  $hash" -ForegroundColor Green

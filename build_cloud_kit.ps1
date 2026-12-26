param(
    [string]$XxmiRoot = "F:\XXMI",
    [string]$Win64 = "F:\Wuthering Waves\Wuthering Waves Game\Client\Binaries\Win64",
    [switch]$SkipAdminBuild,
    [switch]$SkipStandardBuild
)

$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $MyInvocation.MyCommand.Definition
Set-Location $Root
$env:PYTHONPATH = Join-Path $Root "src"

if (-not $SkipAdminBuild) {
    & powershell.exe -NoProfile -ExecutionPolicy Bypass -File (Join-Path $Root "build_portable.ps1") `
        -XxmiRoot $XxmiRoot -Win64 $Win64
    if ($LASTEXITCODE -ne 0) { throw "admin portable build failed" }
}

$Portable = Join-Path $Root "dist\WuWaLauncher"
$StandardExe = Join-Path $Portable "WuWaLauncher-Standard.exe"
if (-not $SkipStandardBuild) {
    $standardDir = Join-Path $Root ".build\nuitka-standard"
    if (Test-Path $standardDir) { Remove-Item -Recurse -Force $standardDir }
    python -m nuitka `
        --standalone `
        --enable-plugin=tk-inter `
        --windows-console-mode=disable `
        "--windows-icon-from-ico=$Root\assets\app.ico" `
        --include-package=customtkinter `
        --include-package=darkdetect `
        --include-package=PIL `
        --include-package=psutil `
        --include-package=cryptography `
        --include-package=wuwa_dx12_launcher `
        --output-dir=$standardDir `
        --output-filename=WuWaLauncher-Standard.exe `
        --assume-yes-for-downloads `
        run.py
    if ($LASTEXITCODE -ne 0) { throw "standard-user build failed" }
    $built = Join-Path $standardDir "run.dist\WuWaLauncher-Standard.exe"
    if (-not (Test-Path $built)) { throw "standard exe not found: $built" }
    # Copy the whole standalone tree, not just the exe: a Standard exe alone in a
    # folder missing _tkinter.pyd / tcl data fails to start with no visible error.
    if (Test-Path $Portable) {
        Copy-Item -Recurse -Force (Join-Path $standardDir "run.dist\*") $Portable
    }
    Copy-Item -Force $built $StandardExe
}
if (Test-Path (Join-Path $Root "assets\app.ico")) {
    New-Item -ItemType Directory -Path (Join-Path $Portable "assets") -Force | Out-Null
    Copy-Item -Force (Join-Path $Root "assets\app.ico") (Join-Path $Portable "assets\app.ico")
}

$Kit = Join-Path $Root "dist\WuWaCloudTestKit"
if (Test-Path $Kit) { Remove-Item -Recurse -Force $Kit }
New-Item -ItemType Directory -Path $Kit | Out-Null
Copy-Item -Recurse -Force $Portable (Join-Path $Kit "WuWaLauncher")
# Never ship test data.
$data = Join-Path $Kit "WuWaLauncher\data"
if (Test-Path $data) { Remove-Item -Recurse -Force $data }
Get-ChildItem (Join-Path $Kit "WuWaLauncher") -File -ErrorAction SilentlyContinue |
    Where-Object { $_.Name -match 'report|test-.*\.json|CloudTestReport' } |
    Remove-Item -Force
New-Item -ItemType Directory -Path (Join-Path $Kit "tools") | Out-Null
Copy-Item -Force (Join-Path $Root "tools\cloud_test_standard.ps1") (Join-Path $Kit "tools")
Copy-Item -Force (Join-Path $Root "tools\fresh_machine_test.ps1") (Join-Path $Kit "tools")

$standardBat = @'
@echo off
setlocal
cd /d "%~dp0"
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0tools\cloud_test_standard.ps1" -PortableDir "%~dp0WuWaLauncher"
echo.
pause
endlocal
'@
$adminBat = @'
@echo off
setlocal
cd /d "%~dp0"
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0tools\fresh_machine_test.ps1" -PortableDir "%~dp0WuWaLauncher" -ResetData
echo.
pause
endlocal
'@
$diagBat = @'
@echo off
setlocal
cd /d "%~dp0"
for /f %%I in ('powershell -NoProfile -Command "Get-Date -Format yyyyMMdd-HHmmss"') do set "STAMP=%%I"
set "OUT=%~dp0diag-%STAMP%"
mkdir "%OUT%" >nul 2>nul

set "EXE=WuWaLauncher\WuWaLauncher-Standard.exe"
if not exist "%EXE%" set "EXE=WuWaLauncher\WuWaLauncher.exe"

rem Even if the exe cannot start at all, the command lines below still record
rem the exit code, and the log folders are copied unconditionally.
"%EXE%" --diagnose > "%OUT%\diagnose.out.txt" 2>&1
set "RC=%ERRORLEVEL%"
"%EXE%" --logs > "%OUT%\logs.out.txt" 2>&1
echo exit=%RC% > "%OUT%\exit.txt"

if exist "WuWaLauncher\data\logs" xcopy /E /I /Y "WuWaLauncher\data\logs" "%OUT%\data-logs" >nul 2>nul
if exist "%TEMP%\WuWaLauncher-logs" xcopy /E /I /Y "%TEMP%\WuWaLauncher-logs" "%OUT%\temp-logs" >nul 2>nul
if exist "%APPDATA%\WuWaDX12Launcher\logs" xcopy /E /I /Y "%APPDATA%\WuWaDX12Launcher\logs" "%OUT%\appdata-logs" >nul 2>nul
if exist "WuWaLauncher\data\logs\last-diagnostics.txt" copy /Y "WuWaLauncher\data\logs\last-diagnostics.txt" "%OUT%" >nul 2>nul

echo.
echo Diagnostics collected into: %OUT%
dir /b "%OUT%"
echo.
pause
endlocal
'@

$logsBat = @'
@echo off
setlocal
cd /d "%~dp0"
echo ==== startup.log / crash / last-run ====
if exist "WuWaLauncher\data\logs" dir /b "WuWaLauncher\data\logs"
if exist "%TEMP%\WuWaLauncher-logs" dir /b "%TEMP%\WuWaLauncher-logs"
if exist "%APPDATA%\WuWaDX12Launcher\logs" dir /b "%APPDATA%\WuWaDX12Launcher\logs"
echo.
if exist "WuWaLauncher\data\logs\startup.log" type "WuWaLauncher\data\logs\startup.log"
if exist "WuWaLauncher\data\logs\launcher.log" type "WuWaLauncher\data\logs\launcher.log"
if exist "%TEMP%\WuWaLauncher-logs\startup.log" type "%TEMP%\WuWaLauncher-logs\startup.log"
echo.
pause
endlocal
'@
$utf8 = New-Object System.Text.UTF8Encoding($false)
[IO.File]::WriteAllText((Join-Path $Kit "RUN_TEST_STANDARD.bat"), $standardBat.Replace("`r`n", "`n").Replace("`n", "`r`n"), $utf8)
[IO.File]::WriteAllText((Join-Path $Kit "RUN_TEST_ADMIN.bat"), $adminBat.Replace("`r`n", "`n").Replace("`n", "`r`n"), $utf8)
[IO.File]::WriteAllText((Join-Path $Kit "DIAGNOSE.bat"), $diagBat.Replace("`r`n", "`n").Replace("`n", "`r`n"), $utf8)
[IO.File]::WriteAllText((Join-Path $Kit "SHOW_LOGS.bat"), $logsBat.Replace("`r`n", "`n").Replace("`n", "`r`n"), $utf8)

$readmeLines = @(
    "鸣潮 Mod 一键启动器 - 云电脑测试包",
    "",
    "目录：",
    "  WuWaLauncher\WuWaLauncher.exe            管理员版",
    "  WuWaLauncher\WuWaLauncher-Standard.exe   标准用户版",
    "  RUN_TEST_STANDARD.bat                    先跑这个（不需要管理员）",
    "  RUN_TEST_ADMIN.bat                       有管理员时跑完整启动测试",
    "  DIAGNOSE.bat                             收集诊断（即使 exe 完全起不来也会收集日志）",
    "  SHOW_LOGS.bat                            直接显示 startup.log / crash 记录",
    "",
    "步骤：",
    "1. 把整个文件夹解压到 C:\Users\Public\WuWaTest（不要放桌面，云电脑可能重置）。",
    "2. 先双击 RUN_TEST_STANDARD.bat。",
    "3. 把生成的 CloudTestReport-*.zip 发回。",
    "4. 如果有管理员权限，再双击 RUN_TEST_ADMIN.bat，把 fresh-machine-report.json 发回。",
    "5. 如果闪退/卡住/没窗口，双击 DIAGNOSE.bat，把生成的 diag-* 整个文件夹发回。",
    "   起不来时先看 SHOW_LOGS.bat 里的 startup.log 和 crash-*.txt。",
    "",
    "不要删除 payload 目录；不要只解压 exe。首次准备约需 700MB 空间。"
)
[IO.File]::WriteAllText((Join-Path $Kit "README-CLOUDTEST.txt"), ($readmeLines -join "`r`n"), $utf8)

$zip = Join-Path $Root "dist\WuWaCloudTestKit-2026.11.22.zip"
if (Test-Path $zip) { Remove-Item $zip -Force }
Compress-Archive -Path (Join-Path $Kit "*") -DestinationPath $zip -CompressionLevel Fastest -Force
Write-Host "Kit: $Kit" -ForegroundColor Green
Write-Host "Zip: $zip" -ForegroundColor Green

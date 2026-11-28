param(
    [string]$PortableDir = "",
    [switch]$TryLaunch
)

$ErrorActionPreference = "Continue"

$KitRoot = Split-Path -Parent $PSScriptRoot
if (-not $PortableDir) { $PortableDir = Join-Path $KitRoot "WuWaLauncher" }
$PortableDir = (Resolve-Path $PortableDir).Path
$StandardExe = Join-Path $PortableDir "WuWaLauncher-Standard.exe"
$AdminExe = Join-Path $PortableDir "WuWaLauncher.exe"
$Exe = if (Test-Path $StandardExe) { $StandardExe } else { $AdminExe }
$Data = Join-Path $PortableDir "data"
$ReportPath = Join-Path $PortableDir "CloudTestReport.json"
$Stamp = Get-Date -Format "yyyyMMdd-HHmmss"
$Work = Join-Path $env:TEMP "wuwa-cloud-$Stamp"
New-Item -ItemType Directory -Path $Work -Force | Out-Null

$Report = [ordered]@{
    started = (Get-Date).ToString("s")
    computer = $env:COMPUTERNAME
    user = [Environment]::UserName
    kit_root = $KitRoot
    portable_dir = $PortableDir
    exe = $Exe
    standard_exe = (Test-Path $StandardExe)
    is_admin = $false
    steps = @()
    checks = [ordered]@{}
    ok = $false
}

function Add-Step($name, $status, $detail = "") {
    $script:Report.steps += [ordered]@{
        name = $name
        status = $status
        detail = $detail
        at = (Get-Date).ToString("s")
    }
    Write-Host ("[{0}] {1}" -f $status, $name)
}

function Stop-Game {
    foreach ($name in @("Wuthering Waves.exe", "Client-Win64-Shipping.exe", "XXMI Launcher.exe")) {
        & cmd.exe /c "taskkill /F /IM `"$name`" /T >nul 2>&1" | Out-Null
    }
    Start-Sleep -Seconds 2
}

function Get-JsonBlock([string]$text) {
    if (-not $text) { return $null }
    $start = $text.IndexOf("{")
    $end = $text.LastIndexOf("}")
    if ($start -lt 0 -or $end -le $start) { return $null }
    try { return $text.Substring($start, $end - $start + 1) | ConvertFrom-Json } catch { return $null }
}

function Read-JsonFile([string]$path) {
    if (-not (Test-Path $path)) { return $null }
    return Get-Content $path -Raw -Encoding UTF8 | ConvertFrom-Json
}

function Invoke-Exe([string[]]$arguments, [string]$name) {
    $stdout = Join-Path $Work "$name.out.txt"
    $stderr = Join-Path $Work "$name.err.txt"
    $process = Start-Process -FilePath $Exe -ArgumentList $arguments `
        -WorkingDirectory $PortableDir -RedirectStandardOutput $stdout `
        -RedirectStandardError $stderr -PassThru -Wait
    $text = ""
    if (Test-Path $stdout) { $text += Get-Content $stdout -Raw -Encoding UTF8 }
    if (Test-Path $stderr) { $text += Get-Content $stderr -Raw -Encoding UTF8 }
    Add-Step $name "exit=$($process.ExitCode)" $text.Trim()
    return [ordered]@{ exit = $process.ExitCode; text = $text; json = (Get-JsonBlock $text) }
}

try {
    $adminText = (& whoami.exe /groups 2>$null) -join "`n"
    $Report.is_admin = $adminText -match "S-1-5-32-544"
    $Report.checks.os = (Get-CimInstance Win32_OperatingSystem | Select-Object Caption, Version, BuildNumber)
    $Report.checks.computer_system = (Get-CimInstance Win32_ComputerSystem | Select-Object Manufacturer, Model, TotalPhysicalMemory)
    $Report.checks.gpu = @(Get-CimInstance Win32_VideoController | Select-Object Name, DriverVersion, AdapterRAM)
    $Report.checks.logical_disks = @(Get-CimInstance Win32_LogicalDisk | Select-Object DeviceID, Size, FreeSpace, DriveType)
    $Report.checks.current_directory = (Get-Location).Path
    $Report.checks.portable_writable = $false
    try {
        $probe = Join-Path $PortableDir ".write-test"
        Set-Content -Path $probe -Value "ok" -Encoding ASCII
        Remove-Item $probe -Force
        $Report.checks.portable_writable = $true
    } catch { }

    Stop-Game
    $check = Invoke-Exe @("--portable-check") "portable-check"
    $Report.checks.portable_check = $check.json
    if ($check.exit -ne 0) { Add-Step "portable-check" "WARN" "non-zero exit" }

    $bootstrapArgs = @("--bootstrap")
    $bootstrap = Invoke-Exe $bootstrapArgs "bootstrap"
    $Report.checks.bootstrap = $bootstrap.json
    $config = Read-JsonFile (Join-Path $Data "config.json")
    $Report.checks.config = $config
    if ($bootstrap.exit -eq 0 -and $config) {
        $Report.checks.bootstrapped = [bool]$config.bootstrapped
        $Report.checks.xxmi = $config.xxmi_exe
        $Report.checks.wwmi = $config.wwmi_dir
        $Report.checks.game = $config.game_root
        $xxmiConfigPath = Join-Path (Split-Path -Parent (Split-Path -Parent (Split-Path -Parent $config.xxmi_exe))) "XXMI Launcher Config.json"
        $xxmiConfig = Read-JsonFile $xxmiConfigPath
        if ($xxmiConfig) {
            $importer = $xxmiConfig.Importers.WWMI.Importer
            $Report.checks.extra_libraries = [string]$importer.extra_libraries
            $Report.checks.extra_libraries_signature = [string]$importer.extra_libraries_signature
            $Report.checks.extra_libraries_has_duplicate_d3d11 = [bool]([string]$importer.extra_libraries -match '(?im)WWMI[\\/]d3d11\.dll\s*$')
        }
    }

    # File-switch test: no game launch, no admin required.
    foreach ($mode in @("dx11", "dx12", "dx11")) {
        $switch = Invoke-Exe @("--switch", $mode, "--no-launch", "--no-admin") "switch-$mode"
        $Report.checks["switch_$mode"] = $switch.json
        if ($switch.exit -ne 0) { $Report.ok = $false }
    }

    $diag = Invoke-Exe @("--diagnose") "diagnose"
    if ($diag.json -and $diag.json.diagnostics) {
        $Report.checks.diagnostics = $diag.json.diagnostics
        if (Test-Path $diag.json.diagnostics) {
            Copy-Item $diag.json.diagnostics (Join-Path $Work "diagnostics.zip") -Force
        }
    }

    if ($TryLaunch -and $Report.is_admin) {
        $launch = Invoke-Exe @("--switch", "dx11") "launch-dx11"
        $Report.checks.launch_dx11 = $launch.json
        Stop-Game
    }

    if ($Report.checks.bootstrapped -and -not $Report.checks.extra_libraries_has_duplicate_d3d11) {
        $Report.ok = $true
    }
}
catch {
    Add-Step "failure" "FAIL" $_.Exception.Message
    $Report.error = $_.Exception.Message
    $Report.ok = $false
}
finally {
    Stop-Game
    $Report.finished = (Get-Date).ToString("s")
    $Report | ConvertTo-Json -Depth 12 | Set-Content -Path $ReportPath -Encoding UTF8
    Copy-Item $ReportPath (Join-Path $Work "CloudTestReport.json") -Force -ErrorAction SilentlyContinue
    $zip = Join-Path $PortableDir ("CloudTestReport-{0}-{1}.zip" -f $env:COMPUTERNAME, $Stamp)
    if (Test-Path $zip) { Remove-Item $zip -Force }
    Compress-Archive -Path (Join-Path $Work "*") -DestinationPath $zip -Force
    Write-Host ""
    Write-Host "REPORT: $ReportPath"
    Write-Host "ZIP: $zip"
    Write-Host "请把 ZIP 发回。"
}

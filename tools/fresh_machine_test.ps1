param(
    [string]$PortableDir = "",
    [string]$GameRoot = "",
    [switch]$SkipLaunch,
    [switch]$SkipDX12,
    [switch]$RequireBundled,
    [switch]$ResetData,
    [int]$TimeoutSeconds = 180
)

$ErrorActionPreference = "Stop"

function Test-Admin {
    $identity = [Security.Principal.WindowsIdentity]::GetCurrent()
    $principal = New-Object Security.Principal.WindowsPrincipal($identity)
    return $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
}

if (-not (Test-Admin)) {
    $elevatedArgs = @(
        "-NoProfile",
        "-ExecutionPolicy", "Bypass",
        "-File", "`"$PSCommandPath`""
    )
    if ($PortableDir) { $elevatedArgs += @("-PortableDir", "`"$PortableDir`"") }
    if ($GameRoot) { $elevatedArgs += @("-GameRoot", "`"$GameRoot`"") }
    if ($SkipLaunch) { $elevatedArgs += "-SkipLaunch" }
    if ($SkipDX12) { $elevatedArgs += "-SkipDX12" }
    if ($RequireBundled) { $elevatedArgs += "-RequireBundled" }
    if ($ResetData) { $elevatedArgs += "-ResetData" }
    $elevatedArgs += @("-TimeoutSeconds", "$TimeoutSeconds")
    Start-Process -FilePath "powershell.exe" -Verb RunAs -ArgumentList $elevatedArgs
    exit 0
}

if (-not $PortableDir) {
    $PortableDir = Join-Path (Split-Path -Parent $PSScriptRoot) "dist\WuWaLauncher"
}
$PortableDir = (Resolve-Path $PortableDir).Path
$Exe = Join-Path $PortableDir "WuWaLauncher.exe"
$Payload = Join-Path $PortableDir "payload"
$Data = Join-Path $PortableDir "data"
if (-not (Test-Path $Exe)) { throw "WuWaLauncher.exe not found: $Exe" }
if (-not (Test-Path $Payload)) { throw "payload not found: $Payload" }

$Report = [ordered]@{
    started = (Get-Date).ToString("s")
    computer = $env:COMPUTERNAME
    user = [Environment]::UserName
    portable_dir = $PortableDir
    exe = $Exe
    reset_data = [bool]$ResetData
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
    Write-Host ("[{0}] {1} {2}" -f $status, $name, $detail)
}

function Stop-GameProcesses {
    foreach ($name in @("Wuthering Waves.exe", "Client-Win64-Shipping.exe", "XXMI Launcher.exe")) {
        & cmd.exe /c "taskkill /F /IM `"$name`" /T >nul 2>&1" | Out-Null
    }
    Start-Sleep -Seconds 3
}

function Get-JsonBlock([string]$text) {
    if (-not $text) { return $null }
    $start = $text.IndexOf("{")
    $end = $text.LastIndexOf("}")
    if ($start -lt 0 -or $end -le $start) { return $null }
    try { return $text.Substring($start, $end - $start + 1) | ConvertFrom-Json } catch { return $null }
}

function Invoke-Launcher([string[]]$arguments, [string]$name) {
    $stdout = Join-Path $env:TEMP "wuwa-$name-out.txt"
    $stderr = Join-Path $env:TEMP "wuwa-$name-err.txt"
    Remove-Item $stdout, $stderr -ErrorAction SilentlyContinue
    $process = Start-Process -FilePath $Exe -ArgumentList $arguments `
        -WorkingDirectory $PortableDir -RedirectStandardOutput $stdout `
        -RedirectStandardError $stderr -PassThru -Wait
    $text = ""
    if (Test-Path $stdout) { $text = Get-Content $stdout -Raw -Encoding UTF8 }
    $errorText = ""
    if (Test-Path $stderr) { $errorText = Get-Content $stderr -Raw -Encoding UTF8 }
    $json = Get-JsonBlock $text
    Add-Step $name "exit=$($process.ExitCode)" ($text + $errorText).Trim()
    return [ordered]@{ exit = $process.ExitCode; text = $text + $errorText; json = $json }
}

function Read-JsonFile([string]$path) {
    if (-not (Test-Path $path)) { return $null }
    return Get-Content $path -Raw -Encoding UTF8 | ConvertFrom-Json
}

function Assert-True($condition, [string]$message) {
    if (-not $condition) { throw $message }
}

try {
    Stop-GameProcesses
    if ($ResetData -and (Test-Path $Data)) {
        Remove-Item $Data -Recurse -Force
        Add-Step "reset data" "ok" $Data
    }

    $manifest = Read-JsonFile (Join-Path $Payload "manifest.json")
    Assert-True ($null -ne $manifest) "payload/manifest.json missing or invalid"
    $Report.checks.payload_version = [string]$manifest.version
    $Report.checks.payload_file_count = @($manifest.files).Count

    $reportPath = Join-Path $PortableDir "fresh-machine-report.json"
    if (Test-Path $reportPath) { Remove-Item $reportPath -Force }

    $bootstrapArgs = @("--bootstrap")
    if ($GameRoot) { $bootstrapArgs += @("--game-root", $GameRoot) }
    $bootstrap = Invoke-Launcher $bootstrapArgs "bootstrap"
    Assert-True ($bootstrap.exit -eq 0) "bootstrap failed with exit $($bootstrap.exit)"
    Assert-True ($null -ne $bootstrap.json) "bootstrap did not emit JSON"
    $Report.checks.bootstrap = $bootstrap.json

    $config = Read-JsonFile (Join-Path $Data "config.json")
    Assert-True ($null -ne $config) "data/config.json missing"
    Assert-True ([bool]$config.bootstrapped) "config.bootstrapped is false"
    Assert-True ($config.game_root) "config.game_root is empty"
    Assert-True ($config.wwmi_dir) "config.wwmi_dir is empty"
    $Report.checks.config = [ordered]@{
        game_root = $config.game_root
        wwmi_dir = $config.wwmi_dir
        xxmi_exe = $config.xxmi_exe
        mode = $config.mode
        bootstrapped = $config.bootstrapped
        portable = $config.portable
    }
    Assert-True ($config.mode -eq "dx11") "default mode is not dx11: $($config.mode)"
    Assert-True (Test-Path (Join-Path $config.wwmi_dir "d3dx.ini")) "WWMI d3dx.ini missing: $($config.wwmi_dir)"

    $xxmiBin = Split-Path -Parent $config.xxmi_exe
    if ((Split-Path -Leaf $xxmiBin) -eq "Bin" -and (Split-Path -Leaf (Split-Path -Parent $xxmiBin)) -eq "Resources") {
        $xxmiRoot = Split-Path -Parent (Split-Path -Parent $xxmiBin)
    } else {
        $xxmiRoot = $xxmiBin
    }
    $xxmiConfigPath = Join-Path $xxmiRoot "XXMI Launcher Config.json"
    $xxmiConfig = Read-JsonFile $xxmiConfigPath
    Assert-True ($null -ne $xxmiConfig) "XXMI Launcher Config.json missing"
    $importer = $xxmiConfig.Importers.WWMI.Importer
    $extra = [string]$importer.extra_libraries
    $extraLines = @($extra -split "`r?`n" | Where-Object { $_.Trim() })
    $duplicateD3d11 = @($extraLines | Where-Object { $_ -match '(?i)[\\/]WWMI[\\/]d3d11\.dll$' })
    Assert-True ($duplicateD3d11.Count -eq 0) "XXMI extra_libraries still contains WWMI\d3d11.dll"
    $Report.checks.xxmi = [ordered]@{
        root = $xxmiRoot
        extra_libraries = $extra
        extra_libraries_signature = [string]$importer.extra_libraries_signature
        user_signature = [string]$xxmiConfig.Security.user_signature
    }
    $security = Join-Path $xxmiRoot "Resources\Security"
    $Report.checks.private_key_exists = Test-Path (Join-Path $security "private_key.der")
    $Report.checks.public_key_exists = Test-Path (Join-Path $security "public_key.der")
    Assert-True ($Report.checks.public_key_exists) "XXMI public_key.der missing"

    if ($RequireBundled) {
        Assert-True ($bootstrap.json.bundled_xxmi -eq $true) "expected bundled XXMI, got existing install"
        Assert-True (Test-Path (Join-Path $Data "XXMI\WWMI\d3dx.ini")) "bundled data\XXMI missing"
    }

    $modsDir = Join-Path $config.wwmi_dir "Mods"
    $modsCount = @(Get-ChildItem $modsDir -Recurse -Filter *.ini -ErrorAction SilentlyContinue |
        Where-Object { $_.DirectoryName -ne $modsDir }).Count
    $Report.checks.mods_count = $modsCount
    Add-Step "mods" "ok" "$modsCount ini-bearing entries"

    if ($SkipLaunch) {
        $Report.checks.skipped_launch = $true
        $Report.ok = $true
        return
    }

    $dx11 = Invoke-Launcher @("--switch", "dx11") "dx11"
    Assert-True ($dx11.exit -eq 0) "DX11 launch failed: $($dx11.text)"
    Assert-True ($null -ne $dx11.json) "DX11 did not emit JSON"
    $dx11Modules = @($dx11.json.result.modules)
    $main = @($dx11Modules | Where-Object { $_ -match '(?i)XXMI[\\/]WWMI[\\/]d3d11\.dll$' })
    $reshade = @($dx11Modules | Where-Object { $_ -match '(?i)reshade[\\/]d3d12\.dll$' })
    Assert-True ($main.Count -ge 1) "DX11 main d3d11.dll not loaded"
    Assert-True ($reshade.Count -ge 1) "DX11 ReShade d3d12.dll not loaded"
    Assert-True ([string]$dx11.json.result.log_tail -match "RenoDX DLSS") "RenoDX marker missing from DX11 log tail"
    $Report.checks.dx11 = [ordered]@{
        mode = $dx11.json.result.mode
        pid = $dx11.json.result.pid
        main_dll = $main
        reshade_dll = $reshade
        frame_modules = @($dx11.json.result.frame_modules)
    }
    Stop-GameProcesses

    if (-not $SkipDX12) {
        $dx12 = Invoke-Launcher @("--switch", "dx12") "dx12"
        Assert-True ($dx12.exit -eq 0) "DX12 launch failed: $($dx12.text)"
        Assert-True ($null -ne $dx12.json) "DX12 did not emit JSON"
        $tail = [string]$dx12.json.result.log_tail
        Assert-True ($tail -match "wwmi_dx12\.addon64") "DX12 add-on path missing from ReShade.log tail"
        Assert-True ($tail -match 'Registered add-on "wwmi-dx12"') "DX12 add-on registration missing"
        $Report.checks.dx12 = [ordered]@{
            mode = $dx12.json.result.mode
            pid = $dx12.json.result.pid
            addon_registered = $true
        }
        Stop-GameProcesses

        $dx11again = Invoke-Launcher @("--switch", "dx11") "dx11_again"
        Assert-True ($dx11again.exit -eq 0) "DX11 switch-back failed: $($dx11again.text)"
        $againModules = @($dx11again.json.result.modules)
        $againMain = @($againModules | Where-Object { $_ -match '(?i)XXMI[\\/]WWMI[\\/]d3d11\.dll$' })
        $againReshade = @($againModules | Where-Object { $_ -match '(?i)reshade[\\/]d3d12\.dll$' })
        Assert-True ($againMain.Count -ge 1) "DX11 switch-back main d3d11.dll not loaded"
        Assert-True ($againReshade.Count -ge 1) "DX11 switch-back ReShade d3d12.dll not loaded"
        $Report.checks.dx11_again = [ordered]@{
            mode = $dx11again.json.result.mode
            pid = $dx11again.json.result.pid
            main_dll = $againMain
            reshade_dll = $againReshade
        }
        Stop-GameProcesses
    }

    $restore = Invoke-Launcher @("--restore-baseline") "restore"
    Assert-True ($restore.exit -eq 0) "restore-baseline failed: $($restore.text)"
    Assert-True ($null -ne $restore.json -and $restore.json.restored -eq $true) "restore-baseline did not confirm restore"
    $Report.checks.restore = $restore.json
    $Report.ok = $true
}
catch {
    Add-Step "failure" "FAIL" $_.Exception.Message
    $Report.error = $_.Exception.Message
    $Report.ok = $false
}
finally {
    Stop-GameProcesses
    $Report.finished = (Get-Date).ToString("s")
    $reportPath = Join-Path $PortableDir "fresh-machine-report.json"
    $Report | ConvertTo-Json -Depth 12 | Set-Content -Path $reportPath -Encoding UTF8
    Write-Host ""
    Write-Host "Report: $reportPath"
    if ($Report.ok) { exit 0 } else { exit 1 }
}

param(
    [string]$PortableDir = ""
)

$ErrorActionPreference = "Stop"
$KitRoot = Split-Path -Parent $PSScriptRoot
if (-not $PortableDir) { $PortableDir = Join-Path $KitRoot "WuWaLauncher" }
$PortableDir = (Resolve-Path $PortableDir).Path

function Test-Admin {
    $identity = [Security.Principal.WindowsIdentity]::GetCurrent()
    $principal = New-Object Security.Principal.WindowsPrincipal($identity)
    return $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
}

if (-not (Test-Admin)) {
    $elevatedArgs = @("-NoProfile", "-ExecutionPolicy", "Bypass", "-File", "`"$PSCommandPath`"")
    if ($PortableDir) { $elevatedArgs += @("-PortableDir", "`"$PortableDir`"") }
    Start-Process -FilePath "powershell.exe" -Verb RunAs -ArgumentList $elevatedArgs
    exit 0
}

$StandardExe = Join-Path $PortableDir "WuWaLauncher-Standard.exe"
$AdminExe = Join-Path $PortableDir "WuWaLauncher.exe"
$Exe = if (Test-Path $StandardExe) { $StandardExe } else { $AdminExe }
$Data = Join-Path $PortableDir "data"
$Stamp = Get-Date -Format "yyyyMMdd-HHmmss"
$Work = Join-Path $env:TEMP "wuwa-full-$Stamp"
New-Item -ItemType Directory -Path $Work -Force | Out-Null
$ReportPath = Join-Path $PortableDir "FullLaunchReport.json"

$Report = [ordered]@{
    started = (Get-Date).ToString("s")
    computer = $env:COMPUTERNAME
    portable_dir = $PortableDir
    exe = $Exe
    steps = @()
    checks = [ordered]@{}
    ok = $false
}

function Add-Step($name, $status, $detail = "") {
    $script:Report.steps += [ordered]@{ name = $name; status = $status; detail = $detail; at = (Get-Date).ToString("s") }
    Write-Host ("[{0}] {1}" -f $status, $name)
}
function Stop-Game {
    foreach ($name in @("Wuthering Waves.exe", "Client-Win64-Shipping.exe", "XXMI Launcher.exe")) {
        & cmd.exe /c "taskkill /F /IM `"$name`" /T >nul 2>&1" | Out-Null
    }
    Start-Sleep -Seconds 3
}
function Get-JsonBlock([string]$text) {
    if (-not $text) { return $null }
    $start = $text.IndexOf("{"); $end = $text.LastIndexOf("}")
    if ($start -lt 0 -or $end -le $start) { return $null }
    try { return $text.Substring($start, $end - $start + 1) | ConvertFrom-Json } catch { return $null }
}
function Invoke-Exe([string[]]$arguments, [string]$name) {
    $stdout = Join-Path $Work "$name.out.txt"; $stderr = Join-Path $Work "$name.err.txt"
    $p = Start-Process -FilePath $Exe -ArgumentList $arguments -WorkingDirectory $PortableDir `
        -RedirectStandardOutput $stdout -RedirectStandardError $stderr -PassThru -Wait
    $text = ""
    if (Test-Path $stdout) { $text += Get-Content $stdout -Raw -Encoding UTF8 }
    if (Test-Path $stderr) { $text += Get-Content $stderr -Raw -Encoding UTF8 }
    Add-Step $name "exit=$($p.ExitCode)" $text.Trim()
    return [ordered]@{ exit = $p.ExitCode; text = $text; json = (Get-JsonBlock $text) }
}
function Assert-True($condition, [string]$message) {
    if (-not $condition) { throw $message }
}
function Check-Dx11($result, [string]$key) {
    Assert-True ($result.exit -eq 0) "DX11 exit $($result.exit): $($result.text)"
    Assert-True ($null -ne $result.json) "DX11 no JSON"
    $mods = @($result.json.result.modules)
    $main = @($mods | Where-Object { $_ -match '(?i)XXMI[\\/]WWMI[\\/]d3d11\.dll$' })
    $reshade = @($mods | Where-Object { $_ -match '(?i)reshade[\\/]d3d12\.dll$' })
    Assert-True ($main.Count -ge 1) "DX11 main d3d11.dll not loaded"
    Assert-True ($reshade.Count -ge 1) "DX11 ReShade d3d12.dll not loaded"
    $tail = [string]$result.json.result.log_tail
    Assert-True ($tail -match "RenoDX DLSS") "DX11 RenoDX marker missing"
    $Report.checks[$key] = [ordered]@{
        mode = $result.json.result.mode
        pid = $result.json.result.pid
        main_dll = $main
        reshade_dll = $reshade
        renodx = $true
    }
}

try {
    Add-Step "admin" "ok" "elevated"
    Stop-Game
    $dx11 = Invoke-Exe @("--switch", "dx11") "launch-dx11"
    Check-Dx11 $dx11 "dx11"
    Stop-Game

    $dx12 = Invoke-Exe @("--switch", "dx12") "launch-dx12"
    Assert-True ($dx12.exit -eq 0) "DX12 exit $($dx12.exit): $($dx12.text)"
    Assert-True ($null -ne $dx12.json) "DX12 no JSON"
    $tail = [string]$dx12.json.result.log_tail
    Assert-True ($tail -match "wwmi_dx12\.addon64") "DX12 add-on path missing"
    Assert-True ($tail -match 'Registered add-on "wwmi-dx12"') "DX12 add-on registration missing"
    $Report.checks.dx12 = [ordered]@{ mode = $dx12.json.result.mode; pid = $dx12.json.result.pid; addon = $true }
    Stop-Game

    $dx11again = Invoke-Exe @("--switch", "dx11") "launch-dx11-again"
    Check-Dx11 $dx11again "dx11_again"
    Stop-Game

    $restore = Invoke-Exe @("--restore-baseline") "restore-baseline"
    Assert-True ($restore.exit -eq 0) "restore failed: $($restore.text)"
    $Report.checks.restore = $restore.json
    $Report.ok = $true
}
catch {
    Add-Step "failure" "FAIL" $_.Exception.Message
    $Report.error = $_.Exception.Message
    $Report.ok = $false
}
finally {
    Stop-Game
    if (Test-Path (Join-Path $Data "logs\launcher.log")) {
        Copy-Item (Join-Path $Data "logs\launcher.log") (Join-Path $Work "launcher.log") -Force -ErrorAction SilentlyContinue
    }
    if (Test-Path (Join-Path $Data "config.json")) {
        Copy-Item (Join-Path $Data "config.json") (Join-Path $Work "config.json") -Force -ErrorAction SilentlyContinue
    }
    $Report.finished = (Get-Date).ToString("s")
    $Report | ConvertTo-Json -Depth 12 | Set-Content -Path $ReportPath -Encoding UTF8
    Copy-Item $ReportPath (Join-Path $Work "FullLaunchReport.json") -Force -ErrorAction SilentlyContinue
    $zip = Join-Path $PortableDir ("FullLaunchReport-{0}-{1}.zip" -f $env:COMPUTERNAME, $Stamp)
    if (Test-Path $zip) { Remove-Item $zip -Force }
    Compress-Archive -Path (Join-Path $Work "*") -DestinationPath $zip -Force
    Write-Host ""
    Write-Host "REPORT: $ReportPath"
    Write-Host "ZIP: $zip"
    if ($Report.ok) { exit 0 } else { exit 1 }
}

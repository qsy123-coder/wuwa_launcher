param(
    [string]$Wwmi = "C:\XXMI\WWMI"
)

$proxyLog = Join-Path $Wwmi "WuWaSwapchainProxy.log"
$migotoLog = Join-Path $Wwmi "d3d11_log.txt"
$ini = Join-Path $Wwmi "d3dx.ini"

Write-Host "== d3dx.ini ==" -ForegroundColor Cyan
if (Test-Path $ini) {
    Select-String -Path $ini -Pattern "dll_initialization_delay|log_level|unbuffered"
}

Write-Host "`n== WuWaSwapchainProxy.dll ==" -ForegroundColor Cyan
$dll = Join-Path $Wwmi "WuWaSwapchainProxy.dll"
if (Test-Path $dll) {
    Get-Item $dll | Select-Object FullName, Length, LastWriteTime | Format-List
} else {
    Write-Host "MISSING - coexist was not enabled or the launcher could not copy it" -ForegroundColor Red
}

Write-Host "`n== proxy log ==" -ForegroundColor Cyan
if (Test-Path $proxyLog) {
    Get-Content $proxyLog -Tail 60
} else {
    Write-Host "MISSING - the DLL was never loaded into the game" -ForegroundColor Red
}

Write-Host "`n== 3DMigoto mod loading ==" -ForegroundColor Cyan
if (Test-Path $migotoLog) {
    $mods = Select-String -Path $migotoLog -Pattern "include_recursive=Mods|Processing \".*\.ini\"|Reloading d3dx.ini"
    if ($mods) { $mods | Select-Object -Last 20 } else {
        Write-Host "no include_recursive / Processing lines (mods still not loaded)" -ForegroundColor Yellow
    }
    $quirk = (Select-String -Path $migotoLog -Pattern "Hooking Quirk: Unexpected call back" -AllMatches |
        Measure-Object).Count
    Write-Host "Hooking Quirk lines: $quirk"
} else {
    Write-Host "d3d11_log.txt MISSING" -ForegroundColor Yellow
}

Write-Host "`n== verdict ==" -ForegroundColor Cyan
if (-not (Test-Path $proxyLog)) {
    Write-Host "proxy not loaded: check XXMI extra_libraries and that coexist is on" -ForegroundColor Red
} else {
    $text = Get-Content $proxyLog -Raw
    if ($text -match "hooked=1") { Write-Host "factory vtable patched (3DMigoto detected)" -ForegroundColor Green }
    elseif ($text -match "hooked=0") { Write-Host "factory probe missed 3DMigoto (see slot15 module above)" -ForegroundColor Yellow }
    if ($text -match "wrap: game now holds proxy") { Write-Host "swap chain wrapped" -ForegroundColor Green }
    else { Write-Host "swap chain was not wrapped" -ForegroundColor Red }
    if ($text -match "Present\(") { Write-Host "Present is routed back into 3DMigoto" -ForegroundColor Green }
    if ($text -match "DIFFERENT - per-instance vtables") {
        Write-Host "per-instance factory vtables: the current proxy cannot cover the game factory" -ForegroundColor Red
    }
}

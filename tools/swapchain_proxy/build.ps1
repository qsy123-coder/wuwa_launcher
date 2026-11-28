param(
    [string]$Gxx = ""
)

$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $MyInvocation.MyCommand.Definition
Set-Location $Root

if (-not $Gxx) {
    $cmd = Get-Command g++.exe -ErrorAction SilentlyContinue
    if ($cmd) {
        $Gxx = $cmd.Source
    } else {
        $nuitkaGcc = Join-Path $env:LOCALAPPDATA "Nuitka\Nuitka\Cache\downloads\gcc\x86_64\15.2.0posix-13.0.0-msvcrt-r6\mingw64\bin\g++.exe"
        if (Test-Path $nuitkaGcc) {
            $Gxx = $nuitkaGcc
        } else {
            throw "g++.exe not found. Pass -Gxx <path> or install MinGW-w64."
        }
    }
}

Write-Host "==> Building WuWaSwapchainProxy.dll with $Gxx" -ForegroundColor Cyan
# -static is required: without it the DLL imports libwinpthread-1.dll, which
# the game process cannot resolve, and XXMI reports "注入额外库 ... 失败".
& $Gxx -std=c++17 -O2 -shared -static -static-libgcc -static-libstdc++ `
    -o WuWaSwapchainProxy.dll swapchain_proxy.cpp `
    -ldxgi -ld3d11 -lole32 -ldxguid
if ($LASTEXITCODE -ne 0) { throw "proxy build failed" }

Write-Host "==> Building proxy_test.exe" -ForegroundColor Cyan
& $Gxx -std=c++17 -O2 -static-libgcc -static-libstdc++ -static `
    -o proxy_test.exe test_proxy.cpp `
    -ld3d11 -ldxgi -lole32 -luuid
if ($LASTEXITCODE -ne 0) { throw "test build failed" }

Get-ChildItem WuWaSwapchainProxy.dll, proxy_test.exe |
    Select-Object Name, Length | Format-Table -AutoSize

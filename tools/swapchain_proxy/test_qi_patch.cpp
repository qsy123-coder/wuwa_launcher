// End-to-end check for the HackerSwapChain::QueryInterface patch.
//
// Loads a copy of 3DMigoto's d3d11.dll (so it becomes this process's D3D11
// proxy), loads WuWaSwapchainProxy.dll, creates a real D3D11 swap chain and
// asks for IDXGISwapChain3.  Success: the proxy log shows
// "patched vtable ... slot0", "QI(IDXGISwapChain3) ... -> proxy" and
// "Present ... -> HackerSwapChain", and d3d11_log.txt shows the game path.

#define WIN32_LEAN_AND_MEAN
#include <windows.h>
#include <d3d11.h>
#include <dxgi1_6.h>
#include <cstdio>

static LRESULT CALLBACK WndProc(HWND h, UINT m, WPARAM w, LPARAM l) {
    return DefWindowProcW(h, m, w, l);
}

int main(int argc, char** argv) {
    wchar_t exe[MAX_PATH] = L"";
    GetModuleFileNameW(nullptr, exe, MAX_PATH);
    wchar_t* slash = wcsrchr(exe, L'\\');
    if (slash) *(slash + 1) = 0;

    wchar_t mig_path[MAX_PATH];
    lstrcpyW(mig_path, exe);
    lstrcatW(mig_path, L"d3d11.dll");
    HMODULE mig = LoadLibraryW(mig_path);
    printf("LoadLibrary d3d11.dll -> %p (err %lu)\n", mig, GetLastError());
    if (!mig) return 1;

    wchar_t proxy_path[MAX_PATH];
    lstrcpyW(proxy_path, exe);
    lstrcatW(proxy_path, L"WuWaSwapchainProxy.dll");
    HMODULE proxy = LoadLibraryW(proxy_path);
    printf("LoadLibrary proxy -> %p (err %lu)\n", proxy, GetLastError());
    if (!proxy) return 1;
    Sleep(2500);

    WNDCLASSW wc = {};
    wc.lpfnWndProc = WndProc;
    wc.hInstance = GetModuleHandleW(nullptr);
    wc.lpszClassName = L"QiPatchTestWnd";
    RegisterClassW(&wc);
    HWND hwnd = CreateWindowExW(0, L"QiPatchTestWnd", L"qi test", WS_OVERLAPPEDWINDOW,
                                0, 0, 320, 200, nullptr, nullptr, wc.hInstance, nullptr);

    IDXGIFactory1* f1 = nullptr;
    HRESULT hr = CreateDXGIFactory1(IID_PPV_ARGS(&f1));
    printf("CreateDXGIFactory1 0x%08lx f1=%p\n", hr, f1);
    if (FAILED(hr) || !f1) return 1;
    IDXGIFactory2* f2 = nullptr;
    hr = f1->QueryInterface(IID_PPV_ARGS(&f2));
    printf("QI factory2 0x%08lx f2=%p\n", hr, f2);
    if (FAILED(hr) || !f2) return 1;

    D3D_FEATURE_LEVEL level = D3D_FEATURE_LEVEL_11_0;
    ID3D11Device* dev = nullptr;
    ID3D11DeviceContext* ctx = nullptr;
    hr = D3D11CreateDevice(nullptr, D3D_DRIVER_TYPE_HARDWARE, nullptr, 0, nullptr, 0,
                           D3D11_SDK_VERSION, &dev, &level, &ctx);
    printf("D3D11CreateDevice 0x%08lx dev=%p\n", hr, dev);
    if (FAILED(hr) || !dev) return 1;

    DXGI_SWAP_CHAIN_DESC1 desc = {};
    desc.Width = 320;
    desc.Height = 200;
    desc.Format = DXGI_FORMAT_R8G8B8A8_UNORM;
    desc.SampleDesc.Count = 1;
    desc.BufferUsage = DXGI_USAGE_RENDER_TARGET_OUTPUT;
    desc.BufferCount = 2;
    desc.SwapEffect = DXGI_SWAP_EFFECT_DISCARD;

    IDXGISwapChain1* sc1 = nullptr;
    hr = f2->CreateSwapChainForHwnd(dev, hwnd, &desc, nullptr, nullptr, &sc1);
    printf("CreateSwapChainForHwnd 0x%08lx sc1=%p\n", hr, sc1);
    if (FAILED(hr) || !sc1) return 1;

    IDXGISwapChain3* sc3 = nullptr;
    hr = sc1->QueryInterface(IID_PPV_ARGS(&sc3));
    printf("QI swapchain3 0x%08lx sc3=%p (sc1=%p)\n", hr, sc3, sc1);
    if (SUCCEEDED(hr) && sc3) {
        printf("back buffer index=%u\n", sc3->GetCurrentBackBufferIndex());
        for (int i = 0; i < 3; ++i) {
            hr = sc3->Present(0, 0);
            printf("present %d -> 0x%08lx\n", i, hr);
            Sleep(50);
        }
        sc3->Release();
    }
    sc1->Release();
    ctx->Release();
    dev->Release();
    f2->Release();
    f1->Release();
    printf("done\n");
    return 0;
}

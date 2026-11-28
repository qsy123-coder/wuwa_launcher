// Local smoke test for WuWaSwapchainProxy.dll (no game, no 3DMigoto).
// Loads the proxy, creates a real D3D11 swap chain through the hooked
// factory, queries IDXGISwapChain3 and presents a few frames.  Success is a
// proxy log containing "wrap: game now holds proxy" and "Present(".

#define WIN32_LEAN_AND_MEAN
#include <windows.h>
#include <d3d11.h>
#include <dxgi1_6.h>
#include <cstdio>

#pragma comment(lib, "d3d11.lib")
#pragma comment(lib, "dxgi.lib")

static LRESULT CALLBACK WndProc(HWND h, UINT m, WPARAM w, LPARAM l) {
    return DefWindowProcW(h, m, w, l);
}

int main() {
    WNDCLASSW wc = {};
    wc.lpfnWndProc = WndProc;
    wc.hInstance = GetModuleHandleW(nullptr);
    wc.lpszClassName = L"ProxyTestWnd";
    RegisterClassW(&wc);
    HWND hwnd = CreateWindowExW(0, L"ProxyTestWnd", L"proxy test", WS_OVERLAPPEDWINDOW,
                                0, 0, 320, 200, nullptr, nullptr, wc.hInstance, nullptr);
    if (!hwnd) {
        printf("CreateWindow failed %lu\n", GetLastError());
        return 1;
    }

    HMODULE proxy = LoadLibraryW(L"WuWaSwapchainProxy.dll");
    if (!proxy) {
        printf("LoadLibrary proxy failed %lu\n", GetLastError());
        return 1;
    }
    printf("proxy loaded; waiting for init thread ...\n");
    Sleep(6500);

    IDXGIFactory1* factory1 = nullptr;
    HRESULT hr = CreateDXGIFactory1(IID_PPV_ARGS(&factory1));
    if (FAILED(hr) || !factory1) {
        printf("CreateDXGIFactory1 failed 0x%08lx\n", hr);
        return 1;
    }
    IDXGIFactory2* factory2 = nullptr;
    hr = factory1->QueryInterface(IID_PPV_ARGS(&factory2));
    if (FAILED(hr) || !factory2) {
        printf("QI factory2 failed 0x%08lx\n", hr);
        return 1;
    }

    D3D_FEATURE_LEVEL level = D3D_FEATURE_LEVEL_11_0;
    ID3D11Device* device = nullptr;
    ID3D11DeviceContext* context = nullptr;
    hr = D3D11CreateDevice(nullptr, D3D_DRIVER_TYPE_HARDWARE, nullptr, 0, nullptr, 0,
                           D3D11_SDK_VERSION, &device, &level, &context);
    if (FAILED(hr) || !device) {
        printf("D3D11CreateDevice failed 0x%08lx\n", hr);
        return 1;
    }

    DXGI_SWAP_CHAIN_DESC1 desc = {};
    desc.Width = 320;
    desc.Height = 200;
    desc.Format = DXGI_FORMAT_R8G8B8A8_UNORM;
    desc.SampleDesc.Count = 1;
    desc.BufferUsage = DXGI_USAGE_RENDER_TARGET_OUTPUT;
    desc.BufferCount = 2;
    desc.SwapEffect = DXGI_SWAP_EFFECT_DISCARD;

    IDXGISwapChain1* swap1 = nullptr;
    hr = factory2->CreateSwapChainForHwnd(device, hwnd, &desc, nullptr, nullptr, &swap1);
    if (FAILED(hr) || !swap1) {
        printf("CreateSwapChainForHwnd failed 0x%08lx\n", hr);
        return 1;
    }
    printf("swapchain created %p\n", swap1);

    IDXGISwapChain3* swap3 = nullptr;
    hr = swap1->QueryInterface(IID_PPV_ARGS(&swap3));
    if (FAILED(hr) || !swap3) {
        printf("QI swapchain3 failed 0x%08lx\n", hr);
        return 1;
    }
    printf("swapchain3=%p current=%u\n", swap3, swap3->GetCurrentBackBufferIndex());

    for (int i = 0; i < 3; ++i) {
        hr = swap3->Present(0, 0);
        printf("present %d -> 0x%08lx\n", i, hr);
        Sleep(50);
    }

    swap3->Release();
    swap1->Release();
    context->Release();
    device->Release();
    factory2->Release();
    factory1->Release();
    printf("done\n");

    wchar_t log_path[MAX_PATH] = L"";
    GetModuleFileNameW(proxy, log_path, MAX_PATH);
    wchar_t* slash = wcsrchr(log_path, L'\\');
    if (slash) *(slash + 1) = 0;
    lstrcatW(log_path, L"WuWaSwapchainProxy.log");
    FILE* f = _wfopen(log_path, L"rb");
    if (f) {
        printf("---- proxy log ----\n");
        char buf[4096];
        size_t n;
        while ((n = fread(buf, 1, sizeof(buf) - 1, f)) > 0) {
            buf[n] = 0;
            printf("%s", buf);
        }
        fclose(f);
    }
    return 0;
}

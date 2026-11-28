// WuWaSwapchainProxy.dll  (0.2.30)
//
// Smooth Motion makes the game ask for IDXGISwapChain3.  3DMigoto's
// HackerSwapChain::QueryInterface deliberately hands out the raw inner swap
// chain for IID_IDXGISwapChain3/4 ("without wrapper"), so the game's Present
// never runs HackerSwapChain::Present: no frame loop, no overlay text, no
// deferred include load, no mods.
//
// This DLL does not wrap factory objects and does not fight ReShade for the
// factory vtable.  It patches the two HackerSwapChain class vtables inside
// d3d11.dll (slot 0 = QueryInterface) and returns a COM proxy for
// IDXGISwapChain3/4 whose Present calls HackerSwapChain::Present.  The game
// and ReShade therefore keep their normal layering; only the 3/4 interface
// is wrapped, at the 3DMigoto object itself.
//
// Target build (verified by bytes, not just version):
//   d3d11.dll sha256 74a01bc38bbc2f85e4c15b7c22976f5a68ce3686faa2b973ed4e944c7c70976c
//   QueryInterface      RVA 0xE2120
//   AddRef              RVA 0xE2370  (vtable check)
//   HackerSwapChain     vtable RVA 0x284CE8
//   HackerSwapChain1    vtable RVA 0x284DD8
//
// Build:
//   g++ -std=c++17 -O2 -shared -static -static-libgcc -static-libstdc++ \
//       -o WuWaSwapchainProxy.dll swapchain_proxy.cpp -ldxgi -ld3d11 -lole32 -ldxguid

#define WIN32_LEAN_AND_MEAN
#include <windows.h>
#include <dxgi1_6.h>
#include <cstdarg>
#include <cstdio>
#include <cstring>
#include <string>
#include <utility>
#include <vector>

// ---------------------------------------------------------------------------
// logging
// ---------------------------------------------------------------------------
static HMODULE g_self = nullptr;
static CRITICAL_SECTION g_log_lock;
static bool g_log_lock_ready = false;
static wchar_t g_log_path[MAX_PATH] = L"";

static void Log(const char* fmt, ...) {
    if (!g_log_path[0]) return;
    char line[2048];
    va_list ap;
    va_start(ap, fmt);
    vsnprintf(line, sizeof(line) - 2, fmt, ap);
    va_end(ap);
    strncat(line, "\r\n", sizeof(line) - strlen(line) - 1);
    OutputDebugStringA(line);
    if (g_log_lock_ready) EnterCriticalSection(&g_log_lock);
    FILE* f = _wfopen(g_log_path, L"ab");
    if (f) {
        fwrite(line, 1, strlen(line), f);
        fclose(f);
    }
    if (g_log_lock_ready) LeaveCriticalSection(&g_log_lock);
}

static void InitLogPath() {
    GetModuleFileNameW(g_self, g_log_path, MAX_PATH);
    wchar_t* slash = wcsrchr(g_log_path, L'\\');
    if (slash) *(slash + 1) = 0;
    lstrcatW(g_log_path, L"WuWaSwapchainProxy.log");
}

static std::string ModulePathOf(void* address) {
    HMODULE mod = nullptr;
    if (!GetModuleHandleExW(
            GET_MODULE_HANDLE_EX_FLAG_FROM_ADDRESS |
                GET_MODULE_HANDLE_EX_FLAG_UNCHANGED_REFCOUNT,
            reinterpret_cast<LPCWSTR>(address), &mod)) {
        return "";
    }
    wchar_t path[MAX_PATH] = L"";
    GetModuleFileNameW(mod, path, MAX_PATH);
    char narrow[MAX_PATH * 2] = "";
    WideCharToMultiByte(CP_ACP, 0, path, -1, narrow, sizeof(narrow), nullptr, nullptr);
    return narrow;
}

static std::string Lower(std::string s) {
    for (char& c : s) c = static_cast<char>(tolower(static_cast<unsigned char>(c)));
    return s;
}

static bool IsD3D11Module(const std::string& path) {
    std::string p = Lower(path);
    return p.find("d3d11.dll") != std::string::npos &&
           p.find("system32") == std::string::npos;
}

// ---------------------------------------------------------------------------
// 3DMigoto HackerSwapChain::QueryInterface
// ---------------------------------------------------------------------------
typedef HRESULT(STDMETHODCALLTYPE* PFN_QueryInterface)(IUnknown*, REFIID, void**);
static PFN_QueryInterface g_orig_qi = nullptr;
static volatile LONG g_present_count = 0;

static const DWORD kQiRva = 0x0E2120;
static const DWORD kAddRefRva = 0x0E2370;
static const DWORD kVtableRvas[] = {0x284CE8, 0x284DD8};
static const BYTE kQiPrologue[] = {
    0x48, 0x89, 0x5C, 0x24, 0x10, 0x48, 0x89, 0x6C, 0x24, 0x18,
    0x56, 0x57, 0x41, 0x56, 0x48, 0x83};

// ---------------------------------------------------------------------------
// proxy swap chain
// ---------------------------------------------------------------------------
static const GUID IID_ProxyMarker =
    {0x9d3a6f10, 0x5c7b, 0x4e21, {0x9b, 0x0a, 0x71, 0x2e, 0x5f, 0x8c, 0x44, 0x11}};

class ProxySwapChain final : public IDXGISwapChain4 {
public:
    explicit ProxySwapChain(IUnknown* hacker)
        : hacker_(reinterpret_cast<IDXGISwapChain*>(hacker)) {
        hacker_->AddRef();
        if (g_orig_qi) {
            g_orig_qi(hacker, IID_IDXGISwapChain1, reinterpret_cast<void**>(&inner1_));
            g_orig_qi(hacker, IID_IDXGISwapChain2, reinterpret_cast<void**>(&inner2_));
            g_orig_qi(hacker, IID_IDXGISwapChain3, reinterpret_cast<void**>(&raw3_));
            g_orig_qi(hacker, IID_IDXGISwapChain4, reinterpret_cast<void**>(&raw4_));
        }
        Log("proxy created for HackerSwapChain %p (inner1=%p inner2=%p raw3=%p raw4=%p)",
            hacker, inner1_, inner2_, raw3_, raw4_);
    }

    HRESULT STDMETHODCALLTYPE QueryInterface(REFIID riid, void** ppv) override {
        if (!ppv) return E_POINTER;
        if (riid == IID_IUnknown || riid == IID_IDXGIObject ||
            riid == IID_IDXGIDeviceSubObject || riid == IID_IDXGISwapChain ||
            riid == IID_IDXGISwapChain1 || riid == IID_IDXGISwapChain2 ||
            riid == IID_IDXGISwapChain3 || riid == IID_IDXGISwapChain4 ||
            riid == IID_ProxyMarker) {
            AddRef();
            *ppv = static_cast<IDXGISwapChain4*>(this);
            return S_OK;
        }
        return g_orig_qi(hacker_, riid, ppv);
    }

    ULONG STDMETHODCALLTYPE AddRef() override {
        return InterlockedIncrement(&ref_);
    }

    ULONG STDMETHODCALLTYPE Release() override {
        ULONG value = InterlockedDecrement(&ref_);
        if (!value) {
            if (inner1_) inner1_->Release();
            if (inner2_) inner2_->Release();
            if (raw3_) raw3_->Release();
            if (raw4_) raw4_->Release();
            if (hacker_) hacker_->Release();
            delete this;
        }
        return value;
    }

    // IDXGIObject
    HRESULT STDMETHODCALLTYPE SetPrivateData(REFGUID g, UINT s, const void* d) override {
        return hacker_->SetPrivateData(g, s, d);
    }
    HRESULT STDMETHODCALLTYPE SetPrivateDataInterface(REFGUID g, const IUnknown* o) override {
        return hacker_->SetPrivateDataInterface(g, o);
    }
    HRESULT STDMETHODCALLTYPE GetPrivateData(REFGUID g, UINT* s, void* d) override {
        return hacker_->GetPrivateData(g, s, d);
    }
    HRESULT STDMETHODCALLTYPE GetParent(REFIID riid, void** parent) override {
        return hacker_->GetParent(riid, parent);
    }

    // IDXGIDeviceSubObject
    HRESULT STDMETHODCALLTYPE GetDevice(REFIID riid, void** device) override {
        return hacker_->GetDevice(riid, device);
    }

    // IDXGISwapChain
    HRESULT STDMETHODCALLTYPE Present(UINT sync, UINT flags) override {
        LONG n = InterlockedIncrement(&g_present_count);
        if (n <= 3 || (n % 600) == 0) {
            Log("Present #%ld (%u,%u) -> HackerSwapChain", n, sync, flags);
        }
        return hacker_->Present(sync, flags);
    }
    HRESULT STDMETHODCALLTYPE GetBuffer(UINT i, REFIID riid, void** surface) override {
        return hacker_->GetBuffer(i, riid, surface);
    }
    HRESULT STDMETHODCALLTYPE SetFullscreenState(WINBOOL fs, IDXGIOutput* target) override {
        return hacker_->SetFullscreenState(fs, target);
    }
    HRESULT STDMETHODCALLTYPE GetFullscreenState(WINBOOL* fs, IDXGIOutput** target) override {
        return hacker_->GetFullscreenState(fs, target);
    }
    HRESULT STDMETHODCALLTYPE GetDesc(DXGI_SWAP_CHAIN_DESC* desc) override {
        return hacker_->GetDesc(desc);
    }
    HRESULT STDMETHODCALLTYPE ResizeBuffers(UINT count, UINT w, UINT h,
                                             DXGI_FORMAT fmt, UINT flags) override {
        return hacker_->ResizeBuffers(count, w, h, fmt, flags);
    }
    HRESULT STDMETHODCALLTYPE ResizeTarget(const DXGI_MODE_DESC* mode) override {
        return hacker_->ResizeTarget(mode);
    }
    HRESULT STDMETHODCALLTYPE GetContainingOutput(IDXGIOutput** output) override {
        return hacker_->GetContainingOutput(output);
    }
    HRESULT STDMETHODCALLTYPE GetFrameStatistics(DXGI_FRAME_STATISTICS* stats) override {
        return hacker_->GetFrameStatistics(stats);
    }
    HRESULT STDMETHODCALLTYPE GetLastPresentCount(UINT* count) override {
        return hacker_->GetLastPresentCount(count);
    }

    // IDXGISwapChain1
    HRESULT STDMETHODCALLTYPE GetDesc1(DXGI_SWAP_CHAIN_DESC1* desc) override {
        return inner1_ ? inner1_->GetDesc1(desc) : E_NOINTERFACE;
    }
    HRESULT STDMETHODCALLTYPE GetFullscreenDesc(DXGI_SWAP_CHAIN_FULLSCREEN_DESC* desc) override {
        return inner1_ ? inner1_->GetFullscreenDesc(desc) : E_NOINTERFACE;
    }
    HRESULT STDMETHODCALLTYPE GetHwnd(HWND* hwnd) override {
        return inner1_ ? inner1_->GetHwnd(hwnd) : E_NOINTERFACE;
    }
    HRESULT STDMETHODCALLTYPE GetCoreWindow(REFIID riid, void** unk) override {
        return inner1_ ? inner1_->GetCoreWindow(riid, unk) : E_NOINTERFACE;
    }
    HRESULT STDMETHODCALLTYPE Present1(UINT sync, UINT flags,
                                       const DXGI_PRESENT_PARAMETERS* params) override {
        (void)params;
        LONG n = InterlockedIncrement(&g_present_count);
        if (n <= 3 || (n % 600) == 0) {
            Log("Present1 #%ld (%u,%u) -> HackerSwapChain", n, sync, flags);
        }
        // Always route through HackerSwapChain::Present so 3DMigoto's frame
        // loop runs; dirty-rect hints are an optimisation only.
        return hacker_->Present(sync, flags);
    }
    WINBOOL STDMETHODCALLTYPE IsTemporaryMonoSupported() override {
        return inner1_ ? inner1_->IsTemporaryMonoSupported() : FALSE;
    }
    HRESULT STDMETHODCALLTYPE GetRestrictToOutput(IDXGIOutput** output) override {
        return inner1_ ? inner1_->GetRestrictToOutput(output) : E_NOINTERFACE;
    }
    HRESULT STDMETHODCALLTYPE SetBackgroundColor(const DXGI_RGBA* color) override {
        return inner1_ ? inner1_->SetBackgroundColor(color) : E_NOINTERFACE;
    }
    HRESULT STDMETHODCALLTYPE GetBackgroundColor(DXGI_RGBA* color) override {
        return inner1_ ? inner1_->GetBackgroundColor(color) : E_NOINTERFACE;
    }
    HRESULT STDMETHODCALLTYPE SetRotation(DXGI_MODE_ROTATION rotation) override {
        return inner1_ ? inner1_->SetRotation(rotation) : E_NOINTERFACE;
    }
    HRESULT STDMETHODCALLTYPE GetRotation(DXGI_MODE_ROTATION* rotation) override {
        return inner1_ ? inner1_->GetRotation(rotation) : E_NOINTERFACE;
    }

    // IDXGISwapChain2
    HRESULT STDMETHODCALLTYPE SetSourceSize(UINT w, UINT h) override {
        return inner2_ ? inner2_->SetSourceSize(w, h) : E_NOINTERFACE;
    }
    HRESULT STDMETHODCALLTYPE GetSourceSize(UINT* w, UINT* h) override {
        return inner2_ ? inner2_->GetSourceSize(w, h) : E_NOINTERFACE;
    }
    HRESULT STDMETHODCALLTYPE SetMaximumFrameLatency(UINT latency) override {
        return inner2_ ? inner2_->SetMaximumFrameLatency(latency) : E_NOINTERFACE;
    }
    HRESULT STDMETHODCALLTYPE GetMaximumFrameLatency(UINT* latency) override {
        return inner2_ ? inner2_->GetMaximumFrameLatency(latency) : E_NOINTERFACE;
    }
    HANDLE STDMETHODCALLTYPE GetFrameLatencyWaitableObject() override {
        return inner2_ ? inner2_->GetFrameLatencyWaitableObject() : nullptr;
    }
    HRESULT STDMETHODCALLTYPE SetMatrixTransform(const DXGI_MATRIX_3X2_F* matrix) override {
        return inner2_ ? inner2_->SetMatrixTransform(matrix) : E_NOINTERFACE;
    }
    HRESULT STDMETHODCALLTYPE GetMatrixTransform(DXGI_MATRIX_3X2_F* matrix) override {
        return inner2_ ? inner2_->GetMatrixTransform(matrix) : E_NOINTERFACE;
    }

    // IDXGISwapChain3
    UINT STDMETHODCALLTYPE GetCurrentBackBufferIndex() override {
        return raw3_ ? raw3_->GetCurrentBackBufferIndex() : 0;
    }
    HRESULT STDMETHODCALLTYPE CheckColorSpaceSupport(DXGI_COLOR_SPACE_TYPE space,
                                                     UINT* support) override {
        return raw3_ ? raw3_->CheckColorSpaceSupport(space, support) : E_NOINTERFACE;
    }
    HRESULT STDMETHODCALLTYPE SetColorSpace1(DXGI_COLOR_SPACE_TYPE space) override {
        return raw3_ ? raw3_->SetColorSpace1(space) : E_NOINTERFACE;
    }
    HRESULT STDMETHODCALLTYPE ResizeBuffers1(UINT count, UINT w, UINT h,
                                             DXGI_FORMAT fmt, UINT flags,
                                             const UINT* node_mask,
                                             IUnknown* const* present_queue) override {
        return raw3_ ? raw3_->ResizeBuffers1(count, w, h, fmt, flags, node_mask,
                                             present_queue)
                     : E_NOINTERFACE;
    }

    // IDXGISwapChain4
    HRESULT STDMETHODCALLTYPE SetHDRMetaData(DXGI_HDR_METADATA_TYPE type, UINT size,
                                             void* metadata) override {
        return raw4_ ? raw4_->SetHDRMetaData(type, size, metadata) : E_NOINTERFACE;
    }

    IUnknown* hacker() const { return hacker_; }

private:
    ~ProxySwapChain() = default;

    IDXGISwapChain* hacker_ = nullptr;
    IDXGISwapChain1* inner1_ = nullptr;
    IDXGISwapChain2* inner2_ = nullptr;
    IDXGISwapChain3* raw3_ = nullptr;
    IDXGISwapChain4* raw4_ = nullptr;
    LONG ref_ = 1;
};

// COM identity: one proxy per HackerSwapChain object.
static std::vector<std::pair<IUnknown*, ProxySwapChain*>> g_proxies;
static CRITICAL_SECTION g_proxy_lock;
static bool g_proxy_lock_ready = false;

static ProxySwapChain* GetOrCreateProxy(IUnknown* hacker) {
    if (g_proxy_lock_ready) EnterCriticalSection(&g_proxy_lock);
    ProxySwapChain* found = nullptr;
    for (auto& item : g_proxies) {
        if (item.first == hacker) {
            found = item.second;
            break;
        }
    }
    if (!found) {
        found = new (std::nothrow) ProxySwapChain(hacker);
        if (found) g_proxies.push_back({hacker, found});
    }
    if (g_proxy_lock_ready) LeaveCriticalSection(&g_proxy_lock);
    return found;
}

static HRESULT STDMETHODCALLTYPE HookQueryInterface(IUnknown* self, REFIID riid,
                                                    void** ppv) {
    if (!ppv) return E_POINTER;
    if (riid == IID_IDXGISwapChain3 || riid == IID_IDXGISwapChain4) {
        ProxySwapChain* proxy = GetOrCreateProxy(self);
        if (!proxy) return E_OUTOFMEMORY;
        proxy->AddRef();
        *ppv = static_cast<IDXGISwapChain4*>(proxy);
        Log("QI(%s) on HackerSwapChain %p -> proxy %p",
            riid == IID_IDXGISwapChain3 ? "IDXGISwapChain3" : "IDXGISwapChain4",
            self, proxy);
        return S_OK;
    }
    return g_orig_qi(self, riid, ppv);
}

// ---------------------------------------------------------------------------
// patching
// ---------------------------------------------------------------------------
static bool PatchSwapChainVtables(HMODULE d3d11) {
    auto base = reinterpret_cast<BYTE*>(d3d11);
    if (memcmp(base + kQiRva, kQiPrologue, sizeof(kQiPrologue)) != 0) {
        Log("d3d11.dll QI prologue mismatch at RVA 0x%X; not patching", kQiRva);
        return false;
    }
    g_orig_qi = reinterpret_cast<PFN_QueryInterface>(base + kQiRva);
    bool patched_any = false;
    for (DWORD rva : kVtableRvas) {
        auto vtbl = reinterpret_cast<void**>(base + rva);
        if (vtbl[0] != reinterpret_cast<void*>(base + kQiRva) ||
            vtbl[1] != reinterpret_cast<void*>(base + kAddRefRva)) {
            Log("vtable RVA 0x%X does not match this 3DMigoto build", rva);
            continue;
        }
        DWORD old = 0;
        if (!VirtualProtect(&vtbl[0], sizeof(void*), PAGE_READWRITE, &old)) {
            Log("VirtualProtect failed for vtable 0x%X (%lu)", rva, GetLastError());
            continue;
        }
        void* before = vtbl[0];
        vtbl[0] = reinterpret_cast<void*>(&HookQueryInterface);
        VirtualProtect(&vtbl[0], sizeof(void*), old, &old);
        Log("patched vtable 0x%X slot0: %p -> %p", rva, before,
            reinterpret_cast<void*>(&HookQueryInterface));
        patched_any = true;
    }
    return patched_any;
}

static DWORD WINAPI InitThread(LPVOID) {
    Log("init thread start");
    HMODULE d3d11 = nullptr;
    for (int i = 0; i < 120; ++i) {
        d3d11 = GetModuleHandleW(L"d3d11.dll");
        if (d3d11) {
            wchar_t path[MAX_PATH] = L"";
            GetModuleFileNameW(d3d11, path, MAX_PATH);
            char narrow[MAX_PATH * 2] = "";
            WideCharToMultiByte(CP_ACP, 0, path, -1, narrow, sizeof(narrow),
                                nullptr, nullptr);
            if (IsD3D11Module(narrow)) {
                Log("3DMigoto d3d11.dll: %s base=%p", narrow, d3d11);
                break;
            }
        }
        d3d11 = nullptr;
        Sleep(100);
    }
    if (!d3d11) {
        Log("3DMigoto d3d11.dll not found; nothing to patch");
        return 0;
    }

    bool patched = false;
    for (int attempt = 0; attempt < 50 && !patched; ++attempt) {
        patched = PatchSwapChainVtables(d3d11);
        if (!patched) Sleep(100);
    }
    Log("init thread done patched=%d", patched ? 1 : 0);
    return 0;
}

// ---------------------------------------------------------------------------
// DllMain
// ---------------------------------------------------------------------------
BOOL WINAPI DllMain(HINSTANCE instance, DWORD reason, LPVOID) {
    if (reason == DLL_PROCESS_ATTACH) {
        g_self = instance;
        DisableThreadLibraryCalls(instance);
        InitializeCriticalSection(&g_proxy_lock);
        InitializeCriticalSection(&g_log_lock);
        g_proxy_lock_ready = true;
        g_log_lock_ready = true;
        InitLogPath();
        Log("loaded pid=%lu", GetCurrentProcessId());
        HANDLE thread = CreateThread(nullptr, 0, InitThread, nullptr, 0, nullptr);
        if (thread) CloseHandle(thread);
    }
    return TRUE;
}

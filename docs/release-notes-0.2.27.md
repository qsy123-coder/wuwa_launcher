# 鸣潮 DX11 / DX12 双模式启动器 v0.2.27

发布日期：2026-11-26

## 根因：Smooth Motion 让游戏走 IDXGISwapChain3，3DMigoto 交出了裸接口

PC114-0-039 的 0.2.25 日志（开着插帧、3DMigoto 已初始化）：

```
HackerSwapChain::QueryInterface(... IID: IDXGISwapChain3) called
  return IDXGISwapChain3 interface (0000000075B503F8) without wrapper.
```

对照本机能用的日志：

```
HackerSwapChain::QueryInterface(... IID: IDXGISwapChain) called
  return HackerSwapChain(...) wrapper of ...
Reloading d3dx.ini...
include_recursive=Mods
Processing "...\mod.ini"
```

3DMigoto 1.3.3 只包装到 `IDXGISwapChain2`；游戏向它要 `IDXGISwapChain3` 时，它返回底层的裸对象。游戏随后用这个裸接口 Present，`HackerSwapChain::Present` 永远不执行 → 延迟 include 不加载 → 不扫描 Mods → 没有绿字、Mod 不生效、F10 也不响应（按键轮询在 Present 帧循环里）。

这不是延迟问题：把 `dll_initialization_delay` 从 500 降到 150 只会让 3DMigoto 更早装好 `CreateSwapChain` hook，无法阻止游戏之后去拿 `IDXGISwapChain3`。

## 新增：WuWaSwapchainProxy.dll（插帧共存开关打开时自动加载）

一个 64 位 COM 代理，作为 XXMI extra library 注入：

1. 通过 `dxgi!CreateDXGIFactory1` 调用 3DMigoto 的 NktHookLib 内联 hook，拿到它的 `HackerFactory`；
2. 改写 `HackerFactory` vtable 的 `CreateSwapChain` / `CreateSwapChainForHwnd` / `CoreWindow` / `Composition` 槽位；
3. 3DMigoto 创建 `HackerSwapChain` 后，再套一层完整实现 `IDXGISwapChain` … `IDXGISwapChain4` 的代理交给游戏；
4. 代理的 `Present` / `Present1` 转回 `HackerSwapChain::Present`，3/4 专有方法（`GetCurrentBackBufferIndex`、`SetColorSpace1`、`ResizeBuffers1`、`SetHDRMetaData`）转给裸接口。

结果：游戏继续用它的 `IDXGISwapChain3` 指针，但 Present 重新进入 3DMigoto 的帧循环，Mods 正常加载；Smooth Motion 仍在驱动层插帧。

启用条件与部署：

- 设置 → 维护 → 勾选「插帧共存」后，启动器把 `WuWaSwapchainProxy.dll` 复制到 `WWMI\`，并把
  `extra_libraries` 写成 `ReShade d3d12.dll` + `WuWaSwapchainProxy.dll`，重新签名；
- 关闭共存则完全不加载代理。

## 诊断包

新增 `WuWaSwapchainProxy.log`（与 DLL 同目录），记录：

- 是否检测到 3DMigoto 的 d3d11.dll；
- factory 探测结果、vtable 地址、`CreateSwapChainForHwnd` 槽位原函数所属模块；
- 每个被改写的槽位、是否共享 vtable；
- 每次 `Present` / `Present1` 转回 3DMigoto，以及包装的 swapchain 地址。

`wwmi.txt` 同时列出 `WuWaSwapchainProxy.dll` / `.log` 是否存在。

## 已知限制

- 代理依赖 3DMigoto 的 `HackerFactory` 类 vtable 在实例间共享（本地测试已确认 dxgi 工厂如此；游戏内以 `factory vtable b ... (shared)` 日志确认）。
- 如果日志出现 `DIFFERENT - per-instance vtables`，当前实现无法覆盖游戏自己的工厂，需要改成逐个 hook 工厂创建。
- 代理会包装进程内所有 swap chain（包括 ReShade/DLSS5 自建的），只用 `Present` 转发，不改变其他方法语义。

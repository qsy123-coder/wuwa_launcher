# 鸣潮 DX11 / DX12 双模式启动器 v0.2.30

发布日期：2026-11-27

## 换实现：不再包 factory，不再和 ReShade 抢层序

0.2.23–0.2.29 的外部交换链代理在 PC114 上证明走不通：

- 0.2.28：代理注入被 `libwinpthread-1.dll` 依赖卡住；
- 0.2.29：注入成功、`Present` 转发了两千多次，但工厂槽位在 ReShade 的
  `d3d12.dll` 上，链路是 `游戏 → 代理 → ReShade → 3DMigoto`，ReShade 的 Present
  不会回到 `HackerSwapChain::Present`，最后 UE 崩溃。

本版删掉整套 factory hook，改成在 `d3d11.dll` 内部打一个定点补丁：

- 目标二进制：`sha256 74a01bc38bbc2f85e4c15b7c22976f5a68ce3686faa2b973ed4e944c7c70976c`
- `HackerSwapChain::QueryInterface` RVA `0xE2120`
- 两个 vtable：RVA `0x284CE8`、`0x284DD8`，slot 0 都是该 QI

代理在内存里把这两个 vtable 的 slot 0 换成自己的 thunk：

- 对 `IID_IDXGISwapChain3/4` 返回一个 `IDXGISwapChain4` 代理；
- 代理的 `Present` / `Present1` 调 `HackerSwapChain::Present`，3/4 专有方法
  （`GetCurrentBackBufferIndex`、`SetColorSpace1`、`ResizeBuffers1`、
  `SetHDRMetaData`）转给裸接口；
- 其余 IID 原样调用 3DMigoto 原来的 QI 函数。

这样游戏和 ReShade 的层序完全不变，3DMigoto 的帧循环重新被调用，绿字和 Mod
加载不再依赖外部包装。代理也不再需要 `extra_libraries` 的顺序配合。

## 安全检查

- 打补丁前校验 QI 函数前 16 字节与两个 vtable 的 slot0/slot1，任何不匹配就只写日志、
  不打补丁（不会把别的 d3d11.dll 版本打坏）；
- 代理的导入表只有 `KERNEL32.dll` / `msvcrt.dll`，完全静态链接；
- COM 身份：每个 `HackerSwapChain` 只创建一个代理，3/4 的 QI 返回同一对象。

## 验证

`C:\XXMI\WWMI\WuWaSwapchainProxy.log` 应出现：

```
3DMigoto d3d11.dll: C:\XXMI\WWMI\d3d11.dll base=...
patched vtable 0x284CE8 slot0: ... -> ...
patched vtable 0x284DD8 slot0: ... -> ...
init thread done patched=1
QI(IDXGISwapChain3) on HackerSwapChain ... -> proxy ...
Present(1,0) -> HackerSwapChain
```

并且 `d3d11_log.txt` 出现 `Reloading d3dx.ini...` / `include_recursive=Mods` /
`Processing "...\mod.ini"`，左上角绿字出现。

## 本地端到端验证

用真实的 3DMigoto `d3d11.dll`、真实 `d3dx.ini`、一个测试 Mod，在没有游戏的情况下
跑通了整条链路（`tools\swapchain_proxy\qi_patch_test.exe`）：

```
patched vtable 0x284CE8 slot0: ... -> ...
patched vtable 0x284DD8 slot0: ... -> ...
init thread done patched=1
proxy created for HackerSwapChain ...
QI(IDXGISwapChain3) on HackerSwapChain ... -> proxy ...
Present #1 (0,0) -> HackerSwapChain
Present #2 (0,0) -> HackerSwapChain
Present #3 (0,0) -> HackerSwapChain
```

3DMigoto 自己的日志：

```
Reloading d3dx.ini...
include_recursive=Mods
  Searching "...\Mods\testmod\*"
  Processing "...\Mods\testmod\mod.ini"
[TextureOverride\Mods\testmod\mod.ini\Test]
```

即：QI(3) 被代理接管 → Present 进入 `HackerSwapChain::Present` → 延迟 include 触发 →
Mods 被扫描。绿字和 Mod 加载依赖的正是这一段。

# 鸣潮 DX11 / DX12 双模式启动器 v0.2.29

发布日期：2026-11-26

## 修复：代理注入成功、Present 也在走，但 Mod 仍不加载

PC114-0-039 的 0.2.28 日志：

```
factory vtable 00007fff4e72a5b0 slot15 -> C:\XXMI\WWMI\reshade\d3d12.dll
init thread done hooked=0
wrap: game now holds proxy ...
Present(1,0) -> 3DMigoto        (2537 次)
```

`d3d11_log.txt` 仍然只有 `IDXGISwapChain3 ... without wrapper`，没有
`include_recursive=Mods`。

原因：加载顺序是 `ReShade d3d12.dll` 在前、代理在后。ReShade 的工厂 hook 已经盖在
3DMigoto 上，代理又盖在 ReShade 上，链路变成：

```
游戏 -> 代理 -> ReShade -> 3DMigoto
```

ReShade 的 Present 走它自己缓存的交换链，`HackerSwapChain::Present` 没被执行，所以
Present 次数再多，3DMigoto 的延迟 include / Mod 扫描也不会发生。

## 修改

- `extra_libraries` 顺序改为 **代理在前、ReShade 在后**：
  ```
  C:\XXMI\WWMI\WuWaSwapchainProxy.dll
  C:\XXMI\WWMI\reshade\d3d12.dll
  ```
- 代理在 `DllMain` 里同步完成 factory vtable 改写（此时 3DMigoto 已由 XXMI 作为 importer
  加载、ReShade 还没加载），ReShade 随后 hook 在代理之上。目标链路：
  ```
  游戏 -> ReShade -> 代理 -> 3DMigoto
  ```
  这样 ReShade 的 Present 会落到代理的 `Present`，再进 `HackerSwapChain::Present`。
- 守护线程只在「槽位被 3DMigoto 重新覆盖」时回填；如果槽位被 ReShade 覆盖则保持不动，
  避免把 ReShade 顶掉、又回到错误的层序。

## 验证

`WuWaSwapchainProxy.log` 应出现：

```
early factory vtable ... slot15 -> ... (C:\XXMI\WWMI\d3d11.dll)
patched vtable ... slot 15: ... -> ...
early patch active; ReShade is expected to hook on top of the proxy
factory vtable ... slot15 -> ... (C:\XXMI\WWMI\reshade\d3d12.dll)
wrap: game now holds proxy ...
Present(1,0) -> 3DMigoto
```

以及 `d3d11_log.txt` 出现 `Reloading d3dx.ini...` / `include_recursive=Mods` /
`Processing "...\mod.ini"`。

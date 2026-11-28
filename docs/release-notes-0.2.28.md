# 鸣潮 DX11 / DX12 双模式启动器 v0.2.28

发布日期：2026-11-26

## 修复：XXMI 报「注入额外库 C:\XXMI\WWMI\WuWaSwapchainProxy.dll 失败」

PC114-0-039 的 0.2.27 日志：

```
23:10:53.669 root ERROR 注入额外库 C:\XXMI\WWMI\WuWaSwapchainProxy.dll 失败：
DLL 注入失败！
  File "core\utils\dll_injector.py", line 236, in inject_libraries
ValueError: 注入额外库 ... 失败
```

代理 DLL 是 MinGW 编译的，0.2.27 只加了 `-static-libgcc -static-libstdc++`，仍然导入
`libwinpthread-1.dll`。游戏进程按默认搜索路径找不到这个 DLL，`LoadLibrary` 失败，XXMI
的注入器就把整条额外库注入判为失败（ReShade 也一并没进）。

本版：

- 代理改为完全静态链接（`-static`），导入表只剩 `KERNEL32.dll`、`msvcrt.dll`；
- 启动器不再「目标已存在就直接用」：会比较源/目标 DLL 的 SHA-256，发现旧代理就覆盖；
  这样已经装过 0.2.27 坏 DLL 的机器升级后会自动替换，不需要手删。

## 验证

`WuWaSwapchainProxy.dll` 的导入表：

```
DLL Name: KERNEL32.dll
DLL Name: msvcrt.dll
```

游戏启动后 `C:\XXMI\WWMI\` 下应出现 `WuWaSwapchainProxy.log`，内容包含
`3DMigoto d3d11.dll`、`hooked=1`、`wrap: game now holds proxy`、`Present(...) -> 3DMigoto`。

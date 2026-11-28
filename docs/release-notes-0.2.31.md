# 鸣潮 DX11 / DX12 双模式启动器 v0.2.31

发布日期：2026-11-27

## 插帧共存改为默认开启

「设置 → 维护 → 插帧共存」现在默认勾选（新安装/新便携目录）。启动 DX11 时默认：

- `dll_initialization_delay = 150`、`log_level = info`、`unbuffered = 1`；
- 自动安装并加载 `WuWaSwapchainProxy.dll`；
- 由代理接管 `HackerSwapChain::QueryInterface` 的 `IDXGISwapChain3/4`，让 Smooth Motion
  下的 Present 回到 3DMigoto 帧循环。

不需要插帧、或想回到原始 XXMI 链（不加载代理、不改初始化延迟）时，取消勾选即可。

已有旧配置（`data\config.json` 里已经保存了 `coexist: false`）不会被强制改写；解压到新
目录或用默认配置启动即为开启。

## 0.2.30 已在 PC114-0-096 上验证

```
patched vtable 0x284CE8 slot0: ... -> ...
patched vtable 0x284DD8 slot0: ... -> ...
init thread done patched=1
QI(IDXGISwapChain3) on HackerSwapChain ... -> proxy ...
Present #6000 (0,512) -> HackerSwapChain
```

3DMigoto 日志：

```
Reloading d3dx.ini...
include=Core\WWMI\WuWa-Model-Importer.ini
include_recursive=Mods
```

绿字与 Mod 层已打通。该次运行没有显示 Mod 是因为启动器回落到内置 `data\XXMI`，
其 `Mods` 为空；把 Mod 放进当前生效的 `WWMI\Mods` 即可。

## 其他

- 代理 DLL 与 0.2.30 相同（863,365 字节，静态链接，仅 `KERNEL32.dll` / `msvcrt.dll`）。
- 单元测试里旧的启动器用例显式使用 `coexist=False`，与新默认值解耦。

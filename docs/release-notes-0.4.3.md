# 鸣潮 DX11 / DX12 三模式启动器 v0.4.3

发布日期：2026-11-30

## 不再弹出 Timbre / Overtone 管理器窗口

0.4.2 的自动导入会启动 Timbre，但它的管理器窗口会出现在桌面/任务栏。0.4.3：

- Timbre 以 `SW_HIDE` 启动；
- 启动后的前 6 秒持续隐藏 `timbre.exe` 的所有顶层窗口（包括 splash 和子进程窗口）；
- 自动导入和 `Mod 管理 → Timbre 导入` 完成后都会结束 Timbre，不在后台留窗口或进程；
- 启动器自己的状态栏仍然显示导入进度，用户只看到“正在自动导入 → 已启动”。

## 修复 DX11 启动把 XXMI 注入库设置清空

原因：`Dx11Launcher._sync_xxmi_config()` 每次 DX11 启动都把
`Importers.WWMI.Importer.extra_libraries` 重写成“代理 DLL + ReShade d3d12.dll”
两项，用户自己加的注入库路径被丢掉，XXMI 设置页里看起来就“没了”。

0.4.3 改为：

- 保留用户已有的所有 `extra_libraries` 自定义项；
- 只移除 XXMI 注入器自己的 `WWMI\d3d11.dll`、旧的 `reshade\d3d12.dll`、
  旧的 `WuWaSwapchainProxy.dll`，然后按“代理 → ReShade → 用户库”的顺序重加选中项；
- 重新生成 `extra_libraries_signature`，签名覆盖完整列表；
- 首次改写前备份为 `XXMI Launcher Config.before-launcher.json`。

如果设置已经被旧版清空，升级后需要在 XXMI Launcher 里重新填一次自定义注入库；
新版本之后会一直保留。也可以查看启动器 `data\backups\xxmi-config-before-launcher.json`
是否还有旧值。

## 0.4.2 的一键导入继续保留

- 便携包自带 `payload\timbre`；
- 启动 Overtone 前自动检测新 Mod，自动跑 Timbre intake，再启动游戏；
- Timbre 跳过的前置/UI 文件夹记入 `data\overtone-intake.json`；
- 设置 → 路径的“启动 Overtone 时自动导入新 Mod”默认开启。

## 升级

覆盖解压旧便携包，保留 `data\`。发布包仍约 723 MB（含 Timbre）。

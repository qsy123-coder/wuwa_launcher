鸣潮 Mod 一键启动器（便携版）v0.4.3

1. 双击 WuWaLauncher-Standard.exe（推荐，标准用户版）；
   也可以双击 WuWaLauncher.exe（带管理员清单的版本）。
2. Windows 弹出权限提示时点“是”（只需要这一次）。
3. 第一次启动会自动准备环境，等进度跑完。
4. 点“开始游戏（推荐）”。

说明：
- 默认使用 DX11，稳定优先；想体验 DX12 再点“尝试 DX12（实验）”，失败会自动回到 DX11。
- 启动器会先自动检测已安装的 XXMI/WWMI，直接使用里面 Mods 的 Mod（不复制）。
  检测不到时在「高级设置 → WWMI 目录」手动选择；内置 data\XXMI 只作兜底，
  不带你原来的 Mod。
- 手动选择目录时，选 XXMI 根目录（如 C:\XXMI）或 WWMI 目录都可以；
  启动器会检查 d3dx.ini 与 Core\WWMI，并自动把 XXMI Launcher.exe 对齐到同一套。
- 没检测到 Mod 也可以启动游戏，主界面会显示黄色提示。
- Overtone 模式自带 Timbre：新装的 Mod 首次启动会自动导入（约 10–60 秒），不弹管理器窗口，Home 直接可见。
- DX11 启动会保留 XXMI 的自定义注入库（Extra Libraries），不会清空。
- 启动失败时点“一键修复”；仍然不行就点“导出诊断”。
- 启动后等待 8 秒确认游戏没有自己退出；中途退出会报 E021 并自动改用
  内置 XXMI / 通用 DLSS5 运行时再准备，不会再误报“已启动”。
- 选择的 XXMI 只带 WWMI、缺 reshade\d3d12.dll 等文件时，设置页会自动从
  内置 XXMI 补齐缺失文件，不用手动安装；补不齐才改用 data\XXMI。
- 如果机器上已有 XXMI 但缺少 WWMI\reshade\d3d12.dll，自动扫描会跳过它，
  改用 data\XXMI 里的内置 XXMI，不会再报 E030/E031。
- 如果游戏目录里残留 DX12 的 ReShade dxgi.dll，切回 DX11 时会自动移除，
  避免“Another ReShade instance was already loaded”导致注入失败（E032）。
- DLSS5 神经渲染会自动按显卡选择运行时：20/30、40、50 各用专用版；
  启动失败会先切内置 XXMI 再试，仍失败才换通用版；不需要手动换 DLL。
- DLSS5 每次启动前检查 NRPasses=1、分辨率 0.6、稳定化关闭，避免掉帧和画面闪烁；
  亮度/色相/阴影等外观设置保持不动。
- 导出诊断完成后会自动打开 zip 所在文件夹并选中该文件。
- 双击后完全没窗口时：先看 data\logs\startup.log（早期启动日志）和
  data\logs\crash-*.txt（完整堆栈）、data\logs\last-run.json（崩溃前最后阶段）。
  命令行用 WuWaLauncher-Standard.exe --logs 可直接列出日志位置。
- 不要在启动器运行时移动/删除 payload 目录。
- data 目录保存配置、备份和日志，可以整体备份；删除后会重新准备。

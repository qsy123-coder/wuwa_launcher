# 鸣潮 DX11 / DX12 三模式启动器 v0.6.4

发布日期：2026-12-27

本版把随包 Overtone 运行时与内置 Timbre 升级到官方最新 **26.1224.0**，并把
Overtone / Timbre 更新检测与安装重做为不依赖 GitHub、可在中国网络环境直接使用的
官方镜像索引流程，同时加入双组件版本显示、检查动画与实时下载进度条。

## 一、随包升级到 Overtone / Timbre 26.1224.0

- `payload\overtone` 换为官方 26.1224.0 运行时：
  - `overtone-dxgi.dll` SHA-256 `db6bb9664a1ea4fc…`（70,338,048 字节）
  - `overtone-d3d12.dll` / `overtone-start.dll` / `dxcompiler.dll` /
    `overtone.settings.json` 与 26.1223.0 相同（哈希未变）
- `payload\timbre\timbre.exe` 为官方 26.1224.0（未锁 updater，手动点「更新」才安装）。
- 随包 release 索引 `assets\overtone\kept.toml` 更新到 sequence 68（含 26.1224.0
  及历史版本条目与 SHA-256）。
- 描述格式契约随 26.1224.0 更新：`MIN_DESCRIPTION_FORMAT = 98`，库标记
  `derive = 506`；旧格式（43/63/66/82/97）仍按未描述处理并交给时间线重写。
- legacy Frida/内存补丁（`timbre_guard`，仅旧 `overtone_bridge` 回退路径使用）同步到
  26.1224.0 的扫描助手/gate 调用地址。

## 二、Overtone / Timbre 更新检测

- 启动后**静默检测**：不显示进度条、不写「正在自动检查」状态文字、不自动连续重试。
- 检测直接读取官方镜像 CDN 的 release 索引
  （`https://dl.tonewright.dev/tonewright/overtone-releases/releases/latest/download/index.toml`），
  不依赖 GitHub；不开梯子也可在数秒内完成。
- **同时检测 Timbre 与 Overtone 运行时两个版本**：
  - Timbre 版本读取本地 `timbre.exe` PE 文件版本；
  - Overtone 运行时版本通过本地 `overtone-dxgi.dll` 哈希与 `kept.toml` 中的官方哈希匹配；
  - 任一组件落后即提示更新，弹窗分别列出 `Timbre：当前 → 最新` 与
    `Overtone 运行时：当前 → 最新` 及更新范围。
- 启动页 Hero 版本 chip 同时显示两个版本号：
  `Overtone 26.1224.0 · Timbre 26.1224.0`。
- 切换到第二张卡片「DX12 Overtone」时自动检查更新，并在版本号右侧显示旋转圆弧动画与
  「检查更新中」；发现新版本弹窗（「立即更新」/「稍后」）并显示顶栏带红点
  「更新 <版本>」按钮；点「稍后」后保留红点按钮与状态提示。
- 同一会话确认已是最新后，再切换 Overtone 不再重复检测，仅在版本号旁短暂显示
  「已是最新版本」。
- 网络不可用时：静默失败，不再卡 90 秒；选择 DX12 Overtone 时状态栏提示并显示
  「重试检查更新」按钮；点击后重新检查（进度条按需显示）。

## 三、更新下载与安装（同时升级两个组件）

- 使用官方镜像 CDN（`dl.tonewright.dev`）：
  - 预检并行探测直连与系统/环境代理，自动选择可用路径；代理不可用自动走直连，
    直连不可用优先用户代理；首块 0 字节卡住立即切换路由/地址；
  - Timbre：下载 `Timbre_26.1224.0_x64-setup.exe`，SHA-256 校验，用内置 7-Zip
    解包 `timbre.exe` 并原子替换；
  - Overtone 运行时：逐个比对本地文件 SHA-256，只下载有变化的文件（如
    `overtone-dxgi.dll`、`overtone-d3d12-runtime.dll`、`overtone-elevated.exe`），
    校验后写入 `%APPDATA%\Overtone\payload`，旧文件备份到
    `%APPDATA%\Overtone\payload-backup-<版本>-<时间>`，并同步 `kept.toml`；
  - 安装完成后自动重启隐藏 Timbre 后端，刷新版本号。
- **实时进度条**：下载按 1MB 分块流式接收，每 64KB 回调一次（节流刷新 UI）；进度条
  改为 determinate（按已下载字节 / 总字节百分比推进），状态栏实时显示当前组件、
  文件名与 MB 进度，例如
  `正在下载 Overtone 运行时 (1/4) overtone-dxgi.dll 72.5 / 205.0 MB`。
- 更新失败时保留红点按钮并显示「重试更新」；下载/校验失败不会覆盖现有文件。

## 四、验证

- 587 个单元测试通过（`py -3.12 run_tests.py`）。
- 真实 GUI 验收：
  - 静默自动检查失败时不显示进度条与提示文字；切到 DX12 Overtone 显示重试入口；
  - 真实版本 26.1223.0 → 26.1224.0 弹窗（分别显示 Timbre 与 Overtone 运行时）；
    点「稍后」后顶栏红点按钮保留；
  - 切换 Overtone 时版本号旁旋转动画出现并持续旋转（采样 12 个角度）；
  - 真实镜像更新同时升级 Timbre 与 Overtone 运行时到 26.1224.0，版本号刷新，
    第二次打开不再提示更新。
- 发布包：`dist\WuWaLauncher-portable-0.6.4-20261227a.zip` +
  `dist\SHA256SUMS-0.6.4.txt`。

## 五、注意

- 更新安装总下载量约 200MB（Timbre 安装包 45MB + 有变化的 Overtone 运行时约 160MB），
  耗时取决于镜像 CDN 速度；进度条为实时百分比。
- 打开「跟随官方 Overtone/Timbre」时仍跳过固定哈希校验，使用系统中官方 Timbre 的
  payload 与描述。

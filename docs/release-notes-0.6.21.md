# 鸣潮 DX11 / DX12 三模式启动器 v0.6.21（修复原生 GLB Mod 导入 / 适配 Overtone 26.1231 更新）

发布日期：2027-01-01

## 一、问题定位（诊断包 WuWaDiagnostics-小衍-20261231-191152）

- 用户（小衍）使用 0.6.16，反复拖入
  `C:\Users\yuanx\Desktop\鸣潮mod\mod\绯雪-皇家织锦 v2.2 by joyshockly.exe`
  均失败，界面报：
  `压缩包里没有找到 Mod 文件夹（缺 mod.ini / overtone.mod.toml / model.glb）`。
- 日志显示内置 7-Zip 每次均成功退出（无失败/警告），但 `mod_installer._collect_targets()`
  在解压结果中找不到 Mod 根；库里最终手动放入的
  `character/feixue/绯雪-皇家织锦 v2.2 by joyshockly` 有 60 个文件/约 58MB、
  无任何 `*.ini`、无 `overtone.mod.toml`，带 `.JASM_ModConfig.json`，属于原生 GLB Mod。
- 根因：
  1. `mod_installer._is_mod_dir()` 把 `model.glb` 当 Mod 根，但 `overtone_mods._looks_like_mod()`
     （`iter_mod_roots` 使用的深层扫描判据）漏掉了 `model.glb`，导致解压出的
     `包装层/Mods/character/.../model.glb` 这类原生 GLB Mod 完全识别不到；
  2. 带 `model.glb` 的原生 Mod 若同时有 `Mods/` 子目录，会被 `_is_installer_wrapper()`
     误判成 JASM 下载包装层而跳过自身；
  3. 解压后没有 Mod 根时只报通用错误，日志未记录实际解出的目录结构，无法定位；
     也没有处理“外层 SFX 里只包一个内层 zip/rar/7z”的情况。

## 二、改动

- `core/overtone_mods.py`
  - `_looks_like_mod()` 增加 `(path / "model.glb").is_file()`，深层目录也能识别原生
    GLB Mod 根；
  - `_is_installer_wrapper()` 遇到根目录自带 `model.glb` 时直接返回 False，不再把
    原生 Mod 当包装层跳过。
- `core/mod_installer.py`
  - 解压后找不到 Mod 根时，如果解出内容里恰有一个内层 `.zip/.rar/.7z`，继续解包一次
    再查找 Mod 根（兼容外层 SFX 只包内层压缩包的发行方式）；
  - 仍未找到时把解出树的相对路径摘要（最多 32 项）写入 `startup.log`，便于后续诊断。
- 版本号 0.6.21，709 个单元测试通过。

## 三、验证

- 709 个单元测试通过（`py -3.12 run_tests.py`），新增 6 个 Mod 导入用例，另追加 14 个 Overtone 更新适配用例（见第四节）：
  - JASM 包装层内无 ini 的原生 `model.glb` Mod 能被 `iter_mod_roots()` 找到；
  - 自带 `model.glb` 且有 `Mods/` 子目录的原生 Mod 不被误判为包装层；
  - zip 中 `Pack/NativeMod/model.glb` 可安装；
  - JASM 包装 zip 内 `Pack/Mods/character/feixue/NativeMod/model.glb` 正确安装到库；
  - 外层 zip 包单个内层 zip 时递归解包安装。
- 用内置 `assets/7z/7z.exe` 构造真实 PE+7z SFX（内容为
  `Pack/.JASM_ModConfig.json` + `Pack/Mods/character/feixue/绯雪-皇家织锦 v2.2 by joyshockly/model.glb`）
  实测 `install_dropped`：`installed=['character\feixue\绯雪-皇家织锦 v2.2 by joyshockly'] errors=[]`。
- 打包版 0.6.21 真机验收：`WuWaLauncher-Standard.exe --portable-check` 返回 0；隔离配置启动 GUI 窗口标题 `鸣潮 DX11 / DX12 三模式启动器  v0.6.21`，关闭后 `last-run.json` 为 `phase=exit, code=0`。
- 本轮补丁包：`dist\WuWaLauncher-Standard-0.6.21-patch.zip`（SHA-256 `42db1c5b1f7149ecff5452e1748298ce2285e6223c7ee4f8677ce43bf0b7a291`，exe SHA-256 `300ba67d473ee3533c4a6ed1c7078109af03516137595109ffc25442deb26ea9`）；只替换 `WuWaLauncher-Standard.exe`，payload/data 保留。已发布到隔离更新服务器（manifest `version=0.6.21`）。
- 新补丁 exe 实机：`--portable-check` 返回 0；隔离环境按 `0.6.20 → 0.6.21` 检查更新清单成功，补丁包解包后 exe SHA-256 与清单一致。

## 四、追加修复：Overtone / Timbre 26.1231 更新后问题

诊断包 `WuWaDiagnostics-DESKTOP-18F8U6G-20270101-010936.zip` / `...011748.zip`：

- **更新弹窗重复/要更新两次**：Overtone 26.1231 将运行时 DLL 从
  `%APPDATA%\Overtone\payload` 移走后，本地版本检测只查旧文件名
  `overtone-dxgi.dll` 并回退到硬编码 `26.1224.0`，导致更新成功后仍判定本地 Overtone 落后；
  检测同时匹配 `overtone-d3d12-runtime.dll` / 已部署 `d3d12.dll` 哈希与残留
  `changes.toml` 版本，更新后检查返回 `update: null`。
- **DLSS5 面板打不开**：26.1231 宿主从 `dxgi.dll` 改为 `d3d12.dll` 并交给系统 dxgi，
  ReShade 链文件名需要从 `dxgi.reshade.dll` 换为 `d3d12.reshade.dll`；启动器现在按宿主动态
  部署并清理另一代旧链文件。
- **更新后“提示要权限”/E030/E021**：新 Timbre 在游戏刚退出时短暂 `target is held`，
  且会把旧基线残留的 `d3d12.dll` / `overtone.settings.json` 判为
  `another tool's` / `foreign_occupant`。启动器现在：
  - 对 `target is held` 自动等待重试 `deploy_runtime`/`play_game`；
  - 对阻挡部署的旧 Overtone 命名文件先备份到 `data/cache/overtone-deploy-backup-*`
    再清理并重试部署；
  - 冻结基线识别到 Overtone 时代文件时，DX11 计划不再把 `d3d12.dll`、`dxcompiler.dll`、
    `overtone.settings.json`、`version.dll` 恢复进 Win64；
  - Timbre 原生切换失败/恢复 DX11 基线时先调用原生 `remove_runtime`，不再用备份覆盖
    Timbre 占用中的运行时文件（避免 `occupant_changed`）；
  - 启动 Overtone 前预检本地运行时版本：若仍落后已同步索引（如 Timbre 26.1231 配
    26.1224 运行时），直接提示先点击顶栏「更新」，避免 Timbre 联网请求
    `dl.overtone.tools`（404）/GitHub 超时导致 `deploy_runtime` 挂起 120 秒后断开；
  - 若 Timbre 重启并发导致 `overtone.settings.json` / `dxcompiler.dll` 从 payload
    被移走，启动器通过官方镜像补齐后再调用 `deploy_runtime`；部署遇到旧
    `dxgi.dll` / `version.dll` 布局冲突时先备份清理并重试。

验证：709 个单元测试通过；真实 26.1231 环境实测清理旧 `d3d12.dll`/`overtone.settings.json`
并成功部署；真实启动游戏后 `ReShade.log` 显示从 `d3d12.reshade.dll` 加载 6.8.0.3，
DLSS5 NR v15.6.67 注册成功且完成 `DLSS5 NR` 初始化，`overtone.log` 确认
`d3d12.reshade.dll` 在 Overtone 之后加载；本地更新检查返回 `update: null`。

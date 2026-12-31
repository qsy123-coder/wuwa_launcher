# 鸣潮 DX11 / DX12 三模式启动器 v0.6.21（修复原生 GLB Mod / 包装层导入失败）

发布日期：2026-12-31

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
- 版本号 0.6.21，695 个单元测试通过。

## 三、验证

- 695 个单元测试通过（`py -3.12 run_tests.py`），新增 6 个用例：
  - JASM 包装层内无 ini 的原生 `model.glb` Mod 能被 `iter_mod_roots()` 找到；
  - 自带 `model.glb` 且有 `Mods/` 子目录的原生 Mod 不被误判为包装层；
  - zip 中 `Pack/NativeMod/model.glb` 可安装；
  - JASM 包装 zip 内 `Pack/Mods/character/feixue/NativeMod/model.glb` 正确安装到库；
  - 外层 zip 包单个内层 zip 时递归解包安装。
- 用内置 `assets/7z/7z.exe` 构造真实 PE+7z SFX（内容为
  `Pack/.JASM_ModConfig.json` + `Pack/Mods/character/feixue/绯雪-皇家织锦 v2.2 by joyshockly/model.glb`）
  实测 `install_dropped`：`installed=['character\feixue\绯雪-皇家织锦 v2.2 by joyshockly'] errors=[]`。
- 打包版 0.6.21 真机验收：`WuWaLauncher-Standard.exe --portable-check` 返回 0；隔离配置启动 GUI 窗口标题 `鸣潮 DX11 / DX12 三模式启动器  v0.6.21`，关闭后 `last-run.json` 为 `phase=exit, code=0`。
- 完整包：`dist\WuWaLauncher-portable-0.6.21-20261231a.zip`（SHA-256 `7619f52f7f1ea74ac4c98f89eb0bebad46a70ce11587cbfc77f1c84ce89ac1f9`）。

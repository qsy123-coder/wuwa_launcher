# 鸣潮 DX11 / DX12 三模式启动器 v0.6.1

发布日期：2026-12-26

本版是 0.6.0 原生 Timbre 壳子之后的稳定更新，汇总 0.6.0 发布以来的全部改动：
Overtone / Timbre 更新提醒与静默更新、Mod 管理增强（缩略图、添加按钮、
自解压 exe/压缩包拖入、删除到回收站、外部目录同步、游戏内热同步）、
启动器 Logo 与 exe 图标，以及 Mod 管理与任务栏切换拖影/性能优化。

## 一、Overtone / Timbre 更新提醒与静默更新

- **自动检查与弹窗提醒**：启动后自动调用原生 `look_at_releases {"asked": true}`
  检查上游 Timbre / Overtone 更新；检测到新版本立即弹出窗口内提示（显示新版本、
  当前版本，「立即更新」/「稍后」），并在顶栏「更新 <版本>」按钮右上角绘制红点
  （`FlatButton.set_dot`）。选「稍后」保留带红点的更新按钮与状态栏提示，之后
  点击按钮会再次确认；自动检查失败按 3s / 6s / 9s 退避重试最多 3 次。
- **静默更新（不弹出 Timbre 管理器）**：点击「立即更新」走原生 `install_update`。
  新增 `core/timbre_update.py`：更新期间启动全局 `TimbreWindowGuard.all_timbre()`
  隐藏所有 `timbre.exe` 窗口，watcher 线程结束安装器拉起的管理器进程；等待安装器
  退出并识别新版 `timbre.exe` 后，调用 `TimbreClient.stand_down()` 关闭旧隐藏后端，
  原子替换启动器内置的 `timbre.exe`，随后自动重启隐藏后端（3 次重试，仍失败则下次
  IPC 懒加载）。更新成功隐藏按钮并清除红点，失败保留红点并显示「重试更新」；
  任务进行中确认更新会排队到任务结束后自动开始。`auto_update=false` 保持不变。
- **启动页版本 chip 按启动方式切换**：DX11 显示 `WWMI <版本> · XXMI <版本>`，
  DX12 WWMI 显示 `WWMI <版本> · ReShade <版本>`（有 add-on 版本时追加
  `· Add-on <版本>`），DX12 Overtone 显示 `Overtone <版本>`（读取 Timbre 可执行
  文件 PE 版本，更新完成后自动刷新）。切换启动方式、选择模式与值刷新时同步更新。

## 二、Mod 管理

- **封面缩略图**：新增 `core/mod_thumbs.py` 与 `FlatThumbnail` 单 Canvas 控件；
  优先使用 Timbre `mod_index.cover`，缺失时按 JASM 规则查找 `.jasm_cover` /
  `preview*` / `cover*`；Pillow 后台解码并裁剪为 96×60，主线程创建
  `ImageTk.PhotoImage` 并缓存，无图或解码失败显示黑底 ✦ 占位。
- **「添加模组」按钮**：页头右上角主按钮，弹出窗口内选择卡（选择压缩包 / exe、
  或选择文件夹），选中后走与拖入完全相同的安全解压、原生 `rescan →
  describe_library → rescan` 与 Overtone 热同步链路；任务期间禁用按钮。
- **拖入安装重构（对齐 JASM）**：内置 7-Zip 24.09（`assets/7z`，便携包
  `payload/7z`）；`.exe` 先按 PE overlay 魔数确认是真正的自解压包（普通 PE 拒绝、
  绝不执行），非交互解压（`stdin=DEVNULL`、`-sccUTF-8`、固定内置密码，日志脱敏），
  退出码/输出分类为 `WRONG_PASSWORD / NOT_AN_ARCHIVE / CORRUPT / DISK_FULL /
  EMPTY_OUTPUT / TOOL_FAILED`；解压到 Mod 库同卷临时目录并始终清理；兼容 JASM
  单子目录包装、`.JASM_ModConfig.json` 多根与 `Mods/` 多根结构。拖入时先轻量读取
  Timbre `mods_root`，避免解压前被隐藏 Timbre 初始化/更新检查锁阻塞。
- **游戏内 Overtone 热同步**：新增 `core/overtone_hot.py`。启动器拖入/导入完成
  `rescan → describe_library → rescan` 后，通过原生 `mod_index` 按落盘路径匹配
  新增 Mod id，遵循 Timbre `enable_on_import` 调用原生
  `set_mod_states(ids, true)` 写 `overtone.profile.toml`（原生递增 serial）；
  运行中的 Overtone `LibraryWatch` 检测到 profile 变化后自动 reload，Home 面板
  无需重启游戏或按 F10 即可出现新 Mod。启动器不手写 profile/serial。
- **删除 Mod 到回收站**：每行新增「删除」按钮，确认后调用原生 `delete_mods`
  把 Mod 文件夹移入 Windows 回收站并同步移除 profile/loadout（旧后端回退使用
  `core/recycle.py` 的 `SHFileOperationW` + `FOF_ALLOWUNDO`）。
- **外部目录即时同步**：新增 `core/mod_watch.py`，每 0.3s 快照监视 Mod 库根集合
  （settle 0.25s），在资源管理器 / JASM 等外部新增、删除、改名 Mod 文件夹后自动
  刷新 Mod 管理列表，无需手动点刷新。

## 三、界面拖影与性能优化（Phase 1–5）

- `FlatSwitch` 重写为单 Canvas 控件；Mod 页根、搜索框、旧复选框改用
  `FlatFrame` / `FlatEntry` / `FlatCheckBox`，移除热路径上的 CTk 多层子窗口。
- Mod 列表改为按 mod id 行 diff：复用已有行与缩略图，只创建新增行、销毁删除行；
  开关成功只更新目标行，删除成功只移除单行，不再全量 `refresh()`。
- 状态徽标 / 开关 / 删除按钮 / 缩略图统一垂直居中（72×32 徽标，详情列不再覆盖
  徽标列）。
- 点击快照覆盖层改为 owned window，并在模态对话框 / 原生文件框 / 最小化期间通过
  `suspend/resume_click_overlay` 隐藏与抑制；Mod 页按钮设为 `atomic=False` 走
  单帧局部更新。
- 新增 `<Unmap>` / `<Map>` 生命周期：最小化隐藏覆盖层、取消 remap/snapshot 定时器、
  只保留当前页；还原延迟 220ms 恢复映射、300ms 刷新快照，解决任务栏反复
  最小化/还原时的拖影与内容分离。

## 四、品牌与打包

- 新增 `tools/generate_logo.py`、`assets/logo.png`（512）与 `assets/app.ico`
  （16–256 多尺寸，白底黑框大 W + 右上黄色块）。
- `gui/logo.py` 设置窗口 `iconbitmap` 与 AppUserModelID；侧栏品牌位使用自绘
  `FlatLogo`。
- `build_portable.ps1` / `build_release.ps1` / `build_cloud_kit.ps1` 为 Nuitka
  添加 `--windows-icon-from-ico=assets\app.ico`，并将 `assets\app.ico` 复制到
  发布树与便携包 `assets\`。
- `build_portable.ps1` / `build_release.ps1` 新增 `-TimbreDir` 参数，可显式指定
  随包 Timbre 来源（默认仍为 `F:\Timbre`）；本版发布包随带 Timbre 26.1223.0，
  与锁定的 Overtone 26.1223.0 对应。

## 五、验证

- 553 个单元测试通过（`py -3.12 run_tests.py`）。
- 隔离环境真实 GUI 验收（临时 `%APPDATA%` / `%LOCALAPPDATA%` + 临时 `mods_root`
  + 真实 Timbre）：
  - 更新提醒：模拟上游 26.1224.0 → 自动弹窗 → 真实鼠标点「稍后」保留带红点按钮 →
    刷新再次弹窗 → 点「立即更新」调用安装并清除红点；
  - 静默更新：约 11 秒更新完成，安装器拉起的管理器窗口未保留，隐藏后端自动重启为
    新版本，版本 chip 刷新为 `Overtone 26.1224.0`；
  - Mod 管理：开关 0.55s 同行更新、徽标/开关/删除/缩略图中心线误差 0px、删除 1.32s
    只移除目标行、添加模组选择卡显示时覆盖层不显示、`iconify/deiconify` 最小化与
    还原状态恢复；
  - 添加模组：文件夹 `AddFolderProbe` 与 zip `AddZipProbe` 均安装成功并热同步；
  - 拖入自解压 exe：真实 Explorer 拖拽桌面加密 exe 约 2.3 秒安装成功，真实 Mod 库
    未改动，日志无密码；
  - 外部目录同步：外部新增 0.64s / 外部删除 0.54s 自动刷新；删除确认后文件夹进入
    回收站、loadout 归零；
  - Logo：打包 exe 内嵌图标为新 Logo，标题栏与侧栏均显示 Logo。
- 发布包：`dist\WuWaLauncher-portable-0.6.1-<日期><Stamp>.zip` +
  `dist\SHA256SUMS-0.6.1.txt`。

## 六、注意

- Overtone 原生后端仍为默认路径；临时回退旧实现可在 `data\config.json` 将
  `overtone_native_backend` 设为 `false`（不推荐）。
- 随包 Overtone payload 锁定 26.1223.0，Timbre 26.1223.0；上游有更新时启动器自动
  检查并弹窗提示，用户点击「立即更新」才安装，绝不自动安装。
- 隐藏后端在启动器退出时自动结束；若异常残留，可在任务管理器结束 `timbre.exe`。

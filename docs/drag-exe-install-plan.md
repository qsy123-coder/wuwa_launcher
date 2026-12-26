# 拖入安装（含自解压 exe）重构计划

> 日期：2026-12-26
> 状态：已按本计划实现并完成真实拖放验收（2026-12-26）
> 范围：wuwa_launcher 启动器拖入 Mod 安装链路；参考本地 `F:\Projects\JASM` 现有实现。

---

## 0. 结论摘要

`心月狐-余烬之夜降临（修复版） by 혐끼선봉자.exe` 拖入后卡死在“正在安装”，根因不是拖放通道，而是：

1. 桌面这批 exe Mod 是**加密的自解压包**（WinRAR/7z SFX，头加密），密码统一是 `x77syq`。
2. 当前 `core/mod_installer.py` 调 `7z x -y` 时**没有传 `-p<密码>`，也没有关闭 stdin**，7-Zip 在后台等“Enter password”，直到 300 秒超时才被 `subprocess` 杀掉；用户侧表现就是一直卡在安装。
3. 本地 JASM 已经把这套链路做完整了：
   - 密码写死为常量 `ModArchivePassword.Default = "x77syq"`，**永不询问用户**；
   - 关闭 7-Zip stdin、读取 stdout/stderr、按退出码和输出分类失败原因；
   - 先按 PE overlay 魔数判断 `.exe` 是否真的是“自解压归档”，普通 exe 不解压；
   - 使用随包分发的 7-Zip，而不是依赖用户系统安装；
   - 解压临时目录优先放在目标 Mod 库同一卷，失败/取消时清理；
   - 解压结果自动剥包装层，按“自己带 ini 的根”落盘；
   - 密码不进入日志、异常或通知。

本计划按 JASM 的成熟方案改造 wuwa_launcher 的拖入安装链路：**拖入 → 校验 → 用随包 7-Zip + 内置密码 `x77syq` 解压到临时目录 → 识别 Mod 根 → 复制到 Timbre `mods_root`（覆盖前备份）→ 原生 `rescan`/`describe_library` 热导入**。全程不弹出密码输入框，不执行用户拖入的 exe。

---

## 1. 本地 JASM 调查结果

调查对象：`F:\Projects\JASM`（本地源码，含 `src/GIMI-ModManager.Core`、`src/GIMI-ModManager.WinUI`、`docs/`）。

### 1.1 关键文件与职责

| JASM 文件 | 作用 |
|---|---|
| `src/GIMI-ModManager.WinUI/Services/ModHandling/ModArchivePassword.cs` | 内置密码常量 `Default = "x77syq"`；注释明确“不再弹框问用户，也不存设置”；密码不得进入日志/异常/通知 |
| `src/GIMI-ModManager.Core/Services/DragAndDropScanner.cs` | 解压主流程：识别归档/SFX、复制普通归档、临时工作目录、调用 7-Zip、校验非空、清理 |
| `src/GIMI-ModManager.Core/Helpers/SfxPayloadDetector.cs` | 纯字节探测 PE overlay 之后的归档签名（RAR5/RAR4/7z/ZIP）；普通 PE 不算 SFX |
| `src/GIMI-ModManager.Core/Helpers/ArchiveExtractionClassifier.cs` | 7-Zip 退出码 + 输出 → 失败原因（WrongPassword/NotAnArchive/DiskFull/Corrupt/ToolFailed 等） |
| `src/GIMI-ModManager.Core/Helpers/ArchiveExtractionException.cs` | 类型化解压异常；UI 按 `Reason` 显示本地化文案 |
| `src/GIMI-ModManager.Core/Helpers/ModPackageRootResolver.cs` | 解压结果剥包装层（最多 8 层）、识别自包含 Mod 根、按包名改名 |
| `src/GIMI-ModManager.WinUI/Services/ModHandling/ModDragAndDropService.cs` | 拖入入口：解压 → 识别目标 → 安装（主页面走向导，浮窗走静默安装）→ 临时目录收尾 |
| `src/GIMI-ModManager.WinUI/ViewModels/CharacterDetailsViewModels/CharacterDetailsViewModel.DragAndDrop.cs` | 拖入文件白名单（`.zip/.rar/.7z/.exe` + 文件夹）、拒绝原因文案 |
| `src/GIMI-ModManager.WinUI/ViewModels/CharactersViewModel.cs` | 概览页拖入处理、按 `ArchiveExtractionFailureReason` 显示错误通知 |
| `src/GIMI-ModManager.WinUI/ViewModels/Overlay/OverlayViewModel.cs` | 浮窗拖入：串行批量装多个包，解压/安装分阶段状态，失败计数及磁盘满提示 |
| `src/GIMI-ModManager.WinUI/Services/DragDrop/*` | WinUI 在关闭 UAC 机器收不到 OLE 拖放时的自建 `IDropTarget` 通道（JASM 特有，Tk 不需要照搬） |
| `src/GIMI-ModManager.WinUI/Assets/7z/` | 随包 7-Zip：`7z.exe`、`7z.dll`、`7-zip.dll`（24.09） |
| `docs/mod-sfx-drop-install-prd.md` | SFX 拖入安装 PRD（早期版本；最新代码已去掉手动密码记忆，改为内置常量） |
| `docs/dragdrop-uac-off-prd.md` | 关 UAC 环境下 WinUI 收不到拖放的兼容改造（JASM 框架层问题，wuwa_launcher 的 Tk `WM_DROPFILES` 路径不涉及） |

### 1.2 JASM 拖入安装的实际流程

1. **落点接收**
   - 主窗口/角色卡片/自动检测区/浮窗通过 XAML `AllowDrop` 或自建 OLE `IDropTarget` 接收 `StorageFile` / `StorageFolder`。
   - 先统一做拒绝判定：忙、空、多个（主页面一次一个）、虚拟文件（`File.Exists` 为假）、扩展名不在白名单（zip/rar/7z/exe/文件夹）；每条拒绝都有用户可读文案。
2. **识别 `.exe` 是否为自解压包（只解析，不执行）**
   - 不直接相信 `7z l` 成功——实测 7-Zip 对普通 PE 也会返回 exit 0 并抽出 `.text/.rdata` 节。
   - `SfxPayloadDetector` 读取 MZ/PE 头与节表，算 overlay 起始（各节 `PointerToRawData + SizeOfRawData` 最大值），在 overlay 后 1 MiB 内找归档签名：RAR5 / RAR4 / 7z / ZIP。没有签名就判 `NotAnArchive`。
3. **解压（永远带密码）**
   - 通过 `ExtractWithCleanup` 调 `DragAndDropScanner.ScanAndGetContents(path, ModArchivePassword.Default)`，**始终传 `x77syq`，不存在密码输入框**。
   - 自解压 exe 不复制到临时目录，直接把原路径交给 7-Zip；普通 zip/rar/7z 先复制到临时目录再解压（防 7-Zip 拖拽源被删）。
   - 7-Zip 启动参数用 `ArgumentList` 逐项传：`x <archive> -o<work> -y -sccUTF-8 -p<password>`；`RedirectStandardInput=true` 并立即 `StandardInput.Close()`，避免 7-Zip 等待密码把线程挂死；同时异步读取 stdout/stderr，避免管道写满死锁。
   - 失败通过 `ArchiveExtractionClassifier.Classify(exitCode, stdout, stderr, passwordSupplied, freeBytes)` 判原因；成功支持 exit 0/1，exit 2 等按输出细分。
   - 日志里的命令行通过 `RedactCommand` 把 `-p...` 打成 `-p***`。
   - 解压完成后再检查目标目录是否真的有内容，空输出报 `EmptyOutput`。
4. **失败分类与提示**
   - `NotAnArchive`：不是可识别 Mod 包；
   - `WrongPassword`：密码不是内置的 `x77syq`，提示用户自行解压后拖文件夹（不显示真实密码）；
   - `Corrupt` / `DiskFull` / `EmptyOutput` / `ToolFailed` 分别给出可操作提示；
   - 临时目录在失败/取消的所有分支清理。
5. **Mod 根与落盘**
   - `ModPackageRootResolver.ResolveInstallRoot`：剥掉 `JASM_TMP\<guid>` 包装层以及多层单子目录包装，遇到“根目录自己带 ini + 至少一个子目录”就停；必要时把内容根改名为包名（不含 `.exe` 后缀）。
   - 安装向导路径：`StartModInstallationAsync(..., setup: options => options.ModRootFolder = contentRoot)`；
   - 浮窗静默安装：`InstallFolderSilentlyAsync(contentRoot, modList)`，装完清理临时目录。
6. **进度与并发**
   - 解压是纯 IO，放到 `Task.Run` 后台线程；UI 线程只做状态更新；
   - 浮窗批量拖入时串行处理，单个失败不影响后面的包，并单独统计磁盘满。

### 1.3 JASM 实际踩过的坑（必须在新实现里规避）

- **不能省略 stdin 关闭**：7-Zip 遇到加密包会一直等待 `Enter password`。
- **不能用“7z 能否打开”判断是不是 Mod 包**：普通 PE 也会成功解出节；必须在解压前做 SFX 字节探测。
- **密码绝不能出现**在日志、异常消息、通知、诊断包；日志命令要做 `-p***` 脱敏。
- **密码统一且固定**：当前代码已移除密码弹框/密码簿，直接常量 `x77syq`；只有内置密码也解不开时才提示用户自行解压拖文件夹。
- **解压输出目录必须真正有文件**：否则会在安装阶段装进一个空 Mod。
- **包装层会导致游戏不识别**：装出来目录必须直接摆着 ini；包名层不能带 `.exe` 后缀。
- **临时目录必须清**：失败、取消、成功搬走后都要清理，且清理逻辑要容忍目录已被搬走（`DirectoryNotFoundException`）。
- **自解压 exe 不要复制一份**：几十到几百 MB，临时复制既慢又占盘。
- **注意失败原因不能只看退出码**：密码错、坏包、磁盘满都可能是 exit 2。

### 1.4 已用真实桌面样本核对（只读验证，未改 Mod 库）

- 桌面 exe `心月狐-余烬之夜降临（修复版） by 혐끼선봉자.exe`：系统 7-Zip 26.06 与 JASM 随包 7-Zip 24.09 都能用 `-px77syq` 成功列出（exit 0）。
- 包内结构：顶层包名目录带 `.JASM_ModConfig.json`，下面有 `Alter/`、`default/` 等子目录，每个子目录有 `mod.ini`。
- 另一本地样本 `不归孤军-信念.exe`（Bandizip SFX）同样可用 `x77syq` 解出 `sheath/`、`sword/` 两个 Mod 根。
- 结论：所有桌面 exe Mod 的密码就是 `x77syq`，不需要用户输入。

---

## 2. wuwa_launcher 现状与差距

### 2.1 现有链路

```text
Explorer 拖放
  -> core/drop_target.py：DragAcceptFiles + WndProc 子类，WM_DROPFILES 只入队
  -> AppWindow._poll -> _on_drop_paths -> LaunchPage.on_drop_paths
  -> 后台线程 app.install_dropped_mods(paths)
       -> dual_mode.native_mod_service() / game_config() 取 Timbre mods_root
       -> core/mod_installer.install_dropped(paths, library, backup_root)
            -> _safe_extract_zip 或 _extract_with_7z
            -> _collect_targets -> _install_tree（备份/复制）
       -> service.rescan() -> describe_library() -> rescan()
  -> LaunchPage._drop_done/_drop_failed 更新状态
```

### 2.2 已确认问题

1. **7-Zip 调用会挂死**：
   - `subprocess.run([7z, "x", "-y", f"-o{dest}", archive], capture_output=True, timeout=300, ...)`；
   - 没有 `stdin=DEVNULL` / 关闭输入，也没有 `-p<密码>`；
   - 桌面加密 exe 会触发密码提示，进程一直等输入（现场抓到 `7z.exe` 进程从 13:45:40 一直挂到超时）；
   - 300 秒后返回失败，错误文案是笼统的“无法解压（不是有效的压缩包或安装包）”，用户只感觉“一直卡在安装”。
2. **没有内置密码**：`mod_installer.py` 完全不支持 `-p`；桌面 exe 即使不卡也解不开。
3. **没有 SFX 判定**：当前 `.exe` 直接交给 zipfile / 7z，普通 PE 可能被 7z 当压缩包抽出节文件；需要像 JASM 一样先探测 PE overlay 归档签名。
4. **没有失败原因分类**：密码错、非归档、损坏、磁盘满、空输出都混成几句笼统提示；失败后也没有按原因给“自行解压后拖文件夹”的出路。
5. **依赖系统 7-Zip**：`find_7z()` 只找 PATH / Program Files；用户机器没有 7-Zip 就解不了 exe；JASM 随包带 7-Zip。
6. **临时目录策略**：现在用 `tempfile.mkdtemp` 创建在 `%TEMP%`；大包跨卷复制慢，且大文件解压期间容易把系统盘撑满。
7. **密码相关 WIP 需要撤回**：本次中断前在工作区留下的 `needs_password` / `ask_password` 弹框逻辑与用户要求冲突，正式实现时不保留弹框路径，统一改为常量 `x77syq`。
8. **Timbre 侧潜在阻塞**：`install_dropped_mods` 一开始就调用 `native_mod_service()` → `native_provision()`，可能与启动页的 `look_at_releases` 更新检查争用 `TimbreClient._lock`；应在解压完之后再解析/调用 Timbre，或让更新检查不长时间占锁。
9. **`zipfile` 异常/加密**：当前 `_safe_extract_zip` 只捕获 `BadZipFile/OSError/ValueError`，Python 加密 zip 可能抛 `RuntimeError`；且 zip 与 7z 两条路径行为不一致。

### 2.3 保留不动、已正确的部分

- **拖放投递通道**：`drop_target.py` 的 `WM_DROPFILES` 队列 + Tk 主循环轮询已避开 GIL 重入崩溃；现场日志证明用户真实 Explorer 拖入的路径确实到达了 `app: 拖入安装 paths=[...Desktop\心月狐...exe]`，所以不需要照搬 JASM 在 WinUI 上的自建 OLE `IDropTarget`。
- **备份/覆盖语义**：`_move_to_backup`、`_install_tree` 已支持旧版本备份、失败回滚；此次保留，只在根解析和临时目录部分增强。
- **后台线程 + 线程安全 UI 回投**：`make_threadsafe_post` 已处理 worker → 主线程；保持不直接碰 Tk。
- **Timbre 热导入**：`rescan` / `describe_library` / `rescan` 顺序保留，但错误应分成“文件已安装，Timbre 导入失败”而不是笼统失败。

---

## 3. 目标方案设计

### 3.1 模块拆分

建议新增 `core/archive_extract.py`（或 `core/archive_service.py`），把“归档识别/解压/分类/临时目录”从 `mod_installer.py` 解耦：

```text
src/wuwa_dx12_launcher/core/
  archive_extract.py     # SFX 探测、7z 调用、密码常量、失败原因分类、脱敏
  mod_installer.py       # install_dropped：目录/压缩包 -> 根解析 -> 备份/落盘 -> InstallReport
```

- `archive_extract.py`
  - `ARCHIVE_PASSWORD = "x77syq"`（唯一来源；不写入设置、不弹框、不出现 UI）
  - `class ArchiveFailureReason(Enum)`: `NOT_AN_ARCHIVE / WRONG_PASSWORD / CORRUPT / DISK_FULL / EMPTY_OUTPUT / TOOL_FAILED`
  - `class ArchiveExtractionError(AppError)` 或独立异常：带 `reason`，`message` 只放开发可读描述、不含密码
  - `find_7z()`：按顺序找随包 7z（冻结包 `payload/7z/7z.exe`、开发态 `assets/7z/7z.exe`），再回退系统 7-Zip
  - `detect_sfx_payload(path)`：Python 移植 `SfxPayloadDetector`
  - `redact_command(args)`：`-p...` → `-p***`
  - `extract_archive(archive, work_dir, *, password=ARCHIVE_PASSWORD) -> None`：内部完成 7z 启动、stdin 关闭、输出读取、分类、非空校验
  - `resolve_work_root(target_folder_hint)`：优先目标库所在卷根 `WuWaLauncher_TMP`，失败回退 `%TEMP%`
- `mod_installer.py`
  - `install_dropped(paths, library_root, backup_root=None, on_status=None, ...)`：
    1. 对每个 source 做类型/存在/自包含检查；
    2. 归档/SFX 用 `archive_extract` 解压到本次独占临时目录（目录名用 archive stem，去掉 `.exe/.zip`）；
    3. 根解析（见 3.6）；
    4. 逐根备份 + 复制到 `library_root`；
    5. 无论成功失败 `finally` 清理临时目录；
    6. 记录 `mod-installer: <name> 完成 installed=... errors=...`（不含密码）。
  - `InstallReport`：保留 `installed/replaced/skipped/errors/described`；不引入 `needs_password`/密码字段；可选新增 `stage` 供 UI 显示“解压/安装”。

### 3.2 随包 7-Zip

- 参考 JASM 的 `src/GIMI-ModManager.WinUI/Assets/7z/`，将 `7z.exe`、`7z.dll`、`7-zip.dll` 放入 wuwa_launcher 的 `assets/7z/`（或 `payload/7z/`；推荐 `assets/7z/` 源文件 + `tools/build_payload.py` 打进便携包 `payload/7z/`）。
- 解析顺序：
  1. 冻结/便携包：`<app_dir>/payload/7z/7z.exe`；
  2. 开发态：`<repo>/assets/7z/7z.exe`；
  3. 系统回退：原 `find_7z()` 逻辑。
- 若内置 7z 存在但被安全软件拦截/启动失败：归为 `TOOL_FAILED`，提示“内置 7-Zip 无法启动，可能被杀软拦截”。
- 同步更新 `THIRD-PARTY-NOTICES.md`（7-Zip LGPL + unRAR 限制）与 `build_release.ps1` / `build_portable.ps1` / `build_overtone_only.ps1` 的打包拷贝清单。
- 密码常量固定 `x77syq`；如需更换只改 `ARCHIVE_PASSWORD` 或配置常量一处（但按用户要求不做多密码/输入）。

### 3.3 7-Zip 调用契约（安全 + 不挂死）

```python
args = [
    str(seven_zip),
    "x",
    str(archive),
    f"-o{work_dir}",
    "-y",
    "-sccUTF-8",
    f"-p{ARCHIVE_PASSWORD}",
]
subprocess.run(
    args,
    stdin=subprocess.DEVNULL,      # 关键：绝不让 7z 等密码输入
    stdout=subprocess.PIPE,
    stderr=subprocess.PIPE,
    timeout=600,                   # 大包留足时间；超时 kill
    creationflags=CREATE_NO_WINDOW,
)
```

实现细节：

- 不拼接 shell 字符串，不 `shell=True`，不执行拖入的 `.exe`（只作为 7z 的输入文件路径）。
- Windows 下输出按 UTF-8（`-sccUTF-8`）解码，容错 `errors="replace"`，避免中文路径乱码导致分类失败。
- 超时后终止进程并归 `TOOL_FAILED`（或 `CORRUPT`），不能无限挂起；日志记录脱敏命令。
- 对于 `.zip`：内置 7z 可用时统一走 7z（支持 AES/ZipCrypto 与 `x77syq`）；7z 不可用时才回退 `zipfile`（未加密普通 zip 可用，加密 zip 明确失败）。保留路径穿越校验（可在解压后检查所有路径位于临时根下，或以 `_safe_extract_zip` 作为未加密 zip 快速路径）。
- `.exe` 必须先通过 SFX 探测才交给 7z；`.zip/.rar/.7z` 无需 SFX 探测。
- 不保留密码提示框；无论密码正确与否都不向日志/异常写入 `x77syq`。

### 3.4 SFX 探测（Python 版）

按 `SfxPayloadDetector.cs` 逐条移植：

1. 读文件前 64 字节左右：校验 `MZ`，`e_lfanew` 指向 `PE\0\0`，节数 1..96，节表在文件内；
2. 对每个节计算 `PointerToRawData + SizeOfRawData` 最大值作为 overlay 起点；无有效节/超过文件长度返回 `None`；
3. 从 overlay 起点往后最多 1 MiB 搜归档魔数：
   - RAR5：`52 61 72 21 1A 07 01 00`
   - RAR4：`52 61 72 21 1A 07 00`
   - 7z：`37 7A BC AF 27 1C`
   - ZIP：`50 4B 03 04`
4. 命中返回 `(kind, offset)`，否则 `None`。读取异常一律按“不是 SFX”处理（不抛异常）。
5. 结果 `None` 的 `.exe`：产生 `NOT_AN_ARCHIVE`，不要交给 7z 以免把普通 PE 抽出节文件。

### 3.5 临时工作目录与清理

- 目标目录提示使用 `library_root`（Timbre `mods_root`）：
  - 优先 `Path(library_root).anchor / "WuWaLauncher_TMP" / "<guid>"`（同卷 `rename`/后续复制更快，不把几十 GB 解压数据塞进系统盘）；
  - 卷根不可写（权限/只读盘/UNC）回退 `%TEMP%/WuWaLauncher_TMP/<guid>`；
  - 每次拖入独占一个 GUID 子目录，绝不覆盖或清理别的进程目录。
- 临时目录内的解压子目录名使用 `Path(archive).stem`（去掉 `.exe/.zip` 容器后缀；文件夹保留原名）。
- 成功把内容复制进 `mods_root` 后删除本次 GUID 目录；失败/取消/异常同样 `finally` 清理；清理失败只告警不覆盖原错误。
- 可选：启动时清理超过一定时间（如 24h）的 `WuWaLauncher_TMP/*` 残留，避免历史崩溃积累（此项记为可选，先不做自动删除用户目录以外的东西）。

### 3.6 Mod 根解析与落盘映射

目标：既沿用 JASM 去包装层能力，又保持 WuWa/Timbre 的多根 Mod 语义。

1. **去包装层（参考 `ModPackageRootResolver`）**
   - 解压结果根为 `temp/<archive stem>/...`；
   - 最多向下剥 8 层“恰好只有一个子目录且自身不像 Mod 根”的包装层；
   - 若某层目录顶部有任意 `*.ini`（排除 `d3dx.ini/d3dx_user.ini/desktop.ini`）且至少有一个子目录，视为自包含 Mod 根，停止下剥；
   - 单根且需要时可按包名重命名最外层（改名失败保留原名，不因命名导致安装失败）。
2. **WuWa/Timbre 多根场景**
   - 现有 `core/overtone_mods.iter_mod_roots` 已识别 `.JASM_ModConfig.json`、`overtone.mod.toml`、`mod.ini`、任意 `*.ini`，并处理 JASM `Mods/` wrapper；
   - 对解压结果调用 `iter_mod_roots`：
     - 例如 `不归孤军-信念.exe` → `sheath/`、`sword/` 两个根，安装为 `不归孤军-信念/sheath`、`不归孤军-信念/sword`（与本次独立验证结果一致）；
     - 例如 `心月狐...exe` → 顶层带 `.JASM_ModConfig.json`，按 Overtone/Timbre 规则安装整个包目录（保留 `Alter/`、`default/` 等变体与 JASM 菜单配置，不拆散内部多目录）；
   - 若 `iter_mod_roots` 一个都找不到：报 `NOT_AN_ARCHIVE` 或“压缩包里没有找到 Mod 文件夹”，并保持临时目录清理；
   - 目标相对路径做 `..`/绝对路径拒绝与 `_inside` 检查，防止 zip-slip / 解压路径逃逸。
3. **复制与覆盖**
   - 继续走 `_install_tree`：目标存在先移到 `backup_root / stamp / relative`，再复制；失败回滚旧版本；`InstallReport` 记录 `installed/replaced/errors`。
   - 不把 `.exe` 字母残留在 Mod 目录名里（`stem` 处理）。

### 3.7 与 Timbre / UI 的集成

- **先解压，后碰 Timbre**：
  1. 在 `install_dropped_mods` 里先用轻量、无 CDP 调用的方式拿到 `mods_root`：
     - 直接读取 `%APPDATA%/com.timbre.app/games/wuwa/config.json` 的 `mods_root`（`TimbreClient.game_config_path` 规则）；
     - 缺失再回退现有 `native_mod_service().game_config()` / `wwmi/Mods`；
  2. 解压/根解析/复制全部在后台线程完成后，再调用 `native_mod_service()` 的 `rescan()` → `describe_library()` → `rescan()`；
  3. 避免启动页 `look_at_releases` 更新检查持有 `TimbreClient._lock` 时让拖入安装先在 `native_provision()` 排队；更新检查本身也应改为短超时/不长时间占锁（或使用独立连接/超时）。
- **热导入失败处理**：
  - 文件已经成功落入 `mods_root` 时，报告里区分 `installed` 与 `import_errors`；
  - 状态栏/提示显示“已安装 N 个 Mod；Timbre 热导入失败：…（重启/重扫后生效）”，不要把“文件已装好”说成完全失败；
  - 保留 `STARTUP_LOG` 中 `mod-installer:` 与 `app: 拖入安装 installed=... errors=...` 两条关键日志。
- **UI 状态文案**：
  - `LaunchPage.on_drop_paths` 不再接受 `passwords` 参数；
  - worker 阶段通过线程安全 `_post` 更新：`正在解压：<name>` → `正在安装 Mod：<name>` → 完成/失败；
  - 删除之前 WIP 的 `ask_password`、`needs_password` 重试及 `widgets.ask_password`，不保留密码输入弹框。
- **拖放通道**：继续使用当前 `drop_target.py` + `WM_DROPFILES` 队列/轮询；保持 `ChangeWindowMessageFilterEx` 以支持提权进程接收 Explorer 拖放；保留“只入队、不在 WndProc 调 Tk”的硬规则。Tk 下不需要 JASM 的 OLE `IDropTarget` 辅助通道；如提权/特定系统再出现投递问题再单独立项。

### 3.8 失败原因与用户提示映射

| 原因 | 触发条件 | 建议提示（中文） |
|---|---|---|
| `NOT_AN_ARCHIVE` | 普通 exe（无 overlay 归档魔数）、不支持/损坏的扩展名、找不到任何 Mod 根 | `「<name>」不是可识别的 Mod 安装包；支持 zip/rar/7z、自解压 exe 或 Mod 文件夹。` |
| `WRONG_PASSWORD` | 已用内置密码 `x77syq` 仍提示 `Wrong password?` | `「<name>」使用了不同的解压密码，请自行解压后把 Mod 文件夹拖入。`（不显示内置密码） |
| `CORRUPT` | 7z 报数据损坏/解压中断（非密码/非磁盘满） | `「<name>」压缩包可能损坏或不完整，请重新下载。` |
| `DISK_FULL` | 输出写失败或目标盘剩余 < 64 MiB | `磁盘空间不足：请清理 Mod 库所在磁盘后重试。` |
| `EMPTY_OUTPUT` | 7z 返回成功但目标目录为空 | `「<name>」没有解出任何内容，可能是不完整包或密码不对。` |
| `TOOL_FAILED` | 内置 7z 缺失、被杀软拦截、启动失败或超时 | `内置 7-Zip 无法解压该包（可能被杀软拦截或需要 7-Zip 组件）。` |
| 根解析失败 | 解出内容但没有任何 mod.ini / overtone.mod.toml / model.glb | `「<name>」里没有找到 Mod 文件夹（缺 mod.ini / overtone.mod.toml / model.glb）。` |
| 多文件/忙 | 安装中再次拖入 | `当前有任务进行中，稍后再拖入 Mod。`（保留现有保护） |

---

## 4. 实施阶段与任务清单

### Phase 1：核心归档解压模块（先不动 UI）

1. 新增 `core/archive_extract.py`：密码常量、失败原因枚举/异常、7z 定位、SFX 探测、7z 调用（stdin 关闭/UTF-8/超时/脱敏）、分类器、临时根。
2. 编写单元测试（`tests/test_archive_extract.py`）：
   - SFX 探测：构造最小 PE + ZIP/RAR5/7z overlay 夹具；普通 PE 返回 None；MZ/PE 异常不抛；
   - 分类器：`Wrong password?`（带/不带 password_supplied）、`Cannot open the file as archive`、磁盘满文案/剩余空间阈值、exit 0/1/2；
   - 脱敏：`redact_command` 不出现密码；
   - 7z 调用（mock `subprocess.run`）：stdin=DEVNULL、`-sccUTF-8`、`-p` 参数、stdout/stderr 同时捕获、超时 kill；
   - 临时目录清理（成功/失败/异常五种路径）。
3. 代码检索/测试保证：拖入 exe 永远不会直接执行（只作为 7z 输入路径；无 `os.startfile`/`Process.Start` 等）。

### Phase 2：改造 `mod_installer.py` 与拖入业务

1. 移除 WIP 的密码弹框相关代码（`ask_password`、`needs_password`、`passwords` 参数、`widgets.ask_password`），改为固定密码常量。
2. `install_dropped` 接入 Phase 1：
   - 归档/SFX 统一走 `archive_extract` + 临时目录；
   - 根解析：去包装层 + `iter_mod_roots`；
   - 保留备份/回滚与 `InstallReport` 语义；
   - 日志统一带 `mod-installer:` 脱敏输出。
3. `app.install_dropped_mods`：
   - 先解析 `mods_root`（轻量读取 game config）→ 解压/安装 → 再调 Timbre `rescan/describe_library/rescan`；
   - 拆分文件安装错误与 Timbre 导入错误；
   - 确保后台线程不调用 Tk。
4. `LaunchPage` 拖入文案与阶段提示；`drop_target` 无需改协议，只核对空闲/多文件限制。
5. 完善现有测试 `tests/test_mod_installer.py`（保留旧 zip/文件夹/覆盖备份用例，新增密码、exe、失败原因、日志脱敏、清理用例）。

### Phase 3：随包 7-Zip 与构建

1. 将本地 JASM 的 `Assets/7z/{7z.exe,7z.dll,7-zip.dll}` 复制进仓库 `assets/7z/`（或按项目现有资产策略放置，不入库大文件规则需确认；可用 `tools/` 脚本下载/拷贝）。
2. 修改 `tools/build_payload.py` / `build_portable.ps1` / `build_release.ps1` / `build_overtone_only.ps1`：将 7z 资产打进 `payload/7z/`，并更新 `THIRD-PARTY-NOTICES.md`。
3. 更新 `CLAUDE.md`、`docs/release-notes-0.6.0.md`、测试计数与拖入安装架构说明（内置密码、不弹框、临时目录、SFX 探测）。

### Phase 4：真实桌面 exe 与 GUI 验收

见第 5 节验收清单；必须使用桌面真实 exe + 隔离 `%APPDATA%`/临时 `mods_root`，不污染用户真实 `F:\XXMI\WWMI\Mods`。

---

## 5. 测试与验收清单

### 5.1 单元测试（目标）

- [ ] `ARCHIVE_PASSWORD == "x77syq"` 常量存在且唯一；密码不写入 `InstallReport`、异常 `str()`、日志、诊断 JSON。
- [ ] SFX 探测：正常 PE 拒绝；PE+ZIP/RAR5/RAR4/7z overlay 正确识别 kind/offset；截断/不存在/不可读返回 None。
- [ ] 7z 命令：stdin DEVNULL、`-sccUTF-8`、`-p<password>`、`-y`、`-o`、无 shell；命令行日志为 `-p***`。
- [ ] 失败分类：WrongPassword / NotAnArchive / DiskFull / Corrupt / ToolFailed / EmptyOutput 全覆盖。
- [ ] 临时目录：成功、失败、异常、取消都会清理；不会删除其他 GUID 目录。
- [ ] 归档根解析：zip 单根、zip `Mods/` 包装、文件夹 Mod、覆盖备份、无 Mod 报错、`.JASM_ModConfig.json` 包、单子目录多层包装。
- [ ] 拖放通道回归：`tests/test_drop_target.py` 全部通过（WndProc 只入队、不调用 Tk）。

### 5.2 真实桌面样本验收（隔离环境）

隔离要求：

- 临时 `%APPDATA%` / `%LOCALAPPDATA%`；
- 预置临时 `com.timbre.app/games/wuwa/config.json` 的 `mods_root` 指向临时目录（禁止写真实 `F:\XXMI\WWMI\Mods`）；
- 记录真实 Mod 库目录列表，验收前后必须完全一致。

验收样本：

1. **桌面加密 7z SFX**：`C:\Users\WINDOWS11\Desktop\心月狐-余烬之夜降临（修复版） by 혐끼선봉자.exe`
   - 真实拖放（Explorer 鼠标拖拽或经生产 WndProc 的 `WM_DROPFILES`）到启动器；
   - 自动使用 `x77syq` 解压，不弹任何密码输入框，不产生挂起的 `7z.exe`；
   - 解压/根识别后写入临时 `mods_root`，Timbre `rescan`/`describe_library` 成功；
   - 启动日志出现 `mod-installer: 心月狐-余烬之夜降临（修复版） by 혐끼선봉자.exe 完成 installed=... errors=0` 与 `app: 拖入安装 installed=... errors=0`；
   - 日志/异常/状态栏/诊断包中搜索 `x77syq` 结果为 0；
   - 临时工作目录无残留。
2. **桌面/本地 Bandizip SFX**：`F:\BaiduNetdiskDownload\...\wu武器\不归孤军-信念.exe`（嵌入 Bandizip 注释但同样密码 `x77syq`）
   - 解压出 `sheath/`、`sword/` 两个 Mod 根并正确安装；隔离库有对应 `mod.ini`。
3. **普通程序 exe**：桌面 `Firefox.exe` 拖入 → 快速失败并提示“不是可识别的 Mod 安装包”，绝不执行、绝不把 PE 节当文件安装。
4. **错误密码样本**（测试时用 7z 生成一个其他密码的小包）→ 快速返回“密码不同/自行解压”提示，不挂起、不留临时文件。
5. **大盘/慢盘/空包/损坏包**：构造空归档、损坏归档和 mock 磁盘满分类，提示与清理正确。
6. **回归**：普通 zip、文件夹 Mod、已存在 Mod 备份覆盖、拖入多文件、拖入时正在安装的拒绝路径。

### 5.3 退出与日志验收

- `last-run.json` / `startup.log` 无未捕获异常；退出后无遗留隐藏 Timbre、无遗留 `7z.exe`、无 `WuWaLauncher_TMP` 残留；
- 诊断包检查不包含密码；
- 真实 GUI smoke + 单元测试全量通过；发布前按项目规则再打一次便携包做真实启动验收（若需要发版）。

---

## 6. 风险与未决项

| 风险/问题 | 处理建议 |
|---|---|
| 随包 7-Zip 版本/许可证/是否入库 | 参考 JASM `Assets/7z`（24.09）或使用系统已有 26.06 作为开发回退；更新 `THIRD-PARTY-NOTICES.md`；按仓库 `.gitignore` 确认二进制资产策略（可放 `assets/7z` 但需确认能否入库） |
| 大包解压耗时与进度 | 后台线程 + 阶段文案；可后续读取 7z `-bsp1` 百分比，但先保证不卡 UI、不挂死 |
| 解压跨卷复制耗时 | Phase 1 先做同卷 `WuWaLauncher_TMP`；是否改为 move/rename 优化可在性能阶段追加 |
| 心月狐这类 `.JASM_ModConfig.json` 多目录包在 Overtone/Timbre 中的根判定 | 按 `iter_mod_roots` 现有规则（顶层 JASM 包作为整体根）验收；如实际游戏不识别 Alter/default 变体，再决定是否展开为多个 Mod（本计划先不改变语义，用真实包实测） |
| Timbre 更新检查占锁 | 把提取 `mods_root` 与 Timbre 导入拆分；必要时缩短 `look_at_releases` 锁持有或为更新检查使用独立连接 |
| 密码常量维护 | 按用户确认统一 `x77syq`；仅在常量一处维护，失败时给出“自行解压拖文件夹”出路，不做输入框/密码簿 |
| 安全软件拦截内置 7z | `TOOL_FAILED` 明确提示；随包固定副本而非临时下载 |
| 现有 WIP 工作区改动 | 正式实施前撤回 `ask_password`/`needs_password` WIP；保留已验证的 `stdin=DEVNULL`、分类器等思路进新模块 |

---

## 7. 参考位置索引

- JASM：
  - `F:\Projects\JASM\src\GIMI-ModManager.WinUI\Services\ModHandling\ModArchivePassword.cs`
  - `F:\Projects\JASM\src\GIMI-ModManager.Core\Services\DragAndDropScanner.cs`
  - `F:\Projects\JASM\src\GIMI-ModManager.Core\Helpers\SfxPayloadDetector.cs`
  - `F:\Projects\JASM\src\GIMI-ModManager.Core\Helpers\ArchiveExtractionClassifier.cs`
  - `F:\Projects\JASM\src\GIMI-ModManager.Core\Helpers\ModPackageRootResolver.cs`
  - `F:\Projects\JASM\src\GIMI-ModManager.WinUI\Services\ModHandling\ModDragAndDropService.cs`
  - `F:\Projects\JASM\src\GIMI-ModManager.WinUI\ViewModels\CharactersViewModel.cs`
  - `F:\Projects\JASM\src\GIMI-ModManager.WinUI\Assets\7z\`
- wuwa_launcher：
  - `src/wuwa_dx12_launcher/core/mod_installer.py`
  - `src/wuwa_dx12_launcher/core/drop_target.py`
  - `src/wuwa_dx12_launcher/app.py`（`install_dropped_mods`）
  - `src/wuwa_dx12_launcher/gui/launch_page.py`（`on_drop_paths` / `_drop_done` / `_drop_failed`）
  - `src/wuwa_dx12_launcher/core/overtone_mods.py`（`iter_mod_roots`）
  - `src/wuwa_dx12_launcher/core/timbre_service.py` / `timbre_client.py`
  - `tests/test_mod_installer.py`、`tests/test_drop_target.py`

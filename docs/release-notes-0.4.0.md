# 鸣潮 DX11 / DX12 三模式启动器 v0.4.0

发布日期：2026-11-29

## 修复：Overtone 模式下 WWMI / JASM 的 Mod 开关无效

现象：在 `XXMI\WWMI\Mods` 里给 Mod 文件夹加/去 `DISABLED_` 前缀，DX11 生效，
Overtone 完全不变；JASM（Just Another Skin Manager）里关掉的 Mod 在 Overtone
里照样显示，打开也一样没反应。

原因：

- WWMI 的 `d3dx.ini` 用 `exclude_recursive = DISABLED*` 让 3DMigoto 跳过被停用
  的 Mod，前缀是 3DMigoto 的约定；
- Overtone 不读这条约定，它只画 `overtone.profile.toml` 里 `[drawn] selected`
  列出的 Mod，按每个 Mod `overtone.mod.toml` 的 `id` 匹配；
- 所以改名对 Overtone 没有作用，被停用的 Mod 只要还留在 profile 里就会继续加载
  （本机实测：文件夹已改成 `DISABLED_…`，profile 里仍激活）。

## 新增：Mod 管理窗口与文件夹 / profile 双向桥接

- 新增 `core/overtone_mods.py`：
  - 扫描 Overtone 库（默认取 `%APPDATA%\Overtone\settings.ini` 的
    `[Game.wuwa] Library=`，回退 `WWMI\Mods`），识别已转换的 Mod（有
    `overtone.mod.toml`）和只有 `.JASM_ModConfig.json` / `mod.ini` 的未转换 Mod；
  - 把文件夹的 `DISABLED_` 前缀作为唯一状态，重写 profile 的 `[drawn] selected`；
  - 只替换 `selected` 数组内容并递增 `serial`，注释与 `[preset.*]` 原样保留；
  - 写入前备份到 `<库>\.overtone\backups\overtone.profile.toml.<时间戳>`；
  - 检测 profile 在读写之间被 Overtone 改动时自动重试，避免覆盖游戏内操作。
- 新增「Mod 管理」窗口（主界面 / 便携界面）：
  - 每个 Mod 一个开关，拨动即改文件夹前缀并同步 profile；
  - 「从文件夹同步（JASM）」按文件夹状态覆盖 profile；
  - 「全部启用 / 全部停用」批量处理，只写一次 profile；
  - 显示“未入库”“待同步”“仍被 Overtone 激活”等状态；
  - 可勾选“启动 Overtone 前自动按文件夹前缀同步 profile”。
- 启动 Overtone 前自动同步（`--switch overtone`、界面「开始游戏」都走这里）；
  同步失败只提示，不阻断启动。
- 启动器窗口打开期间常驻文件夹监视（`OvertoneModWatcher`，每秒比对一次 Mod 根目录，
  改名后等 0.8 秒稳定再写）：JASM 桌面浮窗（Ctrl+Alt+J）勾选后 1–2 秒内写入
  profile，Overtone 热重载，游戏内立即生效。启动器关闭时无监视，改动在下次
  用启动器进 Overtone 时同步。
- 新增 `overtone_library` / `overtone_sync_mods` 配置项（后者同时控制启动前同步
  与运行期监视，默认开）。

## 新增：Overtone 的 F7 按键菜单

JASM 的 F7 菜单靠 3DMigoto 的 `JASM_Menu.ini` + 自定义 shader 绘制，Overtone 不
加载 3DMigoto，所以它在 Overtone 下不存在。新增启动器侧 F7：

- `core/overtone_options.py` 读取每个已转换 Mod 的 `overtone.mod.toml` 里
  `[option.<name>]`（`key`、`choices`、`default`、`on.show`），并把 3DMigoto 按键
  写法（`F7`、`[`、`'`、`Up`、`Numpad4`、`Alt+R`、`VK_1`）映射为 Windows VK；
- `gui/key_menu.py` 是一个置顶小窗：F7 开/关，按 Mod 分组列出选项，点击用
  `SendInput` 把原按键发给游戏，由 Overtone 自己切换；
- 只列出 `[drawn]` 里激活且文件夹未停用的 Mod；没有 `key` 的选项显示“无按键”；
- 只在 `Win64\dxgi.dll` 是 Overtone 时启用热键，DX11 下 F7 仍留给 JASM；
- 发送前把游戏切到前台，发完把焦点还给菜单；启动器非管理员时菜单提示
  「以管理员重启」（UIPI 会挡下跨权限 SendInput）；
- Overtone 可能已注册 F7（默认 Close-up fade），`RegisterHotKey` 失败时退回
  `GetAsyncKeyState` 轮询，并只在游戏/启动器/菜单前台时响应。

### F7 与 Overtone 的 Close-up fade 冲突

Overtone 默认把 `FadeKey` 绑到 F7，并在启动时全局注册，启动器的 `RegisterHotKey`
会拿到 1409（已注册）。运行时的设置在
`%APPDATA%\Overtone\settings.ini` 的 `[Runtime.wuwa]` 段（`NoProximityFade=1`
就是运行时自己写进去的）；`Win64\overtone.settings.json` 只是 schema/默认值表，
运行时并不读它（实机日志 `settings: every one default` 证实）。

- `overtone_mode.ensure_fade_key_free()` 直接改 `settings.ini`：只把
  `[Runtime.wuwa]` 里仍是 `F7`/`VK_F7` 的 `FadeKey` 改为 **Shift+F7**；
  用户自定义的键不动，其他键、段和文件 CRLF 原样保留；
- 启动器一看到 `Win64\dxgi.dll` 是 Overtone 就执行（不等启动游戏），Overtone
  每次启动前再确认一次；
- 已在运行的这局仍持有旧注册，重进游戏或在 Overtone 覆盖层 Settings → Keys
  手动改一次即可；之后 F7 只开菜单。

已知边界：

- 没有绑定按键的选项无法从外部触发（Overtone 没暴露变量写入接口）；
- 当前选项值不可读，菜单显示的是“按什么键切换什么”，效果在游戏内看；
- 按 F7 可能同时切换 Overtone 的近距虚化，到 Overtone 覆盖层 Settings → Keys
  改掉 Close-up fade 即可。

## JASM 安装后同步到 Overtone 库（Timbre intake）

现象：JASM 浮窗装完新 Mod，Overtone Home/Wardrobe 不立刻出现；两边 Mod 数量不同。

原因（实机日志确认）：

- JASM/XXMI 只把 Mod 文件夹复制进 `F:\XXMI\WWMI\Mods`，**不会**运行 Overtone 的
  导入器；
- Overtone 只显示 Timbre **描述**过的 Mod（转换后的 `overtone.mod.toml`）；Timbre
  只在启动时做 intake（日志 `intake taking in ...` / `took 11 drops in: 3 described`）；
- RabbitFX、隐藏 UID 这类没有可描述网格的前置会被 Timbre 标
  `nothing describes it`，Overtone 永远不列，所以两边数量不会相等。

新增 `core/overtone_import.py` 和「Timbre 导入」按钮：

- 扫描库里没有 `overtone.mod.toml` 的 Mod 根目录；
- 启动 Timbre（已运行则先确认重启，因为它只在启动时 intake），最小化窗口；
- 等待新的 `intake ... took` 行，最多 120 秒，重新统计库内描述数；
- GUI 在 Mod 管理窗口显示未入库数量并给出导入结果；CLI：
  `--mods-import [--restart-timbre] [--timbre-exe 路径]`；
- 导入后到 Overtone Home 点 **Read the library again**，或重进游戏。

## 原生控件面板入口

Overtone 的 Home 覆盖层自带每个 Mod 的 controls 面板（`dxgi.dll` 字符串：
`Show its controls (Right)`、`switch/slider/look`、`Next key/Back key`、`Key: …`），
游戏内 D3D12 绘制，点击约 1 帧生效。启动器 F7 菜单新增绿色按钮
「打开 Overtone 原生覆盖层」：发送 `Home` 后自动收起外部菜单，进入
Wardrobe（Ctrl+1）→ 选中 Mod → → 展开 `Show its controls`。

外部 F7 菜单保留为备用；原生面板是延迟最低的路径，不需要自建覆盖层 DLL。

## 关于 JASM 的两套“浮窗”

按 `F:\Projects\JASM` 源码确认：

- **桌面浮窗**（`OverlayWindow`，Ctrl+Alt+J）是独立的 WPF 置顶窗口；勾选走
  `CharacterModList.ToggleMod` → 文件夹加/去 `DISABLED_` 前缀，然后给前台游戏发
  F10。它不写 Overtone 的 profile，Overtone 的 F10 又只按 profile 重载，所以只靠
  JASM 勾选对 Overtone 无效。本次新增的文件夹监视补上了这一段。
- **游戏内菜单**（`JASM_Menu.ini` + `JASM_Menu/`，F7）由
  `InGameMenuGenerator` 生成，靠 3DMigoto 的 `[Key*]`、`[Present]` 和自定义 shader
  运行；Overtone 不加载 3DMigoto，所以勾选“游戏内 Mod 菜单”在 Overtone 下不会出现，
  只有 DX11/XXMI 能用。
- JASM 自带的 `Start Wuthering Waves (XXMI)` 命令启动的是 XXMI/WWMI（DX11），
  不是 Overtone；Overtone 模式要用本启动器启动。

## 命令行

```powershell
wuwa-dx12-launcher --mods                 # 列出 Mod、文件夹状态、Overtone 激活状态
wuwa-dx12-launcher --mods-sync            # 按文件夹前缀同步 profile
wuwa-dx12-launcher --mod-disable "名字"    # 加 DISABLED_ 前缀并移出 profile
wuwa-dx12-launcher --mod-enable "名字"     # 去前缀并写回 profile
wuwa-dx12-launcher --overtone-library D:\Overtone\Mods
wuwa-dx12-launcher --no-mod-sync          # 本次启动不自动同步
```

`--mod-*` 的名称支持完整相对路径、文件夹名或唯一的名称片段；不唯一时会列出候选。
GBK 控制台遇到韩文/特殊字符时自动退回 ASCII JSON，不再因编码中断。

## 注意

- Overtone 覆盖层里的临时开关不写文件夹前缀，下次通过启动器启动时会被文件夹状态
  覆盖；想长期保留请用「Mod 管理」或 JASM 改文件夹后再点同步。
- 没有 `overtone.mod.toml` 的 Mod 尚未被 Overtone 转换（常见于 RabbitFX 等前置），
  开关只对 DX11/JASM 生效，窗口里标记为“未入库”。
- `[preset.*]` 预设只做显示，不参与启用判定；同步不会修改它。

## 验证

- 全量测试 207 项通过（新增 `tests/test_overtone_import.py` 6 项：未描述 Mod 扫描、
  Timbre 路径查找、导入报告；`tests/test_overtone_mods.py` 22 项：profile 解析、
  前缀同步、CJK/引号往返、批量开关、重命名冲突、写失败回滚、库发现、文件夹监视；
  `tests/test_overtone_options.py` 14 项：按键映射、option 解析、激活 Mod 筛选、
  发送事件批次与权限/窗口错误；`tests/test_overtone.py` 新增 3 项：settings.ini
  FadeKey 迁移、自定义键保留、CRLF/其他段保留）。
- 真机只读检查：`--mods` 正确列出 15 个 Mod，并指出 3 个“前缀与 profile 不一致”。

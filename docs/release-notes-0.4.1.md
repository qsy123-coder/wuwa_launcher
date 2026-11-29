# 鸣潮 DX11 / DX12 三模式启动器 v0.4.1

发布日期：2026-11-29

## Overtone 不加载 ReShade（DX11 / DX12 不变）

只改 Overtone 模式：

- payload **仍按原样内置 ReShade**（`WWMI\reshade\d3d12.dll`、`dx12\dxgi.dll`），
  DX11 / DX12 的行为、滤镜和检测都不变；
- Overtone 模式强制不链式加载：切换 Overtone 时移除 `Win64\dxgi.reshade.dll`，
  `OvertoneLauncher` 不再写 `ReShade.ini`、不再应用滤镜；
- 设置页的两个 Overtone 链式选项已灰掉；`reshade_overtone_chain` 默认 `false`；
  旧配置里的 `true` 也不会让 Overtone 再加载 ReShade；
- `--no-reshade-chain` / `--no-reshade-light` 现在只是兼容旧脚本的空操作。

## Overtone：干净机器自动建立库

Overtone 只在 `%APPDATA%\Overtone\settings.ini` 的 `[Game.wuwa] Library=` 指向的库
里找 Mod。这个文件是 Timbre 写的；只装了启动器的干净机器没有它，Overtone 会
“0 mods drawn”。现在切换/启动 Overtone 前会自动：

- 建 `%APPDATA%\Overtone\settings.ini`（没有时）或补齐缺失的 `Library`/`Install`/
  `Organize`（不覆盖 Timbre 已配置的有效库）；
- 在库目录建一个空的 `overtone.profile.toml`（没有时）；
- 启动状态里报告“库 N 个 Mod / M 个已描述”。

如果库里有 Mod 但 `M=0`，说明 Timbre 还没做 intake：用「Mod 管理 → Timbre 导入」，
或在有 Timbre 的机器上导入后把整个 Mods 目录（含 `overtone.mod.toml` 和 `.overtone`）
复制过去。没有描述的 Mod，Overtone 永远不会画。

## JASM 新装 Mod 与 Overtone Home 不同步

诊断（PC212-4-010，22:39）显示：Overtone 运行正常，`穗穗` 已经在画，但 JASM 新装
的 Mod 不在 Overtone 库里。

原因：启动器高级设置用的是默认的便携路径 `data\XXMI\WWMI`，JASM 自己的
`ModsFolderPath` 却是 `C:\XXMI\WWMI\Mods`。bootstrap 只把这个旧目录**一次性**
复制进便携库，之后 JASM 新装/启停都发生在 `C:\XXMI`，Overtone 一直看的是那份
旧副本。

0.4.1 修正：

- 从 `%LOCALAPPDATA%\JASM\ApplicationData_WuWa\LocalSettings.json` 读取
  `ModManagerOptions.ModsFolderPath`（兼容嵌套 JSON 字符串）；
- 启动器打开时、以及启动 Overtone 前，如果当前 Overtone `Library` 是启动器的
  一次性副本（当前 WWMI 的 `Mods` 或便携 `data\XXMI\WWMI\Mods` 都算），就改成
  JASM 的 Mods 目录；Timbre 已配置的其它有效库不覆盖；
- 只改启动器高级设置里的 WWMI 路径**不会**改写 Overtone 的 `Library`；需要启动
  0.4.1 新包让上面的同步执行。游戏已经开着时，必须重进游戏 Overtone 才会读新库；
- profile 同步与文件夹监视都改用 JASM 的目录，JASM 新装/启停立即进入 Overtone 库；
- **描述仍由 Timbre 的 intake 生成**：新 Mod 若没有 `overtone.mod.toml`，
  Overtone Home 仍不会列出；启动状态会显示 `N 个 Mod / M 个已描述`，
  M 小于 N 时用「Mod 管理 → Timbre 导入」，或在有 Timbre 的机器导入后把整个
  Mods（含 `.overtone`）复制过去；
- 新 Mod 出现后，在 Overtone Home 点 **Read the library again**（或重进游戏）。
- 诊断包新增 `config/JASM-settings.json`。

## 诊断包补充

`--diagnose` / 界面「导出诊断」现在会收集：

- `%LOCALAPPDATA%\Overtone\wuwa\overtone.log`（Overtone 自己的 run 记录、加载了几个 Mod）
- `%LOCALAPPDATA%\Overtone\timbre.log`（intake 结果）
- `%APPDATA%\Overtone\settings.ini`
- 库目录的 `overtone.profile.toml`、`.overtone\library.toml`

之前 PC212-4-010 的诊断包里没有这些文件，只能从 ReShade 日志推断 Overtone 已注入。

## 关于 PC212-4-010 “Overtone 没生效”

诊断结论：

- Overtone 运行时**确实注入了**：0.4.0 的 `Win64\ReShade.log` 明确写着 ReShade 从
  `dxgi.reshade.dll` 加载进 `Client-Win64-Shipping.exe`，这条链只有 Overtone
  宿主会加载；`mode_status.overtone_deployed=true`。0.4.1 起 Overtone 不再链
  ReShade，这条日志不会再出现。
- 没有效果是因为库为空：`data\XXMI\WWMI\Mods` 只有
  `DISABLED_穗穗-月夜v3.6.2（0）by nom` 和 `0` 两个目录，没有任何
  `overtone.mod.toml`；那台机器没有 Timbre，也没有 Overtone 的 settings.ini。
- 0.4.1 会为它建立库和 profile，并在启动时提示“0 个已描述”；按上面的 Timbre
  步骤导入后才会绘制。

## F7 / 菜单

保持 0.4.0 的最终行为：**F7 = Overtone 近距虚化**，菜单用 Overtone 原生
Home → Wardrobe（Ctrl+1）→ 选中 Mod → → `Show its controls`；外部 F7 菜单
默认关闭（`overtone_key_menu=false`）。

## 验证

- 全量测试 215 项通过。
- 0.4.1 包不再含 `payload\XXMI\WWMI\reshade\d3d12.dll`、`payload\dx12\dxgi.dll`。
- 包里仍有 `payload\overtone\` 四个运行时文件。

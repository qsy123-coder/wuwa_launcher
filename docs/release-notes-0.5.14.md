# 鸣潮 DX11 / DX12 三模式启动器 v0.5.14

发布日期：2026-12-05

本版包含两件事：修复 0.5.12 之后「有些 Mod 没导入成功、游戏里提示要用
Timbre 更新 Overtone」的问题，并提供可选的**跟随官方 Overtone/Timbre**模式。

## 一、修复：新版 26.1201 写的 format 66 挡住整个库

0.5.11 锁死 Timbre 自更新之前，官方 Timbre 26.1201 已经把库重写成新一代：

- `overtone.mod.toml`（含 `.overtone/base` 副本）为 `format = 66`；
- `.overtone/import.toml` 为 `derive = 374`；
- 库根 `.overtone/library.toml` 为 `description = 66 / derive = 374`。

固定的 Overtone/Timbre 26.1130.2 读 63，于是：

```
newer    wuwa: this build leaves the library alone: a newer build wrote
         this library (description 66, this build's 63)
intake   ... the description states format 66, which a newer build wrote;
         this build reads format 63
```

而 0.5.12 把 `format >= 63` 当成已描述，这 14 个 Mod 永远不再导入。

修复：

- 只有 `format = 63` 算已描述；43 / 66 都重新交给 Timbre；
- 启动导入前把 66 的描述与 374 的 import 状态改名成 `*.newer-<时间戳>.bak`
  （保留在原地可手动回滚），再把 `library.toml` 降回 `63 / 361`；Timbre
  启动失败会自动改回；
- 影子导入在暂存库清掉这些文件，写回按 Timbre 实际写出的相对路径落盘，
  安装包里的 `<包>\Mods\<角色>\` 嵌套结构不再写错层；
- 描述仓库不再保存/恢复 66；JASM 安装包识别为包装目录，真正的 3DMigoto
  目录才是 Mod 根；
- 重描述生成的新 `id` 由 profile 的 `[drawn]` 与 `[preset.*]` 按 `was`
  路径自动跟随，选择和穿搭预设不会丢。

实测（真实 Timbre 26.1130.2）：单个 328 MB Mod 在影子库 `1 described`，
写回 `format = 63 / derive = 361`，旧 id → 新 id 正常衔接。

## 二、新增：跟随官方 Overtone/Timbre（可选）

默认仍是钉死的 26.1130.2 汉化版。想跟着官方版本走：

- 高级设置 → 路径 → 勾选 **跟随官方 Overtone/Timbre**；
- 或命令行 `--overtone-official`；
- 设置保存在 `data\config.json` 的 `"overtone_official"`。

开启后：

- 四件套每次启动从 `%APPDATA%\Overtone\payload` 重新暂存，官方 Timbre
  自更新到哪一代就部署哪一代，不再校验固定 SHA-256；
- `dxgi.dll` / `d3d12.dll` 改用宿主内嵌的 `by overtone` / `overtone.log`
  特征识别（版本无关），状态里的版本号也从宿主读取（如 `26.1201.0`）；
- 描述子系统信任官方代：任何已存在的 `overtone.mod.toml` 都算已描述，
  不移开新版文件、不修改 `.overtone\library.toml`；
- 启动器不再自动运行 Timbre（官方 Timbre 自己负责 intake 与升级）；
  如果仍想用「Mod 管理 → Timbre 导入」，需要在 `data\config.json` 把
  `"timbre_exe"` 指向官方 `timbre.exe`（带 `overtone-releases` 自更新仓库的
  那个）；指向便携包自带的 26.1130.2 会被拒绝并给出提示；
- 游戏运行中的影子导入停用（Frida 护栏的 RVA 只对钉死版有效），只保留
  profile 热同步；桥接进程通过 `--bridge-official` 继承同一模式；
- 语言仍按系统写入 `[Overtone] Language=zh-CN`。官方 26.1201 的
  `overtone.settings.json` 已带 `translations.zh-CN`，宿主也带
  `en zh-CN ko ja de fr es` 语言表；中文显示以进游戏实测为准。

代价：游戏运行中新装的 Mod 需要重启后由官方 Timbre 导入；如果官方某版
再改描述格式，自动导入与计数以官方 Timbre 为准。

取消勾选即可回到默认模式：下一次启动会重新部署 26.1130.2，并把 66 描述
自动修回 63。

## 升级与验证

- 关闭游戏 / 旧启动器 / Timbre，把新便携包整目录覆盖到原目录（`data\` 保留）；
- 默认模式：启动一次 DX12 Overtone，状态栏会显示移开与重描述进度；
  `%LOCALAPPDATA%\Overtone\timbre.log` 不再出现 `this build leaves the
  library alone`；
- 官方模式：勾选后启动，Win64 四个文件应与 `%APPDATA%\Overtone\payload`
  一致；`overtone.log` 首行 `by overtone 26.1201.0`（或当时官方版本）。

回滚：

- 描述：Mod 目录里的 `*.newer-*.bak` 改回原名；
- 库标记：`Mods\.overtone\library.toml.before-*.bak`；
- profile：`Mods\.overtone\backups\overtone.profile.toml.<时间戳>`；
- 官方模式切回默认：取消勾选，启动器会重新钉回 26.1130.2。

## 测试

- 321 个单元测试全部通过（0.5.13 的 10 个回归 + 本版官方模式 7 个：
  信任 66、库标记不动、宿主特征识别、版本读取、payload 每次重新暂存、
  官方计数、官方 verify 只查存在性）。

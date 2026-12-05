# 鸣潮 DX11 / DX12 三模式启动器 v0.5.13

发布日期：2026-12-05

本版修复 0.5.12 之后「有些 Mod 没导入成功，游戏里提示要用 Timbre 更新
Overtone」的问题。

## 现象

- 启动器显示库里有 N 个 Mod，但只有个别能画；游戏衣柜里其余 Mod 报
  `a newer build wrote this` / `this build reads format 63`。
- `%LOCALAPPDATA%\Overtone\timbre.log` 里：

  ```
  newer    wuwa: this build leaves the library alone: a newer build wrote
           this library (description 66, this build's 63)
  intake   ... the description states format 66, which a newer build wrote;
           this build reads format 63
  ```

## 原因

0.5.11 已经锁死 Timbre 自更新，但那次锁定生效之前，Timbre 26.1201 已经把
整个库重写成新一代：

- 每个 Mod 的 `overtone.mod.toml`（含 `.overtone/base/` 里的副本）变成
  `format = 66`；
- `.overtone/import.toml` 变成 `derive = 374`；
- 库根的 `.overtone/library.toml` 标成 `description = 66 / derive = 374`。

启动器固定使用 Overtone/Timbre 26.1130.2（读 `format 63 / derive 361`）。
于是：

1. 运行时认为「库是新版写的」，整库只读；
2. Timbre 26.1130.2 拒绝覆盖新版的描述，无法自己修；
3. 0.5.12 的判断是 `format >= 63` 就算已描述，于是这 14 个 Mod 被当成
   「不用导入」，永远不会再进 Timbre。

## 修复

- **旧版判断收紧**：只有 `format = 63` 才算已描述；43（更旧）和 66（更新）
  都重新交给 Timbre。
- **启动导入前移开新版文件**：把 `format > 63` 的 `overtone.mod.toml`
  （含 `.overtone/base` 副本）与 `derive > 361` 的 `.overtone/import.toml`
  改名为 `*.newer-<时间戳>.bak`，再把 `.overtone/library.toml` 的标记降回
  `description = 63 / derive = 361`。Timbre 随即可正常接管整库并重写描述。
  改名后的旧文件留在原地，手动改回文件名即可回滚；Timbre 启动失败时启动器
  会自动改回。
- **影子导入**（游戏运行中的热导入）在暂存库里清掉这些新版文件再交给
  Timbre；写回时按 Timbre 实际写出的相对路径落盘，安装包里的
  `<包>/Mods/<角色>/` 嵌套结构不再被写到外层。
- **描述仓库**不再保存/恢复 `format > 63` 的描述，避免把 66 又搬回来。
- **JASM 安装包**（带 `.JASM_ModConfig.json`、真正的 Mod 在 `Mods\<角色>\`
  下）不再被当成 Mod 根，改为识别里面的 3DMigoto 目录；嵌套 Mod 也因此能
  正常入库、计数、画出来。
- **新 id 跟随**：Timbre 从头描述会给 Mod 生成新的 `id`。profile 的
  `[drawn]` 和所有 `[preset.*]` 会按 `was` 路径把旧 id 换成新 id，保住
  用户的选择、穿搭方案和部件状态，不会因为重新导入被清空。

## 升级与使用

1. 关闭正在运行的游戏、Timbre 和旧启动器；
2. 把新版便携包**整目录覆盖**到原来的便携目录（`data\` 保留）；
3. 正常选「DX12 Overtone」启动一次。首次启动会在开始游戏前自动完成：

   - 移开新版描述/状态（约 40 个文件，瞬间完成）；
   - 降低库标记；
   - 用自带 Timbre 26.1130.2 重新描述受影响的 Mod（视 Mod 大小约
     30–120 秒，状态栏会显示进度）；
   - 按 `was` 路径把 profile 里的旧 id 换成新 id。

4. 进入游戏后衣柜里 14 个 Mod 应恢复，`%LOCALAPPDATA%\Overtone\timbre.log`
   不再出现 `this build leaves the library alone`。

## 回滚

- 被移开的描述：Mod 文件夹里 `overtone.mod.toml.newer-*.bak`、
  `.overtone\base\overtone.mod.toml.newer-*.bak`、
  `.overtone\import.toml.newer-*.bak`，去掉 `.newer-*.bak` 后缀即可；
- 库标记：`<Mods>\.overtone\library.toml.before-*.bak`；
- profile：`<Mods>\.overtone\backups\overtone.profile.toml.<时间戳>`。

注意：回滚到 66 后旧运行时又会整库拒读，需要同时换回新版 Timbre/Overtone。

## 验证

- 314 个单元测试全部通过（新增 10 个回归：新版描述判定、移开/还原、
  影子暂存清理与嵌套写回、描述仓库拒绝 66、桥接待导入、安装包识别、
  profile id 跟随）。

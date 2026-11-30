# 鸣潮 DX11 / DX12 三模式启动器 v0.5.0

发布日期：2026-11-30

## 换方案：描述仓库 + 变化检测（不再依赖“事件刚好被看到”）

前几版的共同前提是“新 Mod 出现 / 文件夹改名那一刻，监视器正好看到并处理”。
PC212 的 Overtone 日志暴露了另一个更常见的问题：

```
22:32:19 library character/suisui/穗穗-月夜v3.6.2（0）by nom is selected and no
         description carries its id
22:32:37 library character/aemeath/爱弥斯-星光狐 by Ceeji（567890pz左切换） is selected
         and no description carries its id
```

也就是说，**JASM 启停/重装 Mod 时会把 `overtone.mod.toml` / `.overtone` 弄丢**
（JASM 还在往 Mod 里写 `JASM_Menu` 资源）。Overtone 找不到描述，就不再画——即使
profile 里还选着。重跑 Timbre 每个事件都要几秒，游戏运行中也不安全。

0.5.0 改成两层：

### 1. 描述仓库（`core/overtone_vault.py`）

- 每个有描述的 Mod，把 `overtone.mod.toml` + `.overtone` 存进
  `data\cache\overtone-vault\<路径哈希>\`；同盘时用**硬链接**，不额外占空间；
- 键值按文件夹路径并**去掉 `DISABLED_` 前缀**（启停改名不影响命中）；
- 仓库记录 `mod.ini` / `.JASM_ModConfig.json` 的大小与时间戳：**同目录换新版本**
  时不还原旧描述，交给 Timbre 重新描述，避免“新模型套旧贴图哈希”；
- 描述再次丢失时，直接还原（实测 0.02 秒），不需要 Timbre、不需要重启；
- 库中已删除的 Mod，其仓库条目会被清理。

### 2. 监视器快照加入描述状态（`OvertoneModWatcher`）

快照从“Mod 根目录集合”扩展为每个根的：

```
(路径, 文件夹名, 是否有 overtone.mod.toml, 根目录 mtime, .overtone mtime)
```

因此**原地被擦掉描述**（根 mtime 变化 / `.overtone` 目录变化 / toml 消失）也会触发
一次 reconcile（描述仓库还原 → profile 同步 → Overtone 重载），不再要求文件夹
集合本身变化。

- 启动器打开时（`sync_overtone_library_on_start`）先跑一次仓库：把现有描述存进去，
  把丢失的还原；
- 每次导入成功后也更新仓库；
- 仍然只在文件夹变化时同步 profile，避免每秒覆盖玩家在 Home 里的临时开关；
- 已删除 Mod 的条目在 0.4.9 已能热移除。

## 验证

- 全量测试 242 项通过；新增 `tests/test_overtone_vault.py` 6 项：
  保存/还原、`DISABLED_` 改名命中、**新版本不还原**、无仓库不动作、删除清理。
- 开发机真实库端到端：对 721 MB 的 Mod 执行仓库保存（0.02 s），删除
  `overtone.mod.toml` 和 `.overtone` 后再跑一次，**0.02 s 内原样还原**（toml 与
  `.overtone` 都回来了）。
- 实机预期（PC212）：JASM 启停/重装导致描述丢失后，1–2 秒内
  `startup.log` 出现 `app: 描述仓库恢复了 character/...（无需 Timbre）`，
  Overtone 重新列出该 Mod；Home 里仍可点 **Read the library again** 强制重读。

## 说明

- 描述仓库不能替代 Timbre：**从未描述过**的新 Mod 仍需导入（游戏运行中走影子库，
  见 0.4.8；不在运行时走启动前导入）；
- 如果这版仍不行，请用 0.5.0 复现后导出诊断包；重点看
  `logs/app/startup.log` 里是否有“描述仓库恢复了 …”，以及
  `logs/overtone/overtone.log` 里是否还有 “no description carries its id”。

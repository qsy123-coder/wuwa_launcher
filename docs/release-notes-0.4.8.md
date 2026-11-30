# 鸣潮 DX11 / DX12 三模式启动器 v0.4.8

发布日期：2026-11-30

## 新方案：运行中安装 Mod 不再需要重启游戏

0.4.7 的做法是“运行中只提示、点按钮关游戏再导入”。0.4.8 增加了**影子库热导入**
（`core/overtone_shadow.py`），游戏运行中也能把 JASM 新装的 Mod 描述进 Overtone：

1. 只把**新装的那几个 Mod**硬链接（同盘）或复制到临时“影子库”；
2. 用隔离的 `APPDATA`/`LOCALAPPDATA` 启动便携包自带的 Timbre：
   - 影子 `settings.ini` 的 `Library` 指向影子库、`Organize=0`；
   - 复制真实 `%APPDATA%\Overtone\payload` 与 `payload.ini`，保证离线可用；
   - Timbre 只读写影子库，**从不打开实时库和 `overtone.profile.toml`**；
3. Timbre 在影子里生成 `overtone.mod.toml` + `.overtone`，把它们拷回实时 Mod 目录；
4. 监视器随后按文件夹前缀重写 `[drawn] selected`，Overtone 监听库和 profile
   变化，游戏内 Home 立即重读——**不需要重启**。

实测（开发机，721 MB 的 Mod，非管理员）：`Timbre 2.6 秒完成 intake`，
`shadow_intake` 全程 2.2 秒，`overtone.mod.toml` 与 `.overtone` 已拷回，
临时影子库已清理。

与 0.4.6 的区别：0.4.6 让 Timbre 直接跑实时库，Timbre 看不到被游戏占用的文件时
会把它从 profile 里删掉，并超时/占用导入锁。影子库把 Timbre 与实时库隔离，
不会再有这个问题。

## 回退与保护

- 影子导入仍受 `overtone_auto_intake` / `overtone_sync_mods` 控制，并新增
  `overtone_shadow_intake`（默认 `true`，写在 `data\config.json`）；
- Timbre 已经在运行时**不抢**（返回“Timbre 正在运行”，界面提示重启后导入）；
- 影子导入失败（Timbre 启动失败、超时、没生成 `overtone.mod.toml`）时不拷贝任何
  文件，退回 0.4.7 的“点『尝试 DX12 Overtone』关游戏→导入→重启”；
- 游戏没运行时仍用原来的启动前导入（0.5–2.6 秒），不走影子库；
- 新 Mod 目录是 `DISABLED_` 前缀时仍然不会被 Overtone 画，需要先在 JASM /
  「Mod 管理」里启用（启用后监视器会再同步一次）。

## 验证

- 全量测试 235 项通过。新增 4 项：
  - `tests/test_overtone_shadow.py`：影子导入成功后把 `overtone.mod.toml`/
    `.overtone` 拷回实时 Mod、临时目录清理；失败不改实时 Mod；Timbre 运行中拒绝；
  - `tests/test_app_xxmi.py`：游戏运行中优先走影子导入，失败才提示重启导入。
- 本机真实 Timbre 端到端：721 MB Mod、2.2 秒、`described=1`、拷贝回成功。
- 实机预期（PC212）：游戏运行中从 JASM 拖入 Mod → 1–2 秒后状态栏出现
  “正在热导入…”，几秒后“已热导入 1 个新 Mod，Overtone 正在重读库”；
  Home → Wardrobe 即可看到，无需重启。

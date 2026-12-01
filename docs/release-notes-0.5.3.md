# 鸣潮 DX11 / DX12 三模式启动器 v0.5.3

发布日期：2026-12-01

## 结论：游戏运行中新增 Mod 也能即时上屏了

0.5.2 的限制是 Timbre 的硬性检查：只要 `Wuthering Waves.exe` 或
`Client-Win64-Shipping.exe` 在跑，它就拒绝 `intake`（日志里是
`the game is running. Close it first`），所以新 Mod 只能关游戏→导入→重开。

0.5.3 把这条路打通了：

- Overtone 启动成功后，自动拉起一个**独立的隐藏桥接进程**；
- 勾选、取消勾选、删除继续由 JASM 浮窗完成，桥接把文件夹变化写进
  `overtone.profile.toml`，Overtone 自己热重载；
- **新装 Mod** 由桥接在游戏运行时跑一次影子导入：Timbre 以挂起方式启动，
  在它执行第一条指令前，把它映射镜像里嵌入式 wuwa 配置的两个游戏名
  （`start` / `client`）等长改写成不存在的名字，再放行。Timbre 认为游戏
  没开，正常 `intake`；磁盘上的 `timbre.exe` 与哈希完全不变；
- 导入在后台线程执行，**导入期间**勾选/删除仍然即时，不会被 Timbre 卡住。

## 实测（真实 Timbre 26.1114.0，假游戏进程，临时库）

| 操作 | 结果 |
|---|---|
| 新 Mod（121 个文件）从出现到 Overtone Home 可见 | 3.8–4.3 秒 |
| JASM 浮窗勾选 / 取消勾选 | 1.0–1.2 秒 |
| JASM 浮窗删除 | 1.0 秒 |
| Timbre 正在导入时做勾选 / 取消 | 1.0 秒 / 1.3 秒 |
| `timbre.exe` 运行前后 SHA-256 | 不变 |

## 使用方式

1. 正常用启动器启动 DX12 Overtone。
2. 启动器窗口可以关闭（桥接是独立进程，随游戏退出自动结束）。
3. 在游戏内用 JASM 浮窗（Ctrl+Alt+J）安装、勾选、取消、删除 Mod。
4. 想看桥接做了什么：`data\logs\overtone-bridge.log`；Overtone 侧对应
   `%LOCALAPPDATA%\Overtone\wuwa\overtone.log` 的
   `reload the library moved: overtone.profile.toml`。

## 配置

`data\config.json`：

| 键 | 默认 | 说明 |
|---|---|---|
| `overtone_bridge` | `true` | 是否启动后台热更新桥接 |
| `overtone_bridge_interval_ms` | `400` | 轮询间隔，200–2000 |
| `overtone_intake_timeout_s` | `180` | 单次 Timbre 导入超时 |
| `overtone_bridge_idle_hours` | `12` | 无变更时桥接最长保留时间 |

## 失败与回滚

- 日志出现 `timbre_profile_missing`：新版 Timbre 改了嵌入式 wuwa 配置的行，
  新 Mod 热导入会跳过（勾选/删除不受影响）；需要更新 `timbre_guard` 的匹配行。
- 日志出现 `profile_busy`：Overtone 正在写 profile，桥接下一轮自动重试。
- 想完全关掉：把 `overtone_bridge` 设为 `false`，结束
  `WuWaLauncher.exe --overtone-bridge` 进程即可。
- profile 写坏/写乱：从 `<Mod 库>\.overtone\backups\` 取最近一份恢复。

## 仍然不支持

- Timbre 本身无法描述的辅助 Mod（RabbitFX、UID 隐藏等）不会出现在 Home。
- 游戏不是由本启动器启动时，没有桥接进程，等下次用启动器启动才会同步。

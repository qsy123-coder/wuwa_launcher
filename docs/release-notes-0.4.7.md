# 鸣潮 DX11 / DX12 三模式启动器 v0.4.7

发布日期：2026-11-30

## 换方案：游戏运行期间不再跑 Timbre，改为「一键重启导入」

0.4.6 的“运行中热导入”在 PC212-4-036（22:41 诊断包）上证明不可靠：

- 22:32:48 监视器在游戏运行中拉起 Timbre：这次 Timbre 没有打印
  `intake taking in` / `took`，46 秒后超时；期间它把 profile 里月夜、爱弥斯
  当成“no longer in the library”删掉，`[drawn] selected` 变成空；
- 22:33:42 第二次热导入又启动了一个 Timbre，但 `timbre.log` 一行都没有
  （单实例/上一个进程未退干净），它一直占着导入锁；
- 22:33:55 用户点「开始 OVERTONE」，启动前导入被锁拒绝
  （`另一个 Timbre 导入正在进行`），游戏以 `described=1`、空 profile 启动。

根因：Timbre 的 intake 需要独占扫描并整理库，运行中的 Overtone/游戏同时在
读写库与 profile，属于竞态；Timbre 又是单实例，连续启动会静默退出。

0.4.7 改为**成功率高且可预测**的路径：

- **游戏运行中绝不启动 Timbre**。监视器发现未描述 Mod 时只记录并在启动器
  状态栏提示：
  `检测到 N 个新 Mod（…）：点『尝试 DX12 Overtone』会关闭游戏、自动导入后再启动`
  （`Application.live_overtone_intake`）；
- 点「尝试 DX12 Overtone」→ `ModeSwitcher` 先结束游戏，再由启动路径运行
  Timbre（此时游戏已关，库稳定）、同步 profile、重新启动。实测启动前导入
  0.5–2.6 秒完成（22:02、22:30 两次日志）；
- **游戏没运行时**（启动器窗口开着、人在桌面），监视器仍然立即导入，
  下次点开始即可看到新 Mod；
- 已经描述过（有 `overtone.mod.toml`）的 Mod 仍走原来的热同步：改名/启停后
  监视器直接重写 profile，Overtone 热重载，不需要重启；
- 启动路径的 `run_intake(wait=30)` 会等待正在进行的导入，而不是直接跳过；
- Timbre 重启前等待 0.5 秒，避免旧实例没退干净导致新实例静默退出；
- 启动日志新增 profile 同步结果：
  `overtone: profile 同步 写入=… 激活=…/… 启用=… 已描述=…`；若已描述的 Mod
  全部停用会记 `WARNING`，方便定位 `DISABLED_` 前缀问题。

## 验证

- 全量测试 231 项通过。新增 2 项：
  - `tests/test_app_xxmi.py`：游戏运行时 `live_overtone_intake` 不调用
    `run_intake`，只记下待导入 Mod；
  - `tests/test_overtone_import.py`：`run_intake(wait=…)` 会在锁释放后继续
    （启动路径不会被热导入挡住）。
- 实机预期（PC212）：
  1. 运行中从 JASM 拖入 Mod → 启动器状态栏出现“检测到 1 个新 Mod…”；
  2. 点「尝试 DX12 Overtone」→ 游戏关闭 → `startup.log` 出现
     `overtone: 自动导入检查 … 未描述=1`、`自动导入结果 … 新描述=1`、
     `profile 同步 写入=True 激活=…`；
  3. 游戏重启后 Home → Wardrobe 出现新 Mod（`DISABLED_` 前缀需先启用）。

## 说明

- Overtone 只画 `overtone.mod.toml` 已描述的 Mod；JASM 只复制文件，描述必须由
  Timbre 生成，这一步无法在游戏运行中可靠完成。
- 不需要 Timbre 的改动（启停、改名、`DISABLED_`）仍然是真正的热更新。
- 如果以后能做到“游戏内安全导入”，需要 Timbre 提供不整理库的只读描述接口；
  当前版本不再尝试。

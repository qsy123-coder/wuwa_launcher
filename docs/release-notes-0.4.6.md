# 鸣潮 DX11 / DX12 三模式启动器 v0.4.6

发布日期：2026-11-30

## 修复：JASM 浮窗拖入安装 Mod 后，Overtone Home 不热更新

现象（PC212-4-036，2026-11-30 22:05 诊断包）：

- 用 JASM 桌面浮窗拖入安装 `穗穗-琳琅v1.0full（0）by 晨星` 后，
  `C:\XXMI\WWMI\Mods` 里能看到目录（带 `DISABLED_` 前缀），但 Overtone 的
  Home 面板里没有这个 Mod，必须重开游戏；
- 启动日志只有 22:02 启动前那次 `自动导入结果 … 新描述=1`，之后没有任何
  自动导入记录；
- `timbre.log` 只有 22:02 启动前那一次 intake，22:03 之后没有运行过。

原因：

- 启动器的自动 Timbre 导入只在**启动 Overtone 之前**运行；
- 运行期间的 `OvertoneModWatcher` 只做「按文件夹前缀重写
  `[drawn] selected`」，它只认识**已经被 Timbre 描述过**
  （有 `overtone.mod.toml`）的 Mod；
- JASM 拖入安装只复制文件，不会运行 Timbre；因此新目录没有
  `overtone.mod.toml`，Overtone（只列已描述 Mod）自然看不到，profile 同步也
  加不进去；
- 这次 JASM 还把它装成了 `DISABLED_` 前缀。按设计文件夹前缀是唯一开关，
  停用的 Mod 不会进 `[drawn] selected`。

0.4.6 修正：

- `OvertoneModWatcher` 新增 `intake` 回调：窗口打开期间，Mod 根目录集合一有
  变化（新装/改名/删除），先运行 Timbre intake，再按文件夹前缀同步 profile；
  Overtone 监听 profile 与库文件变化，会即时重读，Home 面板不需要重开游戏；
- 只有**当前模式是 Overtone**（`config.mode == "overtone"` 且 `Win64` 为
  Overtone 宿主）才运行热导入；DX11/XXMI 会话不会被整理 Mods；
- `run_intake()` 加进程内互斥锁：启动前导入和热导入同时触发时只跑一个，
  另一个返回“另一个 Timbre 导入正在进行”；
- 热导入写入日志：
  ```
  app: Overtone 热更新：发现 1 个未描述 Mod，运行 Timbre 导入: DISABLED_穗穗-琳琅…
  app: Overtone 热更新导入 新描述=1 仍缺=0 用时=…ms
  app: 新 Mod 已入库但文件夹带 DISABLED_ 前缀，Overtone 不会画；在 JASM 或「Mod 管理」里启用: …
  ```

## 验证

- 全量测试 229 项通过。新增 2 项：
  - `tests/test_overtone_mods.py`：新目录出现时先调用 intake，再写 profile，
    新 id 进入 `[drawn] selected`；
  - `tests/test_overtone_import.py`：互斥锁被占用时第二次 `run_intake()` 直接
    返回，不启动第二个 Timbre。
- 实机预期：游戏运行中从 JASM 浮窗拖入 Mod，约 1–2 秒后启动器日志出现
  “Overtone 热更新…”，Timbre 运行数秒；Home → Wardrobe 重新打开即可看到新
  Mod（若文件夹是 `DISABLED_`，先在 JASM/「Mod 管理」里启用）。

## 注意

- Overtone 仍然不画 `DISABLED_` 前缀的 Mod；这是文件夹状态，不是热更新失败。
- Timbre 描述不了的前置/UI 目录（RabbitFX、ButtonUI 等）会被记入
  `data\overtone-intake.json`，不会每次改动都反复启动 Timbre。
- 游戏已经运行时，Timbre 会整理库目录（`Organize=1`）；Overtone 会跟随文件
  变化重载，若个别机器上 Home 列表仍未刷新，按 Home 里的
  **Read the library again** 即可。

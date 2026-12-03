# 鸣潮 DX11 / DX12 三模式启动器 v0.5.10

发布日期：2026-12-03

## 0.5.9 在真实游戏里失败的原因已定位

0.5.9 的 CDP 方案本身没有问题：打包版 + 无窗口环境实测
`Frida ready gate=True cdp_port=...` → `describe_library written=0 already=4`，
3.3 秒完成并写回 2 个 Mod。用户真实场景的失败是另一个条件：

- 游戏窗口**可见**时，Timbre 的 WebView2 DevTools 页面在 30 秒内没有出现；
- `timbre_cdp.wait_for_page()` 的探测上限正好是 30 秒，于是判定「CDP 不可用」；
- 回退到旧的日志等待路径，而入世界后自动 intake 本来就停在
  `found its install`，最终表现为“没反应”。

0.5.8/0.5.9 的 guard 只做 `ShowWindow(SW_MINIMIZE)`：最小化窗口仍然是
`WS_VISIBLE`，游戏还会自己恢复，Timbre 的窗口一直被盖住。对照所有历史运行：
**成功的 CDP 运行全部是 `hwnd=None`（窗口已隐藏/不存在），失败的运行全部有可见窗口句柄。**

## 0.5.10 的修正

1. `game_window.py` 增加 `hide_game_window` / `keep_hidden` / `show_game_window`：
   intake 期间用 `SW_HIDE` 真正隐藏游戏主窗口，每 0.4 秒重新隐藏；完成后
   `SW_SHOW + SW_RESTORE` 恢复并置前。
2. 隐藏失败（例如桥接没有管理员权限）时记录明确警告，再回退到最小化；
   不再静默走进必然卡住的旧路径。
3. `wait_for_page` 上限从 30 秒提高到 90 秒，并在日志里记录
   `DevTools 页面已就绪 port=... 用时=...s` 或超时原因，方便下一次定位。
4. 其它不变：Frida 进程扫描 hook、入世界检测调用 patch、`describe_library`
   带 `timbre-game: wuwa` 头、影子库写回、profile 同步、Overtone 热重载。

## 验证

- 单元测试：`test_game_window` 用真实 Tk 窗口验证 hide → 不可见 → show → 可见。
- 打包版 + 无游戏窗口：CDP 描述 3.3 秒完成，写回 2 个 Mod。
- 打包版 + 真游戏（进世界、窗口可见）：见下一次实测记录；预期 guard 先
  `游戏窗口隐藏 ...`，随后 `DevTools 页面已就绪`，再 `CDP describe written=...`。

## 说明

- 隐藏游戏窗口需要启动器/桥接以管理员权限运行（正常双击 `WuWaLauncher.exe`
  会自动提权）。如果使用 Standard 版且拒绝 UAC，隐藏会失败，日志会明确写出。
- 隐藏只持续到描述完成（通常 2–10 秒），随后窗口恢复。
- 纯辅助 Mod（RabbitFX、UID 隐藏等）仍然无法被 Timbre 描述。

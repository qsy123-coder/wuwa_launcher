# 鸣潮 DX11 / DX12 三模式启动器 v0.5.10

发布日期：2026-12-03

## 0.5.9 在真实游戏里失败的原因

0.5.9 的 CDP 方案本身没有问题：打包版 + 无窗口环境实测
`Frida ready gate=True cdp_port=...` → `describe_library written=0 already=4`，
3.3 秒完成并写回 2 个 Mod。真实场景的失败是 **Timbre 被提权**：

- 正常启动器/桥接是管理员运行，Frida spawn 出来的 Timbre 继承高完整性令牌；
- WebView2 不支持在提权进程里创建浏览器进程，`msedgewebview2.exe` 一个子进程都没有；
- 因此 DevTools 端口从未监听，`/json` 探测 90 秒也拿不到页面，只能回退到旧的日志等待，
  而入世界后自动 intake 本来就停在 `found its install`。

实测令牌：提权桥接里的 Timbre `TokenElevation=1`、无 WebView2 子进程；
同一个 Timbre 用 explorer 的中完整性令牌启动后 `TokenElevation=0`，
DevTools 页面 **0.55 秒**就绪。窗口可见/最小化只是次要因素——窗口隐藏后提权 Timbre
仍然没有 DevTools 页面；真正卡住的是完整性级别。

## 0.5.10 的架构

1. **提权桥接只做窗口操作**：用 `SW_HIDE` 真正隐藏游戏主窗口（按面积选最大窗口，
   过滤 `MainDialog` 这类小对话框），每 0.4 秒保持隐藏；完成后
   `SW_SHOW + SW_RESTORE` 恢复并置前。
2. **Timbre 交给中完整性 worker**：
   - 提权桥接复制 `explorer.exe` 的中完整性令牌，用 `CreateProcessWithTokenW`
     启动 `WuWaLauncher-Standard.exe --timbre-worker <request.json>`；
   - worker 在非提权进程里跑原来的 Frida guard（进程扫描 hook、入世界检测 patch、
     `describe_library` CDP 调用），WebView2 正常创建；
   - worker 把 `written/already/refused`、日志和耗时写回结果文件，提权桥接读取后
     继续写回 toml、同步 profile。
3. **影子库跨完整性授权**：提权桥接创建的影子库目录默认属于 Administrators，
   中完整性 worker 无法写入。worker 启动前对**一次性影子库**执行
   `icacls /grant:r <当前用户>:(OI)(CI)F` 和 `/setintegritylevel (OI)(CI)M`；
   hardlink 让 live Mod 文件也带上用户自己的普通标签，不影响游戏读取。
4. **窗口与探测**：`wait_for_page` 上限 90 秒，日志记录
   `DevTools 页面已就绪 port=... 用时=...s` 或超时；DevTools 不可用时仍回退到
   旧的日志等待路径。

## 实测（真游戏进世界、窗口可见、提权桥接）

| 步骤 | 结果 |
|---|---|
| 桥接隐藏游戏窗口 | `游戏窗口隐藏 pid=35228 hwnd=79367802` |
| 影子库授权 | `/grant:r rc=0`、`/setintegritylevel rc=0` |
| 启动中完整性 worker | `python run.py --timbre-worker ...`，令牌 `TokenElevation=0` |
| DevTools 页面 | `DevTools 页面已就绪 port=56903 用时=0.55s` |
| `describe_library` | `written=1 already=2 refused=[]` |
| worker 返回 | `非提权 worker Timbre 热导入完成（4625 ms） cdp=1/2` |
| 写回 | `已写回 ...\pkg-hide-test-1`，live `overtone.mod.toml` 生成 |
| profile / Overtone | `profile 40->41`，宿主 `event=load serial=41`，窗口恢复 |

## 验证

- 单元测试：`test_game_window` 用真实 Tk 窗口验证 hide → 不可见 → show → 可见；
  worker 结果、CDP 客户端、影子库写回等测试全部通过（267 项）。
- 打包版 + 无游戏窗口：CDP 描述 3.3 秒完成，写回 2 个 Mod。
- **打包版 + 真游戏（`WuWaLauncher.exe` 提权、进世界、窗口可见）**：
  `游戏窗口隐藏 hwnd=79367802` → `/grant:r rc=0`、`/setintegritylevel rc=0` →
  中完整性 worker（`WuWaLauncher-Standard.exe --timbre-worker`）→
  `DevTools 页面已就绪 port=64883 用时=2.28s` → `CDP describe written=1 already=2`
  → `非提权 worker Timbre 热导入完成（6000 ms）` → `已写回 ...\pkg-final-test-1`
  → `profile 42->43` → 宿主 `event=load serial=43`，窗口恢复。

## 说明

- 正常双击 `WuWaLauncher.exe` 即可（会提权）；Standard 版被提权启动时同样走 worker 委托。
- 隐藏只持续到描述完成（通常 2–10 秒），随后窗口恢复。
- 纯辅助 Mod（RabbitFX、UID 隐藏等）仍然无法被 Timbre 描述。

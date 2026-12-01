# 鸣潮 DX11 / DX12 三模式启动器 v0.5.5

发布日期：2026-12-01

## 0.5.4 的桥接在打包版里根本没起来

0.5.4 的解压目录日志给出了直接证据：

```
2026-12-01 22:57:45 WARNING 启动桥接进程失败: [WinError 2] 系统找不到指定的文件。
```

原因是冻结版里 `__compiled__` 没有出现在 `overtone_bridge` 模块的 `globals()` 中，
`_self_command()` 误判成源码模式，拼出 `WuWaLauncher.exe run.py --overtone-bridge ...`；
解压目录里没有 `run.py`，子进程直接起不来。

同时桥接的启动条件写成了 `config.mode == "overtone"`。这次会话里启动器停在别的
模式（游戏是从官方启动器/JASM 起的），所以即使 exe 能拼对命令，桥接也不会启动；
留在窗口里的旧 `OvertoneModWatcher` 继续弹「关游戏→导入→重启」，看起来就是
“还是要重新启动”。

## 0.5.5 的修复

1. **冻结版识别**：`sys.executable` 不是 `python.exe`/`pythonw.exe` 就按打包版处理，
   子命令直接用当前 exe；源码运行才拼 `run.py`。新增两条单元测试覆盖两种形态。
2. **不再看 `config.mode`**：只要 Win64 里的 `dxgi.dll` 确实是 Overtone 的宿主
   （哈希校验通过），启动器一打开就拉起桥接。玩家把启动器留在 DX11/DX12 模式、
   游戏却跑 Overtone 的情况也能接上。
3. **桥接启动后停用窗口内旧 watcher**：`ensure_overtone_bridge()` 返回 True 时不再
   启动 `OvertoneModWatcher`，避免旧逻辑在游戏运行中拒绝导入并提示重启。
   桥接启动失败时才回退到 watcher（降级路径）。
4. 桥接仍然自己等游戏（Toolhelp 按名字找 `Client-Win64-Shipping.exe` /
   `Wuthering Waves.exe`，锁 pid，最长 12 小时），关启动器窗口不影响。

## 本次会话的现状对比

- 23:01 装进来的「清宵-余烬之夜降临」当时是启用但未描述，所以 Home 看不到；
  游戏运行期间旧 watcher 只提示重启，没有导入。
- 修复后用正常关闭游戏时的导入补上了：`newly_described = 清宵-余烬之夜降临`，
  profile serial 26 现在有 4 个：千咲、绯雪、莉莉白色猫耳、清宵。
- 0.5.5 起，同样的场景在游戏运行中由桥接完成，不需要重启。

## 使用

1. 解压 0.5.5，打开启动器（高级界面），桥接立即在后台等待；
2. 任意方式启动 DX12 Overtone；
3. JASM 浮窗增/删/勾选/取消，Home 跟随；
4. 关闭启动器窗口不影响桥接。

看桥接：`data\logs\overtone-bridge.log`。

## 仍然不支持

- Timbre 无法描述的辅助 Mod（RabbitFX、UID 隐藏等）。
- 整个 Windows 会话里从未打开过启动器、也没有桥接进程时，游戏运行中没有读取者。

# 鸣潮 DX11 / DX12 三模式启动器 v0.5.6

发布日期：2026-12-01

## 0.5.5 打包版仍然起不来桥接

0.5.5 的解压目录日志仍然是：

```
启动桥接进程失败: [WinError 2] 系统找不到指定的文件。
```

原因不是 `__compiled__`，而是 **Nuitka standalone 的 `sys.executable` 是发行目录里的
`python.exe`**；0.5.5 的“非 python 可执行文件”判断因此失效，仍然拼出了
`python.exe run.py --overtone-bridge ...`。`run.py` 不在发行目录里，子进程起不来。

0.5.6 改为优先使用 `sys.argv[0]`：它在打包版里就是 `WuWaLauncher-Standard.exe`，
源码运行则是 `run.py` 的路径。两条单元测试覆盖这两种形态。

## 本次进游戏实测结果

测试环境：真实 `Client-Win64-Shipping.exe`（PID 34944）+ 真实 Timbre 26.1114.0。

- **桥接能按名字找到正在运行的游戏并附着**：
  `启动 library=F:\XXMI\WWMI\Mods pid=34944` / `游戏进程已在运行 pid=34944`；
- **勾选/取消/删除**：目录改名后 profile 在 1.0–1.3 秒内重写，Overtone 触发
  `reload the library moved: overtone.profile.toml`；
- **新装 Mod 的描述仍然被 Timbre 的 native runtime 挡住**：
  即使只放一个“已描述、无需任何描述动作”的 Mod，Timbre 日志也停在
  `install took the library` / `found its install`，不会进入 `intake taking in`；
  换临时库、真实拷贝、假安装目录、隐藏/可见窗口、改写嵌入式 start/client 进程名、
  DNS 快速失败，都不能让 intake 启动。游戏关闭时同样的流程 1–3 秒完成。
  这说明剩下的闸门在 Overtone native runtime 的“游戏会话”检查，而不是进程名或
  Mod 文件读取；需要继续逆向该 native 检查才能做到“运行中描述新 Mod”。

## 0.5.6 的改动

1. `_self_command()` 优先 `sys.argv[0]` 的 .exe，修复打包版桥接启动；
2. 桥接只对**启用中**的未描述 Mod 排队导入，跳过 `DISABLED_`；
3. TimbreGuard 增加 `getaddrinfo` IAT 快速失败，避免 release/roster 检查把导入
   卡在慢速网络上；该补丁不影响本地文件读取；
4. 单元测试覆盖冻结版/源码版启动命令、Toolhelp 找游戏、导入状态过滤。

## 状态

- 启动器界面一打开就拉起桥接（0.5.6 实测待打包验证）；
- 勾选/取消/删除：热更新可用；
- 新 Mod 描述：仍受 native runtime 会话检查限制，暂需关闭游戏后导入；后续继续
  逆向后给出补丁或替代路径。

# 鸣潮 DX11 / DX12 双模式启动器 v0.2.18

发布日期：2026-11-26

## 新增：英伟达插帧诊断（`nvidia-sm.txt`）

诊断包新增 `nvidia-sm.txt`，记录：

- 显示适配器与驱动版本
- `HwSchMode`（HAGS）
- NVIDIA App 版本
- 游戏进程是否加载 `NvPresent64.dll` / 是否存在 `InvisibleWindowClassNvPresent` 窗口

用途：一次导出就能判断“没绿字”到底是注入失败，还是英伟达插帧在游戏进程里接管了交换链。

## 新增：DX11 启动时的插帧冲突判定

- 启动后检测 `NvPresent64.dll`、`NvPresent` 窗口、`ReShade2.ini`；
- 若插帧已进入进程且 3DMigoto 的 `CreateSwapChainForHwnd` 重入 >100 次（交换链被抢），报 **E043**，提示先在 NVIDIA App 关闭该程序的插帧，而不是含糊地报“注入失败”；
- 插帧已进进程、交换链未被抢时，状态栏提示 **「共存检查通过：插帧已进入游戏，Mod 正常加载」**。

## 修复：源码运行（非打包）时提权重启失败

`relaunch_self_as_admin()` 在未打包时使用 `python -m wuwa_dx12_launcher`，而 src 布局下该包不在 `sys.path`，提权子进程起不来（日志表现为“提权子进程 10 秒内没有写出启动日志”）。现在直接重启当前 `run.py`。

## 已知问题（不要开）

`coexist`（降低 `d3dx.ini` 的 `dll_initialization_delay`）在本机实测会让鸣潮卡死，默认 **关闭**，本轮不提供 UI 开关。恢复逻辑：`core.coexist.restore()`。

# 鸣潮 DX11 / DX12 双模式启动器 v0.2.15

发布日期：2026-11-25

## 修复：DX11 游戏已退出仍报“已启动”，E021 自动降级从不触发

诊断包 `PC114-...-195512`（0.2.14，自选 `C:\XXMI` + 50 运行时）：

```text
19:54:53.841  ReShade 6.8.0.3 从 C:\XXMI\WWMI\reshade\d3d12.dll 注入
19:54:59.283  swap chain 2560x1600 创建
19:55:00.686  Unregistered add-on "DLSS 5 Neural Rendering"
19:55:00.752  Exiting ...
19:55:01.760  Finished exiting
启动器 19:55:01 记录：界面：DX11 已启动
```

对照同一台机器 18:15 那次能跑 93 秒的启动（内置 XXMI + 通用运行时）：

```text
18:15:53.990  swap chain 创建
18:15:53.994  Running on NVIDIA GeForce RTX 5070 Driver 617.42.
18:15:54.312  Recreated runtime environment ...\data\XXMI\WWMI\reshade\ReShade.ini
18:16:00.482  signed NR runtime (nvngx_dlssnr.dll) pre-loaded at device init
```

失败的启动**没有首帧**：交换链描述表之后 ReShade 再没有写过一行，游戏在第一帧
Present 之前就结束了。19:18（`C:\新建文件夹\XXMI`）、19:29（`C:\XXMI`）、19:54
三次失败的时间线完全相同（交换链后约 1.4 秒退出），唯一成功的 18:15 用的是内置
XXMI。

根因在启动器的存活检查：

```python
time.sleep(2.0)
if not psutil.pid_exists(pid):
```

采样落在 19:55:00.85。此时游戏主线程已退出，但 ReShade 还在 `Uninstalling 43
hook(s)`，进程对象要到 19:55:01.760 才销毁，`pid_exists` 返回 True。于是：

1. 启动器把已经退出的游戏报成“已启动”；
2. 因为不是 E021，`prefer_bundled_xxmi()` / `runtime_fallback()` 永远不执行，
   0.2.13/0.2.14 设计好的“50 → 内置 XXMI → 通用运行时”降级链形同虚设。

0.2.15 改为等待进程对象，而不是采样 PID：

```python
process = psutil.Process(pid)
try:
    process.wait(timeout=8.0)
except psutil.TimeoutExpired:
    pass                      # 8 秒仍存活，正常
else:
    raise AppError(ErrorCode.GAME_START_TIMEOUT, "游戏启动后立即退出", ...)
```

- 8 秒窗口覆盖 19:54 这种“交换链后约 1.4 秒退出”的时间线；
- 失败时 `context.exit_code` 记录真实退出码；
- 触发 E021 后 UI 自动切内置 `data\XXMI`，仍失败再写入
  `force-universal-runtime` 换通用运行时，与 0.2.14 设计一致。

## 修复：XXMI 完整性检查漏掉 `d3dcompiler_47.dll`

3DMigoto 编译 WWMI 自定义着色器依赖自己那份 `WWMI\d3dcompiler_47.dll`。旧的
`XXMI_REQUIRED_PARTS` 只检查 `d3dx.ini`、`d3d11.dll`、`reshade\d3d12.dll` 和
`XXMI Launcher.exe`，所以一个缺少编译器 DLL 的目录树会被判为“完整”，然后游戏在
第一个 Present 时退出——正是上面三次失败的表现。

0.2.15 起：

1. `d3dcompiler_47.dll` 列入必需文件，`is_xxmi_ready()` / `missing_xxmi_parts()`
   会报 `d3dcompiler_47.dll`；
2. 选择或保存自选 XXMI 时，`repair_xxmi()` 从 `payload\XXMI` 补齐该文件；
3. 补不齐则自动改用内置 `data\XXMI`；
4. `payload\XXMI\WWMI` 一直包含该文件（`tools\build_payload.py` 显式复制），
   所以内置树不受影响。

## 保留

- 0.2.14 的降级顺序：50 专用运行时 → 内置 XXMI（仍 50）→ 通用运行时。
- 0.2.12 的非 ASCII 路径保护。
- 每次 DX11 启动前 `NRPasses<=1`、`NRResolutionScale<=0.6`、
  `NRLookStabilize=0`。
- 自选 XXMI 的 `game_folder` / `extra_libraries` 重写与重新签名。

## 验证

- 110 项单元测试通过，新增：
  - `test_reports_game_that_exits_before_first_frame`：模拟进程在卸载窗口内退出，
    断言抛出 E021 而不是返回成功；
  - `test_reports_game_already_gone_when_lookup_fails`：进程在检查开始前就已消失，
    同样报 E021；
  - `test_launch_uses_xxmi_nogui_and_verifies_modules`：改为模拟 8 秒内仍存活；
  - `test_fills_missing_d3dcompiler_before_launch`：缺 `d3dcompiler_47.dll`
    能被检出并从 payload 补齐；
  - `test_missing_xxmi_parts`：缺失清单包含 `d3dcompiler_47.dll`。
- 便携包冒烟：`WuWaLauncher-Standard.exe --portable-check` 退出码 0。

## 现场恢复（PC114 这类已失败的机器）

不需要等自动降级，手动复现 18:15 那次已验证组合：

```powershell
$R = 'C:\Users\Administrator\Desktop\WuWaLauncher-portable-0.2.15-20261125\WuWaLauncher'
New-Item -ItemType File -Force "$R\data\force-universal-runtime" | Out-Null
$p = "$R\data\config.json"
$c = Get-Content $p -Raw -Encoding UTF8 | ConvertFrom-Json
$c.use_bundled_xxmi = $true
$c.wwmi_dir = ''
$c.xxmi_exe = ''
$c.bootstrapped = $false
[IO.File]::WriteAllText($p, ($c | ConvertTo-Json -Depth 12), (New-Object Text.UTF8Encoding $false))
```

启动后会释放内置 XXMI 并安装通用运行时
`FF852A5DE290044BF46DB46CFCD1EC319236879DCD7B0D11567D1682A7779D86`；
`data\XXMI\WWMI\reshade\ReShade.log` 里交换链之后应出现
`Running on NVIDIA GeForce RTX 5070 Driver 617.42.` 和
`Recreated runtime environment`。

## 升级

- 覆盖安装，保留 `data\`。
- 如果之前已经生成过 `data\force-universal-runtime`，会继续使用通用版；
  删掉该文件即可回到 50 专用版。
- 自选 XXMI 缺少 `d3dcompiler_47.dll` 时，第一次准备会提示并自动补齐；
  路径不可写时直接改用内置 XXMI。

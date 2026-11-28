# 鸣潮 DX11 / DX12 双模式启动器 v0.2.10

发布日期：2026-11-25

## 修复：选择不完整 XXMI 时自动补齐，不再只报“XXMI 不完整”

0.2.8 在设置页选择 `C:\新建文件夹\XXMI\WWMI` 这类只带 WWMI 的目录时，会弹
“XXMI 不完整（缺少 reshade\d3d12.dll）”，然后要求用户改用内置 XXMI。用户以为
启动器会自动安装，实际选中的目录被拒绝保存。

0.2.10 起：

1. 选中或输入一个 WWMI 有效、但 XXMI 根目录缺文件的路径时，先从
   `payload\XXMI` 自动补齐这四项：
   - `WWMI\d3dx.ini`
   - `WWMI\d3d11.dll`
   - `WWMI\reshade\d3d12.dll`
   - `Resources\Bin\XXMI Launcher.exe`
2. 只复制缺失文件，已有文件一律不覆盖。
3. 补齐后直接保存并使用这套 XXMI；设置页状态显示“已自动补全 XXMI”。
4. 补不齐（payload 缺文件、目录只读、权限不足）才回退到原来的提示和内置 XXMI。
5. 切换 XXMI 路径后会删除 `data\conflicts-cleaned-*` 标记，下一次准备会把
   `renodx-dlss5.addon64`、当前显卡对应的 `nvngx_dlssnr.dll` 和
   `[RenoDX.DLSS5]` 配置安装到新目录，不会沿用旧目录的清理结果。

涉及文件：

- `core/xxmi_repair.py`（新增）：`repair_xxmi()` / `repair_report()`。
- `gui/settings_window.py`：选择与保存时自动补全；路径变化后重置冲突标记。
- `gui/simple_window.py`：设置保存后 WWMI 变化会重新执行 `ensure_ready`，
  不再等下次重启才准备新目录。

## 延续：DLSS5 按显卡选择运行时

payload 内置四份 `nvngx_dlssnr.dll`：

| 显卡 | 文件 |
|---|---|
| RTX 20 / 30 | `runtimes\nvngx_dlssnr_20-30.dll` |
| RTX 40 | `runtimes\nvngx_dlssnr_40.dll` |
| RTX 50 | `runtimes\nvngx_dlssnr_50.dll` |
| 识别不到 | `runtimes\nvngx_dlssnr_universal.dll` |

`Win32_VideoController` 优先、`nvidia-smi` 兜底；RTX 5070 会选 50 专用版
（`24f2d48e…`）。识别不到时保留用户已有的 DLL，不强行覆盖。

## 延续：DLSS5 闪烁收紧

每次 DX11 启动前强制：

```ini
NRPasses <= 1
NRResolutionScale <= 0.6
NRLookStabilize = 0
```

`NRLookMode`、亮度、色相、阴影等外观键不动。

## 验证

- 101 项单元测试通过，新增 `tests/test_xxmi_repair.py`：
  - 只缺 `reshade\d3d12.dll` 时只复制这一份；
  - 缺 `XXMI Launcher.exe` 时补启动器；
  - 完整目录不复制任何文件；
  - payload 缺文件时保持缺失状态，交给上层回退。

## 升级

- 覆盖安装，保留 `data\`。
- 已能正常启动的用户不需要重新配置；想用别的 XXMI，直接在设置里选，
  缺的文件会自动补。
- 50 系用户直接用 0.2.10，首次准备会装 `nvngx_dlssnr_50.dll`。

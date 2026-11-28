# 鸣潮 DX11 / DX12 双模式启动器 v0.2.12

发布日期：2026-11-25

## 修复：自选 XXMI 路径含中文导致游戏启动后立即退出

诊断包 `PC114-...-191940`（0.2.11）里：

```text
19:18:38  ReShade 6.8 loaded from C:\新建文件夹\XXMI\WWMI\reshade\d3d12.dll
19:18:43  Registered add-on "DLSS 5 Neural Rendering"
19:18:44  swap chain 2560x1600 created
19:18:45  Unregistered add-on; Exiting
```

启动器在 19:18:44 报“DX11 已启动”，游戏 1.5 秒后自己退出。WWMI/3DMigoto
在 `C:\新建文件夹\XXMI` 这种非 ASCII 路径下加载自己的相对文件失败，游戏
在第一次 present 后关闭；ReShade/add-on 本身已注入成功。

0.2.12 起：

1. 启动前 `Application._avoid_non_ascii_xxmi()` 检查当前配置的 XXMI 根目录。
   如果不是纯 ASCII，且不是内置 `data\XXMI`，自动切回内置 XXMI 并保存配置。
2. 设置页选择/保存路径时：
   - 路径含非 ASCII：不再自动补全到该目录，直接自动改用内置 XXMI；
   - 纯 ASCII 且缺文件：仍尝试从 `payload\XXMI` 补全；
   - 补全失败：自动改用内置 XXMI，不弹“XXMI 不完整”确认框。
3. DX11 启动成功后增加 2 秒存活检查。游戏进程已经退出时不再显示“已启动”，
   而是报：

```text
[E021] 游戏启动后立即退出
提示：如果 XXMI 目录含中文，请改用内置 XXMI；否则检查游戏崩溃日志或反作弊提示
```

## 保留：自选 XXMI 配置同步

0.2.11 的 `_sync_xxmi_config()` 继续生效：对于纯 ASCII 的自选 XXMI，每次启动前
强制写入 `game_folder`、`importer_folder`，并把 `WWMI\reshade\d3d12.dll`
写入 `extra_libraries` 后用该 XXMI 的 `Resources\Security` 私钥重新签名，
避免 E032。

## 保留：DLSS5 运行时与闪烁收紧

- RTX 20/30、40、50、通用四份 `nvngx_dlssnr.dll`，按显卡选择。
- 每次 DX11 启动前 `NRPasses<=1`、`NRResolutionScale<=0.6`、
  `NRLookStabilize=0`。

## 验证

- 104 项单元测试通过，新增：
  - `_avoid_non_ascii_xxmi()`：中文路径切到内置 XXMI，ASCII 路径不动；
  - 自选 XXMI 配置同步：`game_folder`、d3d12 extra library、签名可验；
  - 启动存活检查不会误报（mock 进程存在）。
- 便携包 `--portable-check` 退出码 0。

## 升级

- 覆盖安装，保留 `data\`。
- 当前配置指向 `C:\新建文件夹\XXMI` 的用户，第一次准备会自动切到
  `data\XXMI\WWMI`，不需要手动改设置。
- 如果确实想用自选 XXMI，把它放到纯英文路径（如 `C:\XXMI`）再选。

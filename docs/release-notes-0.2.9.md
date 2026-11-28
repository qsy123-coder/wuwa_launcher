# 鸣潮 DX11 / DX12 双模式启动器 v0.2.9

发布日期：2026-11-25

## 新增：DLSS5 神经渲染按显卡自动选择运行时

DLSS5 的 `nvngx_dlssnr.dll` 并不是同一份文件通吃所有 RTX 显卡。0.2.9 起，payload 内置四份运行时：

| 显卡 | payload 内文件 | 安装到 |
|---|---|---|
| RTX 20 / 30 系 | `runtimes\nvngx_dlssnr_20-30.dll` | `WWMI\reshade\nvngx_dlssnr.dll` |
| RTX 40 系 | `runtimes\nvngx_dlssnr_40.dll` | 同上 |
| RTX 50 系 | `runtimes\nvngx_dlssnr_50.dll` | 同上 |
| 识别不到 / 其他 | `runtimes\nvngx_dlssnr_universal.dll` | 同上 |

选择逻辑：

1. 首次准备环境、切换模式、点“一键修复”时，读取本机 NVIDIA 显卡型号
   （优先 `Get-CimInstance Win32_VideoController`，失败再试 `nvidia-smi`）。
2. `RTX 20xx/30xx` → 20-30 运行时；`RTX 40xx` → 40；`RTX 50xx` → 50。
3. 显卡型号读不到（无 WMI、驱动异常、非 NVIDIA 独显输出）→ 通用运行时。
4. 用户自己放进 `WWMI\reshade` 的 `nvngx_dlssnr.dll`：在无法识别显卡时**保留不动**，
   不会被覆盖；只有成功识别出代数、且目标运行时与现有文件不同才替换。

## 调整：默认关闭 NR 外观/稳定化，解决画面闪烁

0.2.8 只限制了 `NRPasses` / `NRResolutionScale`，但 `NRLookMode`、`NRLookStabilize`
参与 NR 时域合成。开着它们时，NR 帧与游戏原生 DLSS 帧的观感差异会表现为
“场景某些地方一闪一闪”；按 F6 关掉 NR 就不闪，即为该原因。

0.2.9 的 `[RenoDX.DLSS5]` 种子改为：

```ini
ConfigVersion=8
NeuralUplift=1
NRChainedHistory=1
NRPasses=1
NRResolutionScale=0.6
NRLookMode=0
NRLookStabilize=0
```

- 新装 / 一键修复 / 配置段版本不兼容时写入。
- 已经存在兼容段、但没有 `NRLookStabilize` 键的用户：每次 DX11 启动前会补写
  `NRLookStabilize=0`；值大于 0 时压回 0。`NRLookMode`（自然/电影感）、亮度、色相、
  阴影等外观键保持用户设置不动。
- `NRPasses` / `NRResolutionScale` / `NRLookStabilize` 三项每次 DX11 启动都会检查，
  与 0.2.8 的行为一致；面板里调高只影响当前局，下次启动会被压回安全值。
- 本机实测：`NRLookMode=1` 可以保留，造成闪烁的是 `NRLookStabilize=2`；关闭稳定化后
  场景不再逐帧闪。

## 冲突清理（延续 0.2.7 / 0.2.8）

- 仍然只保留一个 `renodx-dlss5.addon64`（v7.5.0-rc2 中文版）。
- 旧的 `renodx-dlss-*`、`dlss5-feed*`、`OptiScaler*`、重复的 ReShade 代理 DLL
  会备份到 `data\backups\<时间>-conflicts` 后移走。
- 清理后按当前显卡写入对应运行时，并在 `startup.log` 记录
  `bootstrap: 冲突清理完成 ... runtime=...`。

## 验证

- 97 项单元测试通过，新增：
  - `select_runtime`：20-30 / 40 / 50 / 通用 / payload 默认 / 全缺失返回 `None`；
  - `clean_conflicts`：指定运行时被安装、未指定时保留用户已有 DLL；
  - `clamp_performance`：`NRLookStabilize` 补写/压回 0，保留 `NRLookMode` 等外观键，
    无结尾换行的 ini 也能正确追加。
- 打包验证项：
  - `payload\runtimes\` 含 4 个运行时；
  - `payload\XXMI\WWMI\reshade\` 不再带默认 `nvngx_dlssnr.dll`，由启动器选择；
  - `payload\XXMI\WWMI\reshade\` 仅一个 `renodx-dlss5.addon64`。

## 升级

- 覆盖安装，保留 `data\`。
- 已经能正常使用的用户不需要手动换 DLL；点一次“一键修复”即可让启动器按显卡重选运行时。
- 显卡识别结果与最终安装的运行时可在 `data\logs\startup.log` 中查看。

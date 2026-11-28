# 鸣潮 DX11 / DX12 双模式启动器 v0.2.16

发布日期：2026-11-25

## 0.2.15 的 E021 检测已验证生效

诊断包 `PC114-...-201952`（0.2.15，仍配置 `C:\XXMI`）：

```text
20:18:39  界面：开始 DX11
20:18:49  ERROR [E021] 游戏启动后立即退出
20:18:49  app: 自选运行时启动失败，切换为通用运行时
20:19:39  界面：开始 DX11
20:19:49  ERROR [E021] 游戏启动后立即退出
```

ReShade 日志（20:19 那次，运行库已换成通用版）：

```text
20:19:40.405  ReShade 6.8.0.3 从 C:\XXMI\WWMI\reshade\d3d12.dll 注入
20:19:45.885  swap chain 2560x1600 创建
20:19:47.290  Unregistered add-on "DLSS 5 Neural Rendering"
20:19:47.357  Exiting ...
20:19:48.365  Finished exiting
```

交换链之后依旧没有 `Running on NVIDIA ...` 和 `Recreated runtime environment`，
即游戏仍在第一帧 Present 之前退出。**通用运行时 `FF852A5D…` 同样失败**，可以
排除 DLSS5 运行时这个变量；19:18/19:29/19:54 三次失败与 20:19 的唯一共同点
是 3DMigoto/XXMI 树（`C:\XXMI`），而 18:15 唯一成功那次用的是内置
`data\XXMI`。

## 修复：E021 回退跳过内置 XXMI，直接换运行时

0.2.15 的 `prefer_bundled_xxmi()` 要求 `data\XXMI` 已经存在：

```python
bundled = portable.xxmi
if not is_xxmi_ready(bundled):
    return False
```

但 0.2.15 是全新解压的，首次准备复用了 `C:\XXMI`（
`bootstrap: 复用已安装的 XXMI C:\XXMI`），`payload\XXMI` 从未释放到
`data\XXMI`（诊断包 path check：`data\XXMI` exists=false）。于是：

1. `prefer_bundled_xxmi()` 返回 False；
2. UI 直接走 `runtime_fallback()`，只把 `nvngx_dlssnr.dll` 换成通用版；
3. 内置 XXMI 这条**唯一在本机验证过能进游戏**的路径从未被尝试。

0.2.16 起：

1. `data\XXMI` 未释放时，检查 `payload\XXMI` 是否完整
   （`d3dx.ini`、`d3d11.dll`、`d3dcompiler_47.dll`、`reshade\d3d12.dll`、
   `XXMI Launcher.exe`）；
2. 完整则仍然切换到内置 XXMI，把 `bootstrapped` 置 False，让准备阶段用
   `PayloadStore.ensure_xxmi()` 释放约 580 MB 的内置树；
3. `payload\XXMI` 不完整时才跳过内置 XXMI，进入运行时回退；
4. `launcher.log` 记录：

```text
app: 自选 XXMI 启动失败，切换为内置 XXMI: ...\data\XXMI（首次使用，准备阶段释放）
```

## 验证

- 112 项单元测试通过，新增：
  - `test_launch_fallback_releases_unreleased_bundle`：`data\XXMI` 不存在、
    `payload\XXMI` 完整时，回退必须切到内置树并清掉 `bootstrapped`；
  - `test_launch_fallback_skips_when_payload_bundle_incomplete`：payload 也不
    完整时不误切。

## 现场判定顺序

装 0.2.16 后点“开始游戏”：

1. 若这次自动切到内置 XXMI 后能进游戏 → 问题是 `C:\XXMI` 这棵树，比对
   `d3d11.dll` 哈希、`d3dx.ini`（52715 vs 52711 字节）与 `Core\WWMI` 版本，
   把差异文件列出来即可定位。
2. 若内置 XXMI + 通用运行时仍 E021 → 与 Mod 注入链无关，检查游戏本体：
   - `Z:\网络游戏\鸣潮库洛版\Wuthering Waves Game\Client\Saved\Logs\Client.log`
   - `Client\Saved\Crashes\`
   - 事件查看器 `Application` 日志 Id 1000/1001 里
     `Client-Win64-Shipping.exe` 的 faulting module；
   - 直接提权启动 `Wuthering Waves.exe -krqlv=hd`（不经 XXMI）复现。

## 升级

- 覆盖安装，保留 `data\`。
- `data\force-universal-runtime` 会继续生效（PC114 已被 0.2.15 写入）；
  删掉该文件可回到 50 专用运行时。

# 鸣潮 DX11 / DX12 三模式启动器 v0.6.24

发布日期：2027-01-01

## 修复 Overtone 运行时 DLL 缺失时 Timbre 联网补包报 E030

0.6.23 用户上报（`DESKTOP-NIM36K1` 03:22:56）显示：本地 Timbre/Overtone 已是最新
26.1231，游戏目录没有 Overtone，`deploy_runtime` 卡在下载
`overtone-d3d12-runtime.dll`：

```text
resumed releases: overtone-d3d12-runtime.dll stopped at 10239527 of 75160576 bytes
(dl.overtone.tools answered 404 Not Found); asking GitHub for the rest
ipc: not found: dl.overtone.tools answered 404 Not Found; could not reach github.com
```

原因：启动前预检只补齐 `overtone.settings.json` / `dxcompiler.dll`，没有补齐
Timbre 部署所需的运行时 DLL；payload 里 `overtone-d3d12-runtime.dll` 缺失时，
Timbre 自己去访问已 404 的 `dl.overtone.tools` 和超时的 GitHub。

本版修改：

- 预检按当前运行时版本补齐部署所需 payload 文件：
  `overtone-d3d12-runtime.dll`、`overtone.settings.json`、`overtone-d3d12.dll`、
  `overtone-start.dll`、`changes.toml` 及旧布局使用的 `overtone-dxgi.dll`；
- 补齐前先查找本地同 SHA-256 副本，命中顺序：游戏 `Win64` 已部署文件、随包
  payload、`%LOCALAPPDATA%ackline\objects\<sha256>`，命中则直接原子复制，
  不重复下载；
- 本地没有同哈希副本时，通过启动器官方镜像分块下载补齐（含 75 MB 运行时 DLL），
  之后才调用 Timbre `deploy_runtime`；
- `dxcompiler.dll` 不在发布索引文件清单中，额外按启动器内置 pin 从本地副本补齐；
- 保留 0.6.23 的签名 `kept.toml` 解析、payload 优先指纹、`changes.toml` 取新版本
  与 0.6.22 的 Overtone 26.1231 暂不加载链式 ReShade/DLSS5 等改动。

## 验证

- 单元测试：717 个全部通过（新增“游戏目录副本补齐缺失运行时 DLL”和“本地无副本时
  走镜像下载补齐”两项回归测试）。
- 版本号 0.6.24，补丁包只替换 `WuWaLauncher-Standard.exe`；补丁 zip SHA-256
  `bef0586e64a9631bb1beb3da775c611669ee2d4246a006f5f4f7161ee32f308a`，
  exe SHA-256 `9c6018f9b3f1bc711b1d79eb31c8a2c94a472eb4e43894ca3a9df25d0597505e`，
  已发布到隔离更新服务器（manifest `version=0.6.24`）。

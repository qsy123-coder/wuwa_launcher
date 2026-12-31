# 鸣潮 DX11 / DX12 三模式启动器 v0.6.23

发布日期：2027-01-01

## 修复 0.6.22 预检与部署日志解析（Overtone 26.1231）

0.6.22 线上日志显示三类 Overtone 启动失败仍持续出现，根因在启动器预检：

- **带签名首行的 `kept.toml` 解析失败**：Timbre 会重写
  `%APPDATA%\com.timbre.app
eleases\kept.toml`，在第一行写入 128 位十六进制
  签名，之后才是 TOML。`update_network` 直接 `tomllib.loads` 整个文本，解析
  直接返回空：版本预检被跳过、payload 缺失文件也不会补，最终 `deploy_runtime`
  去访问已 404 的 `dl.overtone.tools` 和超时的 GitHub，报 E030。
  现在所有索引解析入口先剥离签名行。
- **旧游戏目录文件覆盖新 payload 指纹**：预检把 payload 里的
  `overtone-dxgi.dll` / `overtone-d3d12-runtime.dll` 哈希写入指纹后，又用
  Win64 里旧的 `dxgi.dll` 覆盖同一键，导致刚更新完 26.1231 payload 仍被判为
  26.1224 并提示“运行时尚未更新”。现在优先采用 payload 文件，仅 payload 缺失时
  才回退游戏目录文件。
- **`changes.toml` 版本被旧文件遮蔽**：预检与更新检测现在取指纹匹配版本和
  `changes.toml` 版本中较新的一个，避免 26.1231 运行时 DLL 被移出 payload 后
  被旧 `dxgi.dll` 误判为旧版。
- **缺失 `overtone.settings.json` 自动补齐**：Timbre 26.1231 重启会消耗 payload
  里的设置表；带签名 `kept.toml` 解析恢复后，预检会通过官方镜像把 85 KB 的
  `overtone.settings.json` 补回 `%APPDATA%\Overtone\payload`，再调用
  `deploy_runtime`，不再让 Timbre 自己访问 404 的 `dl.overtone.tools`。

## 保留 0.6.22 改动

- Overtone 26.1231 新布局暂不部署链式 ReShade/DLSS5 并清理旧链文件；
- 启动前清理失效的 `%LOCALAPPDATA%\Overtone\dxgi-runs.txt` 未闭合记录；
- 保留 0.6.21 的 Overtone 26.1231 更新适配与 GLB Mod 导入修复。

## 验证

- 单元测试：715 个全部通过（新增带签名索引解析、payload 优先指纹、
  `changes.toml` 较新版本等回归用例）。
- 版本号 0.6.23，补丁包只替换 `WuWaLauncher-Standard.exe`；补丁 zip SHA-256
  `3f788df0fd29a83e3c560d50f304c4f235e08cb473517a624ccb02c7260a9048`，
  exe SHA-256 `bd33d070d0b7fb1afab4466176370668aec61114b0e7ea65437fdda9e033e6ac`，
  已发布到隔离更新服务器（manifest `version=0.6.23`）。

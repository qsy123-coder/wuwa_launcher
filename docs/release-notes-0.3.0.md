# 鸣潮 DX11 / DX12 三模式启动器 v0.3.0

发布日期：2026-11-28

## 新增第三种启动方式：DX12 Overtone

按 Timbre 26.1114 的 `overtone-launch` 复刻，与现有 DX11（XXMI）、DX12（ReShade +
wwmi_dx12）并列。

## 部署

从 Overtone payload 复制 4 个文件到 `Client\Binaries\Win64`，与 Overtone 自己部署
的字节一致（SHA-256 固定）：

| payload | 落盘名 | SHA-256 |
|---|---|---|
| `overtone-dxgi.dll` | `dxgi.dll` | `b02108bc…f2e5ab` |
| `overtone-d3d12.dll` | `d3d12.dll` | `ebc29897…75e022` |
| `dxcompiler.dll` | `dxcompiler.dll` | `9a5100511…160e9b` |
| `overtone.settings.json` | `overtone.settings.json` | `14ff4ea1…a4b1` |

payload 查找顺序：设置 `overtone_payload` → 便携包 `payload\overtone` →
`%APPDATA%\Overtone\payload`。版本更新时改 `core/overtone_mode.py` 的 pin，或打开
`overtone_allow_drift`。

## 启动

- 入口 `Wuthering Waves.exe`（Kuro 薄封装；直启 `Client-Win64-Shipping.exe` 是 Timbre
  的 `start_client_directly` 选项，用 `--overtone-direct` 打开）。
- 参数 `-dx12 -d3d12 -krqlv=<档位>`；档位默认自动判断 `Client\Content\HD` → `hd`，
  其次 `UHD` → `uhd`，否则 `sd`。
- 通过 `ShellExecuteW runas` 提权，等待 `Client-Win64-Shipping.exe`，再读
  `%LOCALAPPDATA%\Overtone\wuwa\overtone.log` 的
  `=== run started … by overtone … process <PID> ===` 作为注入成功判据。

## 模式切换

- `--switch overtone` 会先结束游戏/XXMI、备份、清掉 ReShade/wwmi_dx12 链、写入 4 个
  文件并做哈希校验；失败自动回滚。
- 切回 DX11/DX12 时自动移除 Overtone 文件。
- DX11 基线里如果混进了 Overtone 的 `dxgi.dll`/`d3d12.dll`（Timbre 先于本启动器部署
  过），现在会被识别并排除，不再当成 DX11 代理装回去。

## 命令行

```powershell
wuwa-dx12-launcher --switch overtone --no-launch
wuwa-dx12-launcher --switch overtone
wuwa-dx12-launcher --switch overtone --overtone-direct
wuwa-dx12-launcher --switch overtone --overtone-payload "D:\Overtone\payload"
```

## 验证

- 单元测试：148 项全部通过（新增 `tests/test_overtone.py` 9 项）。
- 合成游戏目录端到端：dx11 → overtone → dx12 → dx11 四次切换，落盘哈希与 payload
  一致，`--status` 的 `detected_mode` 为 `overtone`。

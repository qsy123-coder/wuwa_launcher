# 另一台机器上的验证清单（0.2.18）

目标：确认“DX11 启动 + 英伟达 App 插帧开着”时，游戏能进、Mod 有绿字；若不行，判断卡在哪一层。

## 步骤

1. 解压 `WuWaLauncher-portable-0.2.18-*.zip`，运行 `WuWaLauncher-Standard.exe`（需要管理员时选是）。
2. 设置里填游戏目录（`...\Wuthering Waves Game`）与 XXMI 目录，点“一键修复/准备”。
3. NVIDIA App → 图形 → 鸣潮：确认「AI 插帧」处于**开**的状态（记录开关名）。
4. 启动器点「开始 DX11」。
5. 进游戏后看左上角是否出现绿色文字。
6. 启动器里点「导出诊断」，把 zip 发回。

## 诊断包里看什么

| 文件 | 判断 |
|---|---|
| `nvidia-sm.txt` | `active=True` 且 `NvPresent64.dll` → 插帧进了进程；`active=False` → 没进进程 |
| `logs/xxmi/*` + `logs/backup` | XXMI 是否注入、add-on 是否注册 |
| `logs/app/startup.log` | 是否有 `E043`（插帧抢交换链）或 `共存检查通过` |

## 三种结果与处理

- **有绿字 + `nvidia-sm.txt` active=True**：共存成立，记录该机器配置（显卡/驱动/App 版本/HAGS）。
- **无绿字 + active=True**：插帧抢了交换链，当前版本会报 E043。把 `nvidia-sm.txt` 和 `startup.log` 发回，按 PRD 4.4 评估 ASI 注入形态。
- **无绿字 + active=False**：不是插帧问题，重点查 XXMI 注入（E032/E033）与 Mod 目录。

## 注意

- 本版本**不会**改 `d3dx.ini` 的初始化延迟（`coexist` 默认关闭），因为 150ms 会让鸣潮卡死。
- 任何“卡死”先确认 `d3dx.ini` 的 `dll_initialization_delay` 是 500。

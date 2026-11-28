# 鸣潮 DLSS5 + ReShade + 英伟达 AI 插帧 三者共存 PRD

- 文档版本：v1.0
- 日期：2026-11-26
- 目标平台：Windows 10/11 x64
- 关系：扩展 `wuwa-dual-mode-launcher-prd.md` 的 DX11 链路；DX12 模式不变。

## 0. 已确认的需求决策（本轮问答）

| # | 决策 | 用户选择 |
|---|---|---|
| D1 | 交付物 | **启动器功能：一键三者共存**（部署 + 驱动层 + 判定） |
| D2 | 验收口径 | **不止本机**：本机、云电脑、客户机（RTX 5060 + 780M 核显 + Oray/GameViewer 虚拟显示 + 提权启动）都要成立 |
| D3 | 允许的启动器动作 | **写 NVIDIA 驱动 profile（DRS/NVAPI）** + **内置并替换 ReShade 侧指定版本组件** |
| D4 | 游戏侧边界 | **不动游戏目录官方组件**；**DLSS5 神经渲染版本不换**（沿用现 payload：renodx-dlss5 v7.5.0-rc2 + nvngx_dlssnr 代际件） |
| D5 | 注入架构 | 本期**沿用现有 XXMI extra-library 链路**，不改 ASI Loader |
| D6 | 参考包 | `F:\BaiduNetdiskDownload\MC-MOD整合包\鸣潮\对应7月16日视频三项共存所需文件\Bin.zip` **已过期，不采用** |

## 1. 背景与问题

### 1.1 客户案例（诊断包 `WuWaDiagnostics-荷花池-20261126-175752`）

- 17:54 DX11 会话：`d3d11.dll`（WWMI）与 `reshade\d3d12.dll`（ReShade 6.8.0.3）都已进 `Client-Win64-Shipping.exe`，注入链健康；`NR-CARD ... card=off_by_user`（NR 被 F6 关闭）。
- 该会话 ReShade 只有 1 个运行时（`ReShade.ini`），无 `NvPresent` 痕迹——即诊断抓的是**恢复后**的状态，故障态没被捕获。
- 客户原话：启动游戏后英伟达 App 的 AI 插帧开不了（第一次可以）；开了插帧 Mod 直接不加载、左上角没绿字。

### 1.2 参考包证据（`F:\BaiduNetdiskDownload\MC-MOD整合包\鸣潮`，仅作对照）

| 目录 | 实测内容 | 与现启动器的差异 |
|---|---|---|
| `对应dlss5所需文件\xxmi+reshade680+sm` | `d3d11.dll` = **Ultimate-ASI-Loader 9.7.4**；`dxgi.dll` = 146,944B（3DMigoto 1.3.16 代理）；`教程.txt` 要求硬链接 XXMI/ReShade 进 `scripts\`，改名 `d3d11.asi` / `ReShade.asi` | 现链路是 XXMI extra-library 注入 `d3d12.dll`，不占 dxgi 槽 |
| `对应6月9日视频注入库所需文件` | ReShade **6.3.1.1915** `d3d12.dll` + `ReShade.ini` | 现链路 ReShade **6.8.0.3** |
| `后更新 DLSS 5 叠层版插件` | `renodx-dlss5.addon64` 2,642,432B（2026-09-29）；**无 Smooth Motion / NvPresent / ReShade2 字符串**；附 `DLSS310.8.0-Streamline2.13.zip` | 现 payload add-on 2,350,592B（2026-10-04，v7.5.0-rc2），本 PRD 不换 |
| `对应dlss5所需文件` | `nvngx_dlssnr.dll` 165,840,496B（通用件 + 40 系专用件） | 与现 `assets/dlss5-runtimes` 同源 |

结论：参考包的共存依赖**“ReShade 不进 dxgi 槽 + .asi 加载”**这套结构，且参考包 add-on 也没有 SM 适配。因此本期先用现有链路做实验并固化，不改架构（D5）。

### 1.3 问题定义

1. **P1 插帧进不来**：App 层（未识别程序/版本）或驱动层（显示输出路径）把 SM 挡在进程外。
2. **P2 插帧进来了把别的挤掉**：SM 在进程内建隐藏设备+代理交换链，ReShade 起第二个运行时，3DMigoto / add-on 绑错运行时 → 无绿字、无 Mod。
3. **P3 无量化判定**：客户只能描述“开不了/没绿字”，诊断包原来不采集 SM、HAGS、App 版本。
4. **P4 环境差异**：客户机双显卡 + 两个虚拟显示器 + 全程提权，与本机不同。

## 1.4 2026-11-26 追加证据（P0）：这里的“AI 插帧”是 DLSS 帧生成覆盖，不是 Smooth Motion

本机实测：

- `%LOCALAPPDATA%\NVIDIA Corporation\NVIDIA App\NvBackend\ApplicationStorage.json` 中 WuWa 条目：
  - `LaunchCmd` = `Client\Binaries\Win64\Client-Win64-Shipping.exe`
  - `DriverProfile` = `...\Client-Win64-Shipping.exe`
  - `Disable_FG_Override` = **false**
- `NvBackend\ngxdlssoverridestate.json` 对应 `localId 772969124`：
  - `stateMaskFG` = **1**（帧生成覆盖已启用）、`stateMaskSR` = 7、`stateMaskRR` = 1
- 提权进程全机扫描：**没有任何进程加载 `NvPresent64.dll`**，也没有 NvPresent 窗口类——即 Smooth Motion 从未进入任何进程。

客户诊断包时间线与之吻合：16:29–17:02 为 DX12 启动（FG 可用），17:03 起切到 DX11（FG 无处生效），此后“开不了”。

由此修正问题定义：

1. **DX11 下不存在 App 插帧**（DLSS-G 仅在 DX12）。要“App 插帧生效”必须 DX12。
2. “开插帧后没绿字”发生在 DX12 会话：备份里的 `wwmi_dx12_addon.log` 三次全为 0 字节，说明 wwmi-dx12 add-on 注册后未真正接管。
3. 因此本 PRD 的主目标改为 **DX12 三件套共存（DLSS-G 覆盖 + ReShade + wwmi_dx12）**；Smooth Motion 降为可选支线（DX11 用户若需要插帧，用 RenoDX add-on 自带链路，或另立 PRD）。

## 2. 目标 / 非目标

### 2.1 目标

- **G1** 启动器提供“共存模式”一键入口：部署组件 → 写 DRS → 启动 → 探针验证 → 输出判定。
- **G2** 三条件同时成立才算成功：`Client-Win64-Shipping.exe` 内有 `NvPresent64.dll`（SM 生效）+ NR 未处于 `nr_disabled` + WWMI 绿字/Mod 正常加载。
- **G3** 本机、云电脑、客户机同一套流程；任一条件不成立时，10 秒内给出**具体是哪一条**。
- **G4** 全部动作可回滚（DRS 备份、组件备份、游戏目录零残留）。

### 2.2 非目标

- 不改用 ASI Loader / `scripts\*.asi` 架构（列入 P2，触发条件见 4.4）。
- 不替换游戏目录的 `nvngx_*.dll`、`sl.*.dll`、`Engine\Plugins\Runtime\Nvidia\Streamline`。
- 不升级/更换 DLSS5 神经渲染 add-on 与 `nvngx_dlssnr` 版本。
- 不做“肉眼帧数翻倍”的主观验收，自动化只认信号（DRS 值 / 进程模块 / 窗口类 / 运行时数 / NR-VERDICT）。

## 3. 用户故事

- **US1** 我点“共存模式启动”，DLSS5、ReShade、插帧同时生效，绿字也在。
- **US2** 没成功时，启动器告诉我卡在：驱动设置没写进去 / SM 没进进程 / SM 进了但 add-on 绑错运行时 / Mod 没注入。
- **US3** 我点“恢复”，系统驱动 profile 和游戏目录都回到原样。
- **US4** 客户那种笔记本（双显卡+虚拟显示+提权）也能用同一套流程，或者明确告诉我硬件路径不支持。

## 4. 方案设计

### 4.1 总体三层

| 层 | 内容 | 现状 |
|---|---|---|
| 部署层 | payload 的 ReShade 6.8.0.3 + renodx-dlss5 v7.5.0-rc2 + `nvngx_dlssnr` 代际件 → `WWMI\reshade`；ReShade.ini `[RenoDX.DLSS5]` 限参 | 已有（`conflict_cleaner` / `dlss5_config`） |
| 驱动层（新） | `core/nvidia_profile.py`：NVAPI DRS 为游戏写 Smooth Motion 设置，写前备份、可恢复 | 新建 |
| 验证层（已有+扩展） | `core/nvidia_smooth_motion.py`：进程模块 / NvPresent 窗口类 / `ReShade2.ini`；再加 NR-VERDICT、运行时数 | 探针已实现，判定待接 |

### 4.2 DRS 写入设计（唯一系统级动作）

- **目标 profile**：按可执行文件注册
  - `Wuthering Waves.exe`（启动器直接拉起的入口）
  - `Client-Win64-Shipping.exe`（真正 Present 的进程）
  - 实测哪个生效写哪个，两个都写并记录。
- **设置项**：
  - `0xB0CC0875` Smooth Motion - Enabled APIs：按实测 bit 置位（参考：清 bit 4 为逐 API 退出）。
  - `0xB01B8B02` Smooth Motion - Debug Bars：**仅诊断时临时开启**，用于确认“是否真的在插帧”。
- **备份与回滚**：
  - 写前复制 `C:\ProgramData\NVIDIA Corporation\Drs\nvdrsdb0.bin`、`nvdrsdb1.bin` 到 `data/backups/<stamp>-drs`。
  - 记录目标 profile 的原始 setting 值（可空）。
  - 恢复 = 还原两个 bin + `NvAPI_DRS_ReloadSettings`，或逐项 SetSetting 回原值。
- **权限**：需管理员（启动器本身已提权）；NVAPI 初始化失败不阻断游戏，只降级。
- **顺序**：必须先写 DRS 再启动游戏（NVIDIA 要求启动前生效）。

### 4.3 判定流程（启动后 5–10 秒）

```
probe(pid):
  modules 含 nvpresent    → SM_IN_PROCESS = True
  windows 含 nvpresent    → SM_IN_PROCESS = True
  ReShade2.ini 存在       → SECOND_RUNTIME = True
  ReShade.log 中 NR-VERDICT state != OFF 且 reason != nr_disabled → NR_ON
  ReShade.log 中 wwmi/3DMigoto 初始化行（或 Mod 目录被读取）      → MOD_ON
```

判定矩阵：

| SM_IN_PROCESS | SECOND_RUNTIME | NR_ON | 结论 |
|---|---|---|---|
| 否 | – | – | 插帧没进来：看 DRS 值 / HAGS / 显示拓扑 / App 版本 |
| 是 | 是 | 否 | add-on 绑错运行时：本期失败，提示“插帧与 Mod 二选一” |
| 是 | 否 | 是 | **成功**（三者共存） |
| 是 | 是 | 是 | 观察项：记录并继续，标黄 |

### 4.4 为什么不采用参考包的 ASI 链（本期）

- 代价：改注入架构 → 所有 Mod 用户的 `d3dx.ini`/加载器行为变化，回滚成本高，且与 XXMI 官方更新冲突。
- 触发条件：P0 实验证明“现有链路下 SM 一旦生效，add-on 必然绑错运行时”，且 DRS 侧无解 → 升 P2 改 ASI。
- 参考包 `Bin.zip` 已过期（D6），不作为实现依据。

### 4.5 组件版本矩阵（锁定）

| 组件 | 版本/大小 | 来源 |
|---|---|---|
| ReShade | 6.8.0.3 | `payload\XXMI\WWMI\reshade\d3d12.dll` |
| RenoDX DLSS5 | v7.5.0-rc2 / 2,350,592B | 同上 `renodx-dlss5.addon64` |
| nvngx_dlssnr | 50 / 40 / 20-30 / universal | `assets/dlss5-runtimes` |
| 参考包 ReShade 6.3.1 | 仅对照，不引入 | — |

## 5. 数据与接口变更

- `AppConfig` 新增：`coexist: bool=False`、`drs_managed: bool=False`、`drs_backup: str=""`、`sm_target_exes: list[str]=[]`、`coexist_last_verdict: str=""`。
- 新模块 `core/nvidia_profile.py`：NVAPI DRS 会话、profile 查找/创建、设置读写、备份/恢复；纯 ctypes，无第三方依赖。
- 已有 `core/nvidia_smooth_motion.py`：探针 + `nvidia_environment()`（adapters/HAGS/App 版本）。
- `core/dx11_injector.py`：启动前 gate（DRS 写入失败→降级并记录）、启动后探针（已接）、判定结果写入返回值。
- 诊断包新增 `nvidia-sm.txt`（已实现）与 `drs.txt`（新增：profile 名、`0xB0CC0875` 现值、备份路径、HAGS、App 版本）。
- 错误码：`E040 SMOOTH_MOTION_UNAVAILABLE`、`E041 DRS_WRITE_FAILED`、`E042 DRS_RESTORE_FAILED`。

## 6. 边界与异常

| 场景 | 行为 |
|---|---|
| 非 N 卡 / 驱动 < 581.08 | 直接判不可用，不写 DRS |
| NVAPI 初始化失败 | 降级：不写系统，提示手动在 App 打开 |
| 双显卡 + 虚拟显示（客户机） | 若 SM 始终不进进程：输出“显示输出路径不支持”，给出切独显直连/关虚拟显示的整改项 |
| 提权进程收不到 SM | P0 先验证；命中则提示以普通权限启动游戏（与“注入需提权”冲突，需在同一 PRD 里给出取舍） |
| 游戏更新覆盖 `nvngx_dlssnr` / `ReShade.ini` | 每次启动前按哈希补齐（已有 `ensure_managed_reshade`） |
| SM 生效但 NR 掉 | 判失败，提示二选一，不假装成功 |
| 用户手动关 SM | 探针检测到后提示“共存模式未生效” |

## 7. 验收标准

- [ ] **AC1 本机（RTX 4060 单 N 卡）**：连续 3 次启动，三条件同时成立。
- [ ] **AC2 云电脑**：同 AC1；若硬件路径不支持，必须输出可执行的整改结论（不是“未知”）。
- [ ] **AC3 客户机复现（5060+780M+虚拟显示+提权）**：同 AC1 或同 AC2 的结论。
- [ ] **AC4 失败路径**：任一条件不成立，10 秒内给出具体判定（DRS/模块/窗口/运行时/NR）。
- [ ] **AC5 回滚**：恢复后 `nvdrsdb0/1.bin` 与启动前哈希一致；游戏目录无新增文件。
- [ ] **AC6 诊断包**：含 `nvidia-sm.txt` + `drs.txt`，能判定上述矩阵。
- [ ] **AC7 零污染**：安装前后游戏目录官方组件哈希清单完全一致。
- [ ] **AC8 回归**：现有 122 个单测全绿；DX12 模式行为不变。

## 8. 测试计划

- **单测**：DRS 结构体打包/解包（mock NVAPI）、探针三信号、判定矩阵、备份恢复幂等。
- **集成**：临时目录模拟 `Win64` + `reshade`，验证部署/补齐/回滚。
- **E2E（三台机）**：脚本化 `启动 → 8 秒 → 探针 → 导出诊断 → 断言矩阵`，不依赖人工看画面。
- **对照实验**：同一套 payload 下，仅切换 DRS（SM 开/关）各跑一次，比较 `ReShade.log` 运行时数与 `NvPresent` 出现时机。

## 9. 分期

| 阶段 | 内容 | 退出条件 |
|---|---|---|
| **P0（先做）** | 现有链路实验：手工写 DRS 开 SM，本机跑一次，采 `nvidia-sm.txt` + `ReShade.log` | 得到“SM 能否进进程 / 进了是否绑错运行时”的确定结论 |
| **P1** | 启动器一键：`nvidia_profile.py` + 启动前 gate + 判定 + 回滚 + `drs.txt` | AC1/AC4/AC5/AC6 通过 |
| **P2** | 云电脑 + 客户机验证；必要时改 ASI 链（需重新确认游戏侧边界） | AC2/AC3 通过 |

## 10. 风险与回滚

- **改 DRS 是系统级动作**：只改目标 profile 的两个设置项，写前备份 `nvdrsdb0.bin`/`nvdrsdb1.bin`；恢复脚本 `restore_drs()` 一键还原。
- **注入失败**：回退到当前 DX11 模式（现网可用状态），不清 Mod。
- **不可逆操作**：无。不碰游戏官方组件、不换 add-on 版本。

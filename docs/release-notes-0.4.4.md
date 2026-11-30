# 鸣潮 DX11 / DX12 三模式启动器 v0.4.4

发布日期：2026-11-30

## 修复：DX11 启动时误判为 Overtone，反复重装冻结配置

现象：用 0.4.x 便携包启动 DX11 后，人物模型会消失；换回 0.2.30 启动 DX11
正常。

对比 0.2.30 与 0.4.x 的启动流程后定位到：

- 便携包第一次运行时，如果 `Win64` 里正放着 Timbre/Overtone 的
  `dxgi.dll`/`d3d12.dll`/`dxcompiler.dll`/`overtone.settings.json`，这些文件会被
  冻结进 `data\modes\baseline`（DX11 基线）；
- 0.4.x 的 `detect_mode()` 只要看到 `Win64\dxgi.dll` 是 Overtone 的 pin，就判定
  当前是 **Overtone** 模式，于是每次点「开始 DX11」都会走一次完整模式切换：
  备份、删除 `Win64` 代理、再把冻结的 `Engine.ini`、`UserEngine.ini`、
  `XXMI Launcher Config.json`、`d3dx.ini`、`d3dx_user.ini` 覆盖回游戏目录；
- 0.2.30 没有 Overtone 模式，`detect_mode()` 把同一份文件认作 DX11 基线，
  直接启动，不碰这些配置。

反复用旧快照覆盖游戏配置，会让游戏/XXMI 维护的 LOD、流送与 Mod 选项回到
冻结时的状态，WWMI 只带基础网格、切到 LOD 时模型就不见了——这就是“人物模型
消失”。

0.4.4 修正：

- `detect_mode()`：当 `Win64\dxgi.dll` 与基线**都是** Overtone pin（DX11 和
  Overtone 在磁盘上完全相同）时返回 `None`，由已保存的 `config.mode` 决定，
  不再强行判定为 Overtone；
- `dx11_plan()`：`Win64` 里的文件与冻结基线**逐字节一致**时，它已经就是
  DX11 基线状态，不再要求删除（Overtone 宿主 pin 才算；ReShade 代理仍按原逻辑
  清理）。这样 `verify_plan()` 通过，「开始 DX11」直接启动，不再重装冻结配置。
  与基线不一致的文件（例如 Timbre 在基线冻结后重新部署的 Overtone）仍按原逻辑
  删除；
- 模式切换不再用旧快照覆盖游戏/Mod 配置：`Engine.ini`、`UserEngine.ini` 只在
  上一次是 **DX12** 时恢复（只有 DX12 会改写它们）；`d3dx.ini`、`d3dx_user.ini`、
  `XXMI Launcher Config.json` 在普通切换中完全不动（`d3dx_user.ini` 保存用户
  当前的角色 Mod 选项）。「恢复 DX11 基线」按钮仍然恢复全部文件；
- `Application.overtone_deployed()`：同时要求 `config.mode == "overtone"`，
  避免 DX11 下因为 `Win64` 残留 Overtone 文件而误跑 Overtone 库同步/F7 菜单。

## 验证

- 全量测试 224 项通过。新增 4 项（`tests/test_dual_mode.py`）：
  - 基线里的 Overtone 宿主文件与 `Win64` 一致时保留、计划校验通过、
    `detect_mode()` 返回 `None`；
  - 与基线不一致的宿主文件仍删除；
  - 宿主文件不在基线里（Timbre 后部署）时仍删除；
  - 普通切换不生成 `Engine.ini`/`d3dx_user.ini` 的安装项，只有「恢复基线」
    才恢复它们。
- 实机（用现有 `data\modes\baseline` 只读演算）：`config.mode = dx11` 且
  `Win64` 残留 Overtone 文件时，`detect_mode()` 返回 `None`、
  `verify_plan(dx11_plan)` 返回空，「开始 DX11」走“已就绪，直接启动”，
  不再做 `switch-*-to-dx11` 备份，也不再改写 `Engine.ini`/`d3dx_user.ini`。

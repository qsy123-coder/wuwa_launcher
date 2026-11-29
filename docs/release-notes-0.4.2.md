# 鸣潮 DX11 / DX12 三模式启动器 v0.4.2

发布日期：2026-11-29

## Overtone 一键配置：自带 Timbre，新 Mod 自动入库

0.4.1 的 JASM 库切换已经能找对 `Mods` 目录，但 JASM/XXMI 安装的是 3DMigoto
格式，Overtone 只认 Timbre 生成的 `overtone.mod.toml`。上一版仍要用户自己找
Timbre、手动导入，PC212 上就是因为没有 `timbre.log`，Home 一直是 0 个 Mod。

0.4.2 把这条链路做成一次点击：

- 便携包新增 `payload\timbre\`，自带 `timbre.exe`、`games\`、许可与声明；
  干净机器不需要另装 Timbre，也不需要设置路径；
- 启动 Overtone 前自动检查库里的 Mod：有新的、未描述的 Mod 时，自动启动
  Timbre 做 intake，完成后再启动游戏；
- 状态栏会显示“发现 N 个 Mod 未描述，正在自动导入（首次 10–60 秒）”，
  完成后显示导入了几个、库里现在几个；
- 自动导入只对**新的或改动过的**未描述 Mod 执行一次；Timbre 跳过的前置/UI
  文件夹会记录在 `data\overtone-intake.json`，之后不会每次启动都等 Timbre；
- `Mod 管理 → Timbre 导入` 也优先使用便携包自带的 Timbre；
- 设置 → 路径新增开关“启动 Overtone 时自动导入新 Mod”，默认开启。

首次启动 Overtone 可能需要多等 10–60 秒（Timbre 正在转换）。导入完成后，
Overtone Home 会自动重读库；新 Mod 在 JASM/Mod 管理里启用即可绘制。

## 0.4.1 的修复继续保留

- Overtone 的 `Library` 会跟随 JASM 的 `ModsFolderPath`，不再看便携包的旧副本；
- Overtone 不加载 ReShade，DX11 / DX12 的 ReShade 与滤镜不变；
- Overtone Home 使用原生覆盖层，F7 留给 Close-up fade。

## 升级说明

- 直接解压覆盖旧便携包即可；`data\` 里的配置和 Mod 开关保留。
- 发布包因为内置 Timbre 增大约 85 MB。
- 仍然不要在 `main` 上直接开发；本版提交在功能分支，推送由维护者确认。

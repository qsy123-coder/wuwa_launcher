# 鸣潮 DX11 / DX12 双模式启动器 v0.2.20

发布日期：2026-11-26

## 诊断包：大日志改为“取尾部”，不再整份丢弃

PC114-0-039 的 0.2.19 诊断包里没有 `d3d11_log.txt`：3DMigoto 日志在卡交换链时一分钟能涨 6 MB 以上，超过 8 MB 上限就被整份跳过。现在：

- `d3d11_log.txt` 与 `Wuthering Waves.log` 一律取**最后 2 MB** 打包（文件头标注原始大小）；
- 新增 UE 引擎日志 `Client\Saved\Logs\*.log`（最近 2 个），用于确认引擎是否进入渲染。

## 排查提示

导出诊断时**游戏必须还在跑**。PC114 两次导出都是游戏退出后 3 秒导的，导致：

- `nvidia-sm.txt` 只能写 `game process: not running`
- 进程探针、3DMigoto 日志都拿不到现场

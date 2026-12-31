# 鸣潮 DX11 / DX12 三模式启动器 v0.6.17（DX12 Overtone 失败日志上报 + 启动器补丁自动更新）

发布日期：2026-12-31

## 一、新增功能

1. **第二个启动方式（DX12 Overtone）失败日志自动上报**
   - 点击「DX12 Overtone」启动未成功（`_start_failed`，含部署失败、启动超时、
     需要管理员权限等错误）时，自动在后台收集日志并上传到隔离服务器：
     `https://43-135-10-175.sslip.io/wuwa/v1/reports`。
   - 上报内容：错误类型/错误码/提示/详情/堆栈、版本号、目标模式 `overtone`、
     安全化的配置快照（不含 proxy 等凭证）、startup.log / last-run.json /
     launcher.log / crash-*.txt / timbre.log / overtone.log / ReShade/游戏日志尾部
     （单文件 192KB，总量 1.5MB 上限，避免超限）。
   - 先落盘到 `<logs>/failure-reports/<id>.json` 再上传；上传失败保留队列，
     下次启动自动重试；不阻塞界面、不弹窗打扰。
   - 新增配置项：`remote_base_url`、`failure_report_enabled`（默认 true）。
2. **启动器补丁包自动检查与更新**
   - 启动后（及手动刷新时）后台检查 `GET /wuwa/v1/launcher/latest`；发现比当前
     版本更新的启动器版本时弹窗提示「立即更新 / 稍后」，确认后自动下载补丁包
     （带百分比进度条）、校验补丁 zip 与 exe 的 SHA-256、重命名替换当前
     `WuWaLauncher-Standard.exe`（或管理员版 `WuWaLauncher.exe`）并自动重启新版本。
   - 支持 `variants` 按当前 exe 名称选择对应补丁；更新失败自动回滚旧 exe，
     保留 `.old` 备份并在下次启动清理。
   - 新增配置项：`launcher_update_enabled`（默认 true）。

## 二、服务端（lan-ai 项目，腾讯云隔离部署）

- 新增 `wuwa-net/server.py` + `deploy.sh` + `README.md`（lan-ai 仓库 `main`，
  commit `005a80a`），标准库 HTTP 服务：
  - 上报接收：`POST /v1/reports`（`X-Wuwa-Token: wuwa-launcher-v1`，≤4MB，按 IP 限速）
  - 更新清单：`GET /v1/launcher/latest`
  - 补丁下载：`GET /files/<name>`
  - 管理员查看：`GET /v1/admin/reports`、`/v1/admin/reports/<id>`（`X-Wuwa-Admin`）
- 隔离：独立目录 `/opt/wuwa-net`、专用系统用户 `wuwa-net`、仅监听
  `127.0.0.1:18790`、systemd 服务 `wuwa-net`、nginx 仅增加 `location ^~ /wuwa/`；
  不触碰 lan-ai BageVM 站点/数据库/账号池及腾讯云上的 blazecv、tg_feed 等项目。
- 部署主机：`lan-old`（43.135.10.175，腾讯云），公网入口：
  `https://43-135-10-175.sslip.io/wuwa/`。

## 三、验证

- 启动器单元测试：670 个全部通过（新增 `tests/test_failure_report.py`、
  `tests/test_launcher_update.py` 共 23 个用例：日志收集/截断/凭证过滤、
  上传队列重试、版本比较、补丁下载校验/解包/延迟替换回滚、UI 提示与重启流程、
  仅第二个模式失败触发上报、远程配置字段）。
- 服务端单元测试：`wuwa-net/tests/test_server.py` 4 个用例全部通过（健康检查、
  上报/管理员鉴权、非法请求/大包、清单/补丁下载/路径穿越）。
- 真实链路：腾讯云 `https://43-135-10-175.sslip.io/wuwa/health` 200；
  启动器客户端源码真实上报到该服务并由管理员接口读回（E030 测试报告）；
  `/wuwa/v1/launcher/latest` 返回 0.6.17 清单，补丁 zip 从公网下载后 SHA-256、
  解包 exe SHA-256 均校验通过。
- 打包版 0.6.17 真机验收（隔离便携目录副本 + 真机 GUI 自动化）：
  - **DX12 Overtone 失败上报**：在假游戏环境点击第二个启动方式（DX12 Overtone）
    触发启动失败；startup.log 记录 `failure-report: 已上传 id=... logs=6`，
    腾讯云管理员接口收到 `target=overtone`、`version=0.6.17`、`errorCode=E031`、
    `bytes=412181` 的上报；
  - **补丁自动更新**：临时把服务器清单发布为 0.6.18（指向 0.6.17 补丁包），运行
    0.6.17 打包版，启动后弹出「发现启动器新版本 v0.6.18 / 立即更新」；回车确认后
    下载补丁并显示进度，生成 `.new` 与延迟替换脚本，旧启动器退出后自动把原 exe
    改名为 `.old`、替换为补丁 exe 并重启新进程（PID 26156 → 4668）；新 exe SHA-256
    与补丁清单一致，`.old` 保留旧 exe 标记，重启后日志显示 `当前已是最新版本 0.6.17`；
    验收结束已恢复生产清单为 0.6.17。

# 鸣潮 DX11 / DX12 三模式启动器 v0.6.15（添加模组弹窗单 Canvas 零残影）

发布日期：2026-12-29

## 一、问题

- 0.6.14 打包版「Mod 管理」点击右上角「添加模组」仍会出现残影与明显延时，画面像
  绘制不完整的 UI 片段。
- 根因：`AppWindow.choose_add_source()` / `confirm_dialog()` 每次点击都新建一套
  `FlatFrame` 遮罩 + 卡片 + 多个 `FlatLabel` + 3 个 `FlatButton`（共 7+ 个独立 Tk
  子 HWND）。这些子窗口按创建/`place` 顺序逐个映射，DWM 会先合成全屏黑底，再合成
  白色卡片、文字和按钮，形成“黑底/半张卡/按钮逐个出现”的中间帧；关闭时
  `overlay.destroy()` 一次销毁多个子窗口，也会留下旧画面片段。每次点击重复创建/
  销毁窗口树本身也带来额外延迟。

## 二、改动

- 新增 `gui/modal_canvas.py`：
  - `ModalCanvas` 是单个可复用 `tk.Canvas`，把黑色遮罩（Canvas 背景）、白色卡片、
    标题、正文、按钮矩形与文字全部作为同一个 Canvas 的绘制项，一次显示/一次重绘，
    不再产生多个子 HWND 的分步合成；
  - 按钮命中测试、悬停反色、`Esc` 取消都在同一个 Canvas 内处理；
  - `_open()` / `show()` 分离，显示前 `update_idletasks()` 确保完整绘制；
  - 关闭使用 `place_forget()` 复用同一 Canvas，不再销毁/重建控件；
  - 支持两按钮确认框（`confirm_dialog`）与三按钮添加模组选择卡
    （选择压缩包 / exe、选择文件夹、取消）。
- `gui/app_window.py`：
  - 启动时创建唯一 `_modal_canvas = ModalCanvas(self)`；
  - `confirm_dialog()` 与 `choose_add_source()` 改为调用 `ModalCanvas.show()`，
    保留原有 `suspend_click_overlay()` / `resume_click_overlay()` 模态深度保护与返回语义；
  - 关闭窗口时调用 `hide_now()` 终止未关闭的模态；
  - 模态打开期间跳过 resize 快照抓取（`_refresh_resize_snapshot` 检查 `_modal_depth`
    与 `modal.active`），避免把模态画面抓进快照缓存。
- 版本号 0.6.15，639 个单元测试通过。

## 三、验证

- 639 个单元测试通过（`py -3.12 run_tests.py`），新增 `tests/test_modal_canvas.py`：
  - 选择卡只使用一个 Canvas，复用后主窗口子控件数量不增加；
  - 三个按钮右对齐且不重叠，点击命中返回值正确；
  - 点击遮罩空白不关闭，`Esc` 返回取消值；
  - 主按钮悬停黑底白字/白底黑字切换正确；
  - `confirm_dialog` / `choose_add_source` 委托给单一模态 Canvas，返回值和模态深度正确；
  - 窗口关闭会中止活动模态。
- 打包版 0.6.15 真机验证（`WuWaLauncher-Standard.exe`，隔离环境 + 假 Mod 库，不录屏，
  改用 Win32 子窗口计数与 `WindowFromPoint` 时间戳）：
  - 窗口标题 `鸣潮 DX11 / DX12 三模式启动器  v0.6.15`；
  - 点击「Mod 管理」→「添加模组」后，模态层是一个覆盖完整客户区（1680×1140）的
    单个 TkChild Canvas（HWND 593466），没有新增顶层窗口，也没有卡片/标签/按钮等子窗口；
  - 首次打开仅新增 1 个模态 Canvas 子窗口；关闭后再次打开复用同一 HWND，新增子窗口数 0；
  - 从脚本发送按下到检测到全屏 Canvas 可见约 36ms（总耗时 56ms，其中 20ms 为脚本
    按下前定位光标等待）；
  - `Esc` 与点击「取消」均能在 150ms 内关闭模态并回到 Mod 页面；关闭窗口后
    `last-run.json` 为 `phase=exit, code=0`，进程正常退出。

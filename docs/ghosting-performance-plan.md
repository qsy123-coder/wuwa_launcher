# 启动器拖影与性能优化计划

- 状态：Phase 1–5 已实施（2026-12-26），待后续真实录屏回归
- 日期：2026-12-26
- 适用版本：0.6.0（`feat/mods-delete-watch` 之后）
- 目标平台：Windows 10/11 x64，Python 3.12 + CustomTkinter/Tk

## 0.1 追加实施记录（2026-12-29，v0.6.15）

- 新增 `gui/modal_canvas.py`：`AppWindow.confirm_dialog()` / `choose_add_source()` 改为复用
  单个 `ModalCanvas`（一个 Canvas 绘制黑底、白卡、文字与按钮），不再每次点击创建/销毁
  7+ 个 Tk 子窗口；显示前 `update_idletasks()`，关闭用 `place_forget()`。
- `AppWindow` 初始化时创建唯一 `_modal_canvas`；模态期间跳过 resize 快照抓取；关闭窗口
  调用 `hide_now()`；模态支持按钮命中、悬停反色与 `Esc` 取消（保存/恢复原焦点）。
- 真机（打包 exe，非录屏）用 Win32 子窗口/顶层窗口计数与 `WindowFromPoint` 时间戳验证：
  首次打开仅 +1 个全客户区 Canvas 子窗口（无新增顶层窗口），第二次复用同一 HWND
  （+0 子窗口）；按下→可见约 36ms（总 56ms 含脚本 20ms 等待）；`Esc`/取消均可关闭。

## 0. 实施记录（2026-12-26）

已按 Phase 1–5 完成：
- `ClickAtomicOverlay` 增加 owned-window 绑定；`AppWindow` 增加 `suspend/resume_click_overlay`
  模态深度保护，点击快照在模态/原生文件框/最小化期间不显示；`FlatButton atomic=False`
  用于 Mod 页操作按钮；`confirm_dialog`/`choose_add_source`/文件框调用前后正确隐藏/恢复。
- `FlatSwitch` 改为单 Canvas 自绘（无 CTk 子窗口）；ModsPage 根、搜索框、旧复选框改用
  `FlatFrame`/`FlatEntry`/`FlatCheckBox`；列表按 mod id 做行 diff，只创建新行、销毁删除行、
  复用已有行与缩略图；开关/删除成功只更新目标行/单行移除，不再全量 `refresh()`；
  `mod_watch` 对自身增删设置 1.5s 抑制避免重复刷新；状态徽标/开关/删除/缩略图统一 rowspan 居中，
  徽标固定 72×32，详情不再跨徽标列遮挡。
- 最小化/还原：新增 `<Unmap>/<Map>` 处理，最小化隐藏覆盖层、取消 remap/snapshot 定时器并
  `detach_inactive` 只保留当前页；还原先保持当前页并 `update_idletasks`，延迟 220ms remap、
  300ms 刷新快照；最小化期间禁止 remap/snapshot/atomic settle。
- 真实 GUI 验收（隔离 Mod 库 + 真实 Timbre）：开关点击 0.55s 完成且行对象不变、无覆盖层；
  三行徽标/开关/删除/缩略图中心线一致（误差 0px，全部完整显示）；删除 1.32s 完成、只移除
  目标行（另一行对象保持不变）；添加模组选择卡显示时 `overlay_visible=False`、`modal_depth=1`；
  `iconify/deiconify` 最小化后 `minimized=True/detached=True/overlay_visible=False`，还原后
  状态恢复且 Mod 页映射；新增单测后总计 553 个测试通过。

## 1. 用户反馈的问题

1. Mod 管理页点击「删除」、启用/停用开关时仍有拖影/残影；行内「已停用 / 已启用」
   状态徽标与开关、删除按钮垂直位置没有对齐。
2. 在 Windows 任务栏反复点击启动器图标做最小化/还原时，拖影和内容分离明显。
3. 点击「添加模组」「选择压缩包 / exe」、原生文件框、以及「Timbre 导入」「重扫 Mod 库」
   等按钮后，切换/更新界面时仍有拖影。
4. 继续沿用之前的性能优化方案：
   - 单主窗口（`AppWindow` + `PageStack`，不创建额外顶层窗口）；
   - 热路径使用 `widgets.py` 自绘单 Canvas 控件，不在热路径引入 CTk 多层子控件；
   - 点击/切换以单帧原子更新为目标，不增加全局阻塞重绘；
   - 后台线程只经 `make_threadsafe_post` 队列更新 UI，不在后台调用 Tk API。

## 2. 现状排查结论

| 位置 | 现状 | 问题 |
|---|---|---|
| `gui/click_overlay.py` | 点击时用屏幕 DC `BitBlt` 抓整个窗口快照，创建独立的 `WS_POPUP \| TOPMOST` 覆盖窗，`show_window_at` 后靠 `after_idle` 的 `_settle_atomic` 隐藏 | 快照窗不随主窗口最小化/还原；打开窗口内模态层（确认框、添加模组选择卡）或原生文件框时仍可能停留在最上层；动态创建的模态/行控件与快照窗生命周期不一致 |
| `gui/app_window.py::_atomic_press/_settle_atomic` | 所有带 `WuWaAtomic` 的控件点击都触发快照；`_settle_atomic` 里 `update_idletasks() + update()` 后再 `overlay.hide()` | 异步任务（toggle/rescan/import）在 `after_idle` 之后才真正刷新界面时，快照早已撤掉；随后全量重建列表产生多帧中间态/拖影；任务栏最小化/还原时没有 `<Unmap>/<Map>` 处理，覆盖窗和快照缓存可能残留 |
| `gui/app_window.py::PageStack` | 4 个页面（含设置子标签）常驻 `grid` 映射并叠放；`_remap_pages` / `_refresh_resize_snapshot` 可在最小化期间被定时器触发 | 任务栏最小化/还原动画中多个隐藏页面和大量子 HWND 参与 DWM 合成，背景/内容分离；还原瞬间可能映射全部页面并重绘 |
| `gui/mods_window.py::_render_native_list` | 每次刷新/开关/删除/目录变化都 `destroy()` 所有行再逐行重建 | 每行创建 FlatFrame + FlatThumbnail + FlatSwitch（CTkFrame 嵌套）+ 删除 FlatButton + 多个 FlatLabel，约 10+ 个子 HWND/行，16+ Mod 时一次刷新销毁/创建 150+ 窗口；每次重建后还要递归 `_apply_atomic_tags` |
| `gui/widgets.py::FlatSwitch` | 用 `ctk.CTkFrame` + 内部 `ctk.CTkFrame` 旋钮实现 | CTkFrame 带多层内部 Canvas/子窗口，点击后 `configure` 异步重绘，是 Mod 行内拖影和点击耗时的主要来源之一；也是状态徽标/开关/删除按钮视觉不对齐的间接原因 |
| `gui/mods_window.py::_native_toggle/_native_toggle_done` | 开关后台 IPC 成功后调用 `self.refresh()` → `rescan + mod_index + library + loadout + presets` → 全量渲染 | 一次开关触发 5 个 IPC 与整页/整列表重建，拖影窗口被放大；`set_mod_states` 返回值本身已含结果 |
| `gui/mods_window.py::_native_delete_mod/_native_delete_done` | 删除确认后后台 `delete_mods`，完成后 `refresh()` 全量重建 | 删除前后列表全量重建；确认框是动态 `FlatFrame` 叠加层，和点击快照叠在一起造成过渡残影 |
| `gui/mods_window.py::_add_native_row/_add_row` | 状态徽标 `state_label` 在 `row=0, column=2, pady=(10,0)`，开关与删除按钮在 `rowspan=2` 垂直居中 | 徽标顶部对齐、开关/删除居中，三者中心线不一致；不同行（已启用/已停用）视觉高度不齐 |
| `gui/app_window.py::confirm_dialog/choose_add_source` | 使用 `place` 全窗口黑色遮罩 + `wait_variable` 阻塞；调用前不通知点击覆盖层隐藏 | 点击按钮的旧快照覆盖层在新模态层之上短暂停留，产生旧画面 → 黑底 → 新画面的叠影 |
| `gui/launch_page.py` | 已改为单 Canvas、`fast_live_resize`、缓存字宽 | 启动页本身热点已优化；但 `FlatSwitch`/Mod 页热点和全局点击覆盖层仍会拖累整体感受 |

## 3. 根因归纳

1. **全窗口外部快照层与模态/原生对话框冲突**：`ClickAtomicOverlay` 是独立
   topmost 原生窗口，不参与 Tk 的窗口层级/父子关系；打开确认框、添加模组选择卡、
   `filedialog`、或最小化主窗口时，它可能晚于预期隐藏，形成旧画面叠加。
2. **点击覆盖层对“异步完成后才变化”的动作无效且有害**：开关/删除/导入的回调只是
   启动后台线程，真正重建界面发生在数百毫秒后；覆盖层在 `after_idle` 就撤掉，之后
   全量重建列表的中间帧直接暴露，表现为“点击时拖影”。
3. **Mod 列表全量销毁重建 + CTk 嵌套子控件**：每行使用 `FlatSwitch`（CTkFrame 多层
   子窗口）并且在每次刷新时重建全部行/缩略图/标签，DWM 需要合成大量子 HWND 的
   入队/销毁；点击反馈和新布局不是同一帧完成。
4. **最小化/还原没有专门生命周期**：没有监听 `<Unmap>`/`<Map>`/`WM_SYSCOMMAND`；
   topmost 覆盖窗、待执行的 remap/snapshot 定时器和 4 个常驻页面在任务栏动画期间
   继续工作，导致反复点击任务栏图标时出现拖影/内容分离。
5. **动态添加的操作按钮/模态按钮没有统一的原子策略**：`_apply_atomic_tags` 是启动时
   和渲染后递归加的，动态弹出的选择卡按钮、行内删除按钮、FlatSwitch 内部 CTk 画布
   的绑定/层级不稳定，策略不一致。

## 4. 优化方案

按“先消除错误路径，再减少重建和子窗口，最后处理系统最小化动画”的顺序分阶段实施；
每阶段独立提交、独立录屏验收，出问题可单独回退。

### Phase 1：修正点击快照与模态/异步动作策略（优先）

文件：`gui/app_window.py`、`gui/click_overlay.py`、`gui/widgets.py`

1. **引入显式模态/异步保护**
   - `AppWindow` 增加 `_modal_depth`、`_atomic_suppressed` 状态；
   - `confirm_dialog()`、`choose_add_source()`、`on_add_mods()` 打开原生文件框前
     调用 `_hide_click_overlay(suppress=True)`：立即 `overlay.hide()`，取消
     `_atomic_job`，并在模态返回前不允许新的快照显示；
   - `_settle_atomic` 增加 `winfo_exists()`、`state()=="iconic"`、`_modal_depth>0`
     守卫，禁止在模态/最小化/正在关闭时显示或保留快照。
2. **缩小快照使用范围**
   - 仅对“会一次性替换多个 Canvas/页面的操作”（页面导航、启动方式切换、设置子标签
     切换等）启用 `WuWaAtomic` 快照；
   - 对「删除」「开关」「添加模组」「Timbre 导入」「重扫 Mod 库」「刷新」等按钮/行控件
     不再走全窗口快照覆盖层，改为 **同步单帧局部更新**（Flat 控件只重绘自身
     Canvas/状态徽标，DWM 自然按一帧合成）；
   - 为 `FlatButton` 增加可选 `atomic=True/False`（默认按旧行为，Mod/对话框按钮显式
     `atomic=False`）；或统一由命令元数据标记，避免遗漏动态控件。
3. **修复覆盖层生命周期**
   - `ClickAtomicOverlay` 创建时记录主窗口顶层 HWND，覆盖窗始终作为 owned window
     （`GWLP_HWNDPARENT` 绑定主窗口）并保持 `HTTRANSPARENT`；
   - 监听主窗口 `WM_SHOWWINDOW`/`WM_SIZE`（minimize/restore）事件时强制隐藏覆盖窗，
     禁止覆盖窗脱离主窗口独立停留在桌面；
   - `_settle_atomic` 使用一次 `update_idletasks()` + 必要的 `after_idle` 分帧，
     避免 `update()` 重入 `wait_variable`；隐藏后刷新 resize 快照缓存；
   - 增加全局 `_hide_click_overlay()` 并在 `WM_DELETE_WINDOW`、最小化、模态打开时调用。

验收：点击删除/开关/添加/导入按钮时，屏幕帧序列没有旧覆盖窗残留；确认框和文件框
出现时不存在旧画面叠层。

### Phase 2：Mod 管理行与控件轻量化、增量更新、对齐修复

文件：`gui/widgets.py`、`gui/mods_window.py`

1. **FlatSwitch 改为单 Canvas 控件**
   - 重写 `FlatSwitch`（或新增 `FlatCanvasSwitch` 并替换调用点）为 `tk.Canvas`：
     自绘白/黑轨道、滑块位置、2px 边框、hover 粉色边框、点击状态切换；保留
     `variable`、`command`、`set()`、`configure()` 接口；
   - 去掉 CTkFrame + 内部 CTkFrame 旋钮的多层子窗口，点击反馈同帧完成；
   - 同步检查其他热路径 CTk 控件（ModsPage 根 `ctk.CTkFrame`、搜索框 `CTkEntry`、
     旧回退复选框 `CTkCheckBox`），改为 `FlatFrame` / `FlatEntry` / `FlatCheckBox`。
2. **Mod 行增量维护而不是全量销毁重建**
   - 维护 `self._row_widgets: dict[str, ModRow]`（key 用 mod id/path），保存行容器、
     开关、状态徽标、删除按钮、缩略图引用；
   - 刷新时按 mod id/path 做 diff：已存在且未变化的行只更新文本/开关/状态徽标；
     删除的 mod 仅 `destroy()` 对应行；新增 mod 插入新行并加载缩略图；
   - 搜索过滤优先 show/hide 行，复用现有行/缩略图；滚动区域只重算一次；
   - `_apply_atomic_tags` 不再对整棵列表树递归遍历（若关闭行/按钮快照则无需标记；
     仍需要时只标记新行根节点）。
3. **开关与删除不再触发全量 refresh**
   - `_native_toggle`：保留点击后本地乐观状态；IPC `set_mod_states` 成功返回后，
     只更新该行徽标/开关/内部 `_native_mods` 模型；失败再恢复并 `refresh()`；
     不再在成功路径调用 `refresh()` 做 `rescan/mod_index/library/loadout/presets`；
   - `_native_delete_mod`：确认并 `delete_mods` 成功后，从模型移除该行、销毁单行、
     更新计数/摘要；失败保留行并提示；外部 watcher 刷新与自身操作去重；
   - `_native_import` / `_native_sync` / `_on_add_mods` 安装完成后走 diff 刷新；
   - 后台完成用 `after_idle` 合并为一次 UI 提交，避免逐行 configure 产生中间帧。
4. **对齐修复**
   - 行级统一三列控件：状态徽标、开关、删除按钮都采用 `row=0,rowspan=2`
     （或统一容器内垂直居中），去掉徽标 `pady=(10,0)`；
   - 状态徽标固定宽度/高度（如宽 62、高 24），已启用/已停用同尺寸；
   - 详情文本列 `columnspan` 与徽标列划分清楚，避免已启用/已停用行内容基线偏移；
   - 通过截图和几何验收：每行徽标/开关/删除按钮的垂直中心差 ≤ 2px，各行行高一致。

验收：16+ Mod 列表点击开关 `< 1 帧可见变化`，无残影；删除只移除一行；外部新增/删除
仍 ≤ 1s 自动同步；三控件中心对齐误差 ≤ 2px。

### Phase 3：添加模组 / 导入流程的模态与忙碌态性能

文件：`gui/mods_window.py`、`gui/app_window.py`、`gui/widgets.py`

1. **模态选择卡零残影**
   - 点击「添加模组」时不触发全窗口点击快照；`choose_add_source` 创建遮罩/卡片前
     确保 `_click_overlay` 隐藏、旧 `_atomic_job` 取消；
   - 选择卡及卡片内按钮使用 Flat 单 Canvas 控件，不经过 `CTk`；`wait_variable` 期间
     不安排额外重绘；
   - 点「选择压缩包 / exe」「选择文件夹」进入原生文件框前再次强制隐藏覆盖层，
     文件框返回后只做一次忙状态 + 列表 diff 刷新，不重建全部页面。
2. **忙碌状态批量更新**
   - `_set_busy` 更新操作按钮状态时合并到单次 `after_idle`，避免逐个
     `FlatButton.configure` 触发连续重绘；
   - 安装/导入期间只更新 banner 文本与受影响行，不重建搜索框、信息栏、行列表；
   - 安装完成后的回调使用行 diff（新增/覆盖行局部替换），缩略图缓存按 `_thumb_key`
     复用。
3. **解压/导入后台线程与 UI 解耦**
   - 确认现有后台线程全部经 `make_threadsafe_post` 投递；UI 线程只做最终 diff，
     不在回调里执行磁盘/IPC。

验收：点击「添加模组」、选择 zip/exe/folder、取消文件框、完成安装各阶段 60fps
录屏无旧层残留；选择卡出现立即响应。

### Phase 4：任务栏最小化/还原生命周期与整体合成性能

文件：`gui/app_window.py`、`gui/click_overlay.py`、`gui/widgets.py`、`gui/mods_window.py`

1. **最小化/还原感知**
   - 在 `AppWindow` 绑定 `<Unmap>` / `<Map>`（或 Win32 `WM_SYSCOMMAND`
     `SC_MINIMIZE/SC_RESTORE` 的 Tk 等效处理）：
     - 最小化时：立即隐藏 `ClickAtomicOverlay`；取消 `_atomic_job`；
       停止/延后 `_resize_snapshot_job`、`_remap_pages_job`、`_live_resize_job`；
       `PageStack.detach_inactive(current)` 仅保留当前页，减少任务栏动画合成层；
     - 还原时：先确保当前页显示并 `update_idletasks()`；延迟（idle/约 150–250ms）
       再 `remap_all` 并刷新快照缓存；不立刻 `ShowWindow(overlay)`；
       避免 `_handle_resize_configure` 在还原首帧触发 resize preview。
   - `ClickAtomicOverlay` 的 owned-window 关系与最小化隐藏保证任务栏动画期间不会
     有独立 topmost 窗口悬浮。
2. **减少根窗口/页容器嵌套子窗口**
   - 清理剩余热路径 CTk 容器（ModsPage 根、Sidebar/PageStack 视 profiling 结果评估，
     先做 ModsPage/FlatSwitch/搜索框）；避免在页面常驻映射时让大量隐藏 CTk 子窗口
     参与还原动画；
   - 确认所有页面仍只在单个主窗口内，`PageStack` 保持单映射/`tkraise` 语义，
     不重新引入多顶层窗口。
3. **快照缓存与检查频率**
   - 最小化/还原、页面切换后统一用 `schedule_...` 单次刷新，禁止叠加多个
     `after` 定时器；检查 `_refresh_resize_snapshot` 仅在 stable 非 iconic 状态执行；
   - 统计 `WM_PAINT`/帧耗时（新增可选 debug 日志）确认还原首帧无明显白屏/内容分离。

验收：任务栏图标连续快速点击 10 次（最小化/还原循环）60fps 录屏逐帧检查，
无旧画面残留、无背景/内容分离；还原后首帧为完整当前页面；启动页 `fast_live_resize`
和页面切换性能不回退。

### Phase 5：回归测试与真实启动验收

1. **单元测试**
   - `tests/test_widgets_switch.py`：FlatSwitch 单 Canvas 状态/点击/变量同步；
   - `tests/test_mods_ui_diff.py`：行 diff 添加/删除/更新、过滤复用、对齐尺寸计算；
   - `tests/test_window_lifecycle.py`：模态期间覆盖层抑制、最小化隐藏/还原调度、
     `_settle_atomic` iconic 守卫；
   - 保留现有 536 个测试全部通过。
2. **真实 GUI 验收（隔离 `%APPDATA%`/`%LOCALAPPDATA%` + 临时 Mod 库，不污染真实库）**
   - 录屏/逐帧采样：点击删除、启用/停用、添加模组、选择 exe/zip、Timbre 导入、
     重扫 Mod 库；确认每步没有旧帧残留；
   - 对齐：自动读取每行状态徽标/开关/删除按钮 `winfo_rooty + height/2`，误差 ≤ 2px；
   - 外部目录增删同步：新增/删除 Mod 文件夹后列表 ≤ 1s 自动刷新，删除仍进入回收站；
   - 任务栏：真实点击任务栏图标 10 次最小化/还原，录屏检查无拖影/分离；
   - 性能基线：Mod 列表 16+ 项时开关点击到徽标变化 ≤ 2 帧，刷新/删除不重建
     不变行，启动页切换/缩放不回退。
3. **构建回归**
   - `build_release.ps1` 生成包并启动 `WuWaLauncher-Standard.exe` 做一次真实启动
     验收，确认 Logo/版本 chip/Mod 管理正常。

## 5. 风险与回滚

| 风险 | 处置 |
|---|---|
| 去掉部分按钮的点击快照后，个别操作仍出现多帧变化 | 该操作本身只更新单个 Canvas/行组件；若仍有问题，优先把该操作改为局部单 Canvas 重绘，不恢复全窗口快速快照轮询 |
| Mod 行增量更新引入状态不同步 | diff key 用 Timbre mod id + path；开关/删除成功以 IPC 返回与 watcher 快照双确认；保留「刷新」手动兜底；为 diff 写单测与真实 Timbre 集成测试 |
| 最小化时 detach 页面导致还原首帧空白 | 还原先映射当前页并 `update_idletasks` 后再延迟 remap；保留 `remap_all` 失败兜底；录制首帧验收 |
| `FlatSwitch` 替换影响设置页/其他调用方 | 保留相同构造参数（master/variable/command/尺寸/border_color）和 `set()` 接口，全局搜索调用点回归 |
| 性能修改影响既有动画/点击原子性 | 按 Phase 独立 commit，逐项录屏前后对比；可单独 revert 对应 Phase |

## 6. 实施顺序与预计改动文件

1. Phase 1：`src/wuwa_dx12_launcher/gui/app_window.py`、`click_overlay.py`、`widgets.py`
2. Phase 2：`gui/widgets.py`、`gui/mods_window.py`、`gui/settings_page.py`（若有 CTk 热路径）
3. Phase 3：`gui/mods_window.py`、`gui/app_window.py`
4. Phase 4：`gui/app_window.py`、`gui/click_overlay.py`、`gui/widgets.py`
5. Phase 5：新增/更新 `tests/`、`docs/release-notes-0.6.0.md`、`CLAUDE.md` 测试数与验收记录

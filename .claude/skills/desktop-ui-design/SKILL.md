---
name: desktop-ui-design
description: 为 CustomTkinter 桌面应用提供简洁干净、结构清晰的单窗口 SPA 式界面设计与实现规范。重构或新增 wuwa_launcher GUI 页面、配色、布局、组件时使用。
---

# 桌面 UI 设计规范（CustomTkinter · 单窗口 SPA）

本规范面向 `wuwa_launcher` 的 CustomTkinter 界面：**一个主窗口 + 左侧导航 + 右侧页面栈**，
不新开 `CTkToplevel` 业务窗口。目标观感是简洁、干净、克制、信息层级清楚。

## 1. 设计原则

1. **单窗口**：除系统文件选择、UAC、以及必须独立的悬浮菜单外，所有页面都内嵌在主窗口中。
   设置、Mod 管理、备份回退、诊断都是「页面」，不是「窗口」。
2. **克制**：全界面只用一个强调色（accent），其余靠表面层级、细边框和留白区分。
   不做装饰性渐变、纹理、大阴影、emoji 图标。
3. **层级靠三件事**：字号/字重、表面色阶、间距。不要给每个块都套同样的圆角卡片。
4. **信息优先**：主启动页第一屏只保留「当前模式 + 状态 + 主操作」，其余收进导航或折叠区。
5. **状态明确**：每个异步动作都有 loading / success / error 三态；空列表给下一步动作。
6. **文案**：按钮用「动词+对象」（如「开始游戏」「选择目录」），错误说明原因和修复动作，
   同一动作全流程同名。

## 2. 设计 token（唯一来源）

实现时集中放在 `gui/theme.py`（重构时新建），禁止在页面里散落硬编码颜色。

### 2.1 颜色（light, dark 双元组）

| Token | Light | Dark | 用途 |
|---|---|---|---|
| `bg` | `#f6f7f9` | `#111318` | 窗口底色 |
| `surface` | `#ffffff` | `#181b22` | 内容卡片、侧栏 |
| `surface_2` | `#eef0f4` | `#20242d` | 输入框、悬浮、选中底色 |
| `border` | `#e2e5ea` | `#2a2f3a` | 1px 分隔线、卡片描边 |
| `text` | `#15181d` | `#e8eaed` | 主文字 |
| `text_muted` | `#6b7280` | `#9aa3b2` | 次要说明 |
| `accent` | `#2563eb` | `#4f8cff` | 主按钮、选中态、链接 |
| `accent_hover` | `#1d4ed8` | `#3b78f0` | 主按钮悬浮 |
| `success` | `#15803d` | `#4ade80` | 就绪、完成 |
| `warning` | `#b45309` | `#fbbf24` | 需注意 |
| `danger` | `#b91c1c` | `#f87171` | 错误、破坏性操作 |

原则：暗色底不要纯黑 `#000`，亮色底不要纯白大面积铺满；强调色不用于大面积背景。

### 2.2 间距与圆角

- 间距刻度：`4 / 8 / 12 / 16 / 24 / 32`，页面内边距 `24`，卡片内边距 `16`，控件间距 `8/12`。
- 圆角分三级：卡片 `10`、输入/按钮 `8`、小徽标/标签 `6`。不要全界面同一个大圆角。
- 边框统一 `1px`（CTk 用 `border_width=1, border_color=...`），不叠加阴影。

### 2.3 字体

- 统一用系统 UI 字体（Windows 下 `Microsoft YaHei UI` 或 CTk 默认），最多两级：
  - 标题 `20–22 bold`
  - 区块标题 `13–14 bold`
  - 正文 `12–13`
  - 辅助说明 `11` + `text_muted`
- 行宽：说明文字换行宽度控制在 60–80 字符内，不留超长单行。

### 2.4 尺寸

- 主窗口最小 `880×640`，默认 `1040×720`，允许拉伸。
- 侧栏固定宽 `200`（可折叠到 `56` 图标条），内容区自适应。
- 控件高度：按钮 `36`（主按钮 `40`），输入 `36`，列表行 `44–56`。

## 3. 单窗口 SPA 布局

```text
┌──────────────┬──────────────────────────────────────────┐
│              │  Topbar: 页面标题        状态徽标 / 更新 │  56
│  Sidebar     ├──────────────────────────────────────────┤
│  200px       │                                          │
│  brand       │  Page container（同一时间只显示 1 页）   │
│  ─────────   │  24px padding                            │
│  ● 启动      │                                          │
│    Mod 管理  │                                          │
│    设置      │                                          │
│    备份回退  │                                          │
│  ─────────   │                                          │
│  版本/主题   │                                          │
└──────────────┴──────────────────────────────────────────┘
```

- 路由表：`{"launch": LaunchPage, "mods": ModsPage, "settings": SettingsPage, "backup": BackupPage}`。
- 切页用同一容器内的页面实例 `tkraise()`（惰性创建 + 保留状态），不要每次销毁重建；
  页面需要刷新时调用其 `on_show()`。
- 侧栏按钮：透明底、左对齐、选中项用 `surface_2` 底 + 左侧 3px `accent` 指示条。
- 顶栏显示当前页标题、全局状态点（就绪/运行中/错误）与更新入口；不放重复导航。
- **禁止**：`ModsWindow` / `SettingsWindow` / `BackupWindow` 这类 `CTkToplevel` 业务窗口；
  `show_info` / `show_error` / `messagebox` 弹窗改为页内 `InlineBanner` / `Toast`，
  破坏性操作确认用窗内模态遮罩（`CTkFrame` 覆盖层）而不是系统 messagebox。
- 例外：`filedialog`、UAC、以及 `KeyMenuWindow` 这类必须独立的系统级悬浮层。
- 拖放：整窗（或内容区）接收文件拖入，在启动页/Mod 页显示拖入结果提示；保持
  `drop_target.py` 的「只入队、主循环 `_poll` 消费」语义，禁止在窗口过程里调用任何 Tk API。

## 4. 组件规则

- **按钮三级**：primary（accent 实心，一屏最多一个）、secondary（`surface_2` 底+边框）、
  ghost（透明，悬浮变色）。破坏性动作用 `danger` 文字色 ghost/边框，不用大红实心。
- **卡片**：只有确实成组的信息才用卡片；卡片 = `surface` 底 + `border` 1px，不加阴影。
- **状态点**：小圆点 + 文本（`● 就绪`），颜色取 success/warning/danger/idle，不单独用颜色传意。
- **列表**：行高一致，左侧主信息、右侧次要信息/开关，行间用 1px 分隔线而非逐行卡片。
- **空状态**：一句说明 + 一个下一步按钮，不写「暂无数据」。
- **加载**：按钮禁用 + 文案变「处理中…」，长任务显示进度行；不要弹转圈窗口。
- **Toast**：右下角或顶栏下方，3 秒自动消失，错误 Toast 保留到用户关闭。

## 5. CustomTkinter 实现要点

- 颜色一律以 `(light, dark)` 元组写入 `theme.py`，页面引用 token 常量。
- 字体只在 `theme.py` 定义 `font_title / font_section / font_body / font_small`。
- 后台线程不碰 Tk：通过 `queue.Queue` + `after(50, poll)` 回到主线程更新页面，
  回调前检查 `winfo_exists()`。
- 单页存活 widget 控制在 200 以内（`ctk-ui-ux-architect` 经验值）；长列表用分页或
  `CTkScrollableFrame` 并延迟加载。
- 高 DPI：不写死像素位置，使用 grid/pack + weight；`ctk.set_widget_scaling` 不重复设置。
- 主题切换：通过 `on_theme_change` 回调重刷 token 元组颜色，不重建页面。
- 页面类统一接口：`class XxxPage(ctk.CTkFrame): def __init__(self, master, app); def on_show(self)`。

代码模板（tokens、PageStack、Sidebar、InlineBanner、Toast、窗内确认框）见
`references/ctk-recipes.md`。

## 6. 反模式（出现即改）

- 同一圆角+同样阴影的卡片网格、渐变装饰、emoji 当图标、全大写小标签。
- 每页都弹一个 `CTkToplevel`；用 `messagebox` 报普通错误。
- 首屏塞满所有配置项；主按钮一屏多个。
- 硬编码颜色/字体；页面之间复制粘贴同一组件。
- 在拖放窗口过程或工作线程里直接操作控件。

## 7. 交付前检查

- [ ] 全应用只有 1 个主窗口，没有新增业务 `Toplevel`。
- [ ] 颜色、字体、间距全部来自 `gui/theme.py`。
- [ ] 三模式启动页首屏：状态、当前模式、主按钮、错误/修复提示，无多余内容。
- [ ] 每页均有空/加载/错误三态文案。
- [ ] 键盘焦点可见，Tab 顺序合理，Enter 触发主操作。
- [ ] 明/暗两套主题下对比度可读；真实启动一次并检查无 `TclError`。

# 鸣潮 DX11 / DX12 三模式启动器 v0.4.0

发布日期：2026-11-29

## 修复：Overtone 模式下 WWMI / JASM 的 Mod 开关无效

现象：在 `XXMI\WWMI\Mods` 里给 Mod 文件夹加/去 `DISABLED_` 前缀，DX11 生效，
Overtone 完全不变；JASM（Just Another Skin Manager）里关掉的 Mod 在 Overtone
里照样显示，打开也一样没反应。

原因：

- WWMI 的 `d3dx.ini` 用 `exclude_recursive = DISABLED*` 让 3DMigoto 跳过被停用
  的 Mod，前缀是 3DMigoto 的约定；
- Overtone 不读这条约定，它只画 `overtone.profile.toml` 里 `[drawn] selected`
  列出的 Mod，按每个 Mod `overtone.mod.toml` 的 `id` 匹配；
- 所以改名对 Overtone 没有作用，被停用的 Mod 只要还留在 profile 里就会继续加载
  （本机实测：文件夹已改成 `DISABLED_…`，profile 里仍激活）。

## 新增：Mod 管理窗口与文件夹 / profile 双向桥接

- 新增 `core/overtone_mods.py`：
  - 扫描 Overtone 库（默认取 `%APPDATA%\Overtone\settings.ini` 的
    `[Game.wuwa] Library=`，回退 `WWMI\Mods`），识别已转换的 Mod（有
    `overtone.mod.toml`）和只有 `.JASM_ModConfig.json` / `mod.ini` 的未转换 Mod；
  - 把文件夹的 `DISABLED_` 前缀作为唯一状态，重写 profile 的 `[drawn] selected`；
  - 只替换 `selected` 数组内容并递增 `serial`，注释与 `[preset.*]` 原样保留；
  - 写入前备份到 `<库>\.overtone\backups\overtone.profile.toml.<时间戳>`；
  - 检测 profile 在读写之间被 Overtone 改动时自动重试，避免覆盖游戏内操作。
- 新增「Mod 管理」窗口（主界面 / 便携界面）：
  - 每个 Mod 一个开关，拨动即改文件夹前缀并同步 profile；
  - 「从文件夹同步（JASM）」按文件夹状态覆盖 profile；
  - 「全部启用 / 全部停用」批量处理，只写一次 profile；
  - 显示“未入库”“待同步”“仍被 Overtone 激活”等状态；
  - 可勾选“启动 Overtone 前自动按文件夹前缀同步 profile”。
- 启动 Overtone 前自动同步（`--switch overtone`、界面「开始游戏」都走这里）；
  同步失败只提示，不阻断启动。
- 启动器窗口打开期间常驻文件夹监视（`OvertoneModWatcher`，每秒比对一次 Mod 根目录，
  改名后等 0.8 秒稳定再写）：JASM 桌面浮窗（Ctrl+Alt+J）勾选后 1–2 秒内写入
  profile，Overtone 热重载，游戏内立即生效。启动器关闭时无监视，改动在下次
  用启动器进 Overtone 时同步。
- 新增 `overtone_library` / `overtone_sync_mods` 配置项（后者同时控制启动前同步
  与运行期监视，默认开）。

## 关于 JASM 的两套“浮窗”

按 `F:\Projects\JASM` 源码确认：

- **桌面浮窗**（`OverlayWindow`，Ctrl+Alt+J）是独立的 WPF 置顶窗口；勾选走
  `CharacterModList.ToggleMod` → 文件夹加/去 `DISABLED_` 前缀，然后给前台游戏发
  F10。它不写 Overtone 的 profile，Overtone 的 F10 又只按 profile 重载，所以只靠
  JASM 勾选对 Overtone 无效。本次新增的文件夹监视补上了这一段。
- **游戏内菜单**（`JASM_Menu.ini` + `JASM_Menu/`，F7）由
  `InGameMenuGenerator` 生成，靠 3DMigoto 的 `[Key*]`、`[Present]` 和自定义 shader
  运行；Overtone 不加载 3DMigoto，所以勾选“游戏内 Mod 菜单”在 Overtone 下不会出现，
  只有 DX11/XXMI 能用。
- JASM 自带的 `Start Wuthering Waves (XXMI)` 命令启动的是 XXMI/WWMI（DX11），
  不是 Overtone；Overtone 模式要用本启动器启动。

## 命令行

```powershell
wuwa-dx12-launcher --mods                 # 列出 Mod、文件夹状态、Overtone 激活状态
wuwa-dx12-launcher --mods-sync            # 按文件夹前缀同步 profile
wuwa-dx12-launcher --mod-disable "名字"    # 加 DISABLED_ 前缀并移出 profile
wuwa-dx12-launcher --mod-enable "名字"     # 去前缀并写回 profile
wuwa-dx12-launcher --overtone-library D:\Overtone\Mods
wuwa-dx12-launcher --no-mod-sync          # 本次启动不自动同步
```

`--mod-*` 的名称支持完整相对路径、文件夹名或唯一的名称片段；不唯一时会列出候选。
GBK 控制台遇到韩文/特殊字符时自动退回 ASCII JSON，不再因编码中断。

## 注意

- Overtone 覆盖层里的临时开关不写文件夹前缀，下次通过启动器启动时会被文件夹状态
  覆盖；想长期保留请用「Mod 管理」或 JASM 改文件夹后再点同步。
- 没有 `overtone.mod.toml` 的 Mod 尚未被 Overtone 转换（常见于 RabbitFX 等前置），
  开关只对 DX11/JASM 生效，窗口里标记为“未入库”。
- `[preset.*]` 预设只做显示，不参与启用判定；同步不会修改它。

## 验证

- 全量测试 180 项通过（新增 `tests/test_overtone_mods.py` 22 项：profile 解析、
  前缀同步、CJK/引号往返、批量开关、重命名冲突、写失败回滚、库发现、文件夹监视）。
- 真机只读检查：`--mods` 正确列出 15 个 Mod，并指出 3 个“前缀与 profile 不一致”。

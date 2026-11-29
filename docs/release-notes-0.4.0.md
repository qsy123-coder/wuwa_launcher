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
- 新增 `overtone_library` / `overtone_sync_mods` 配置项。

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

- 全量测试 176 项通过（新增 `tests/test_overtone_mods.py` 18 项：profile 解析、
  前缀同步、CJK/引号往返、批量开关、重命名冲突、库发现）。
- 真机只读检查：`--mods` 正确列出 15 个 Mod，并指出 3 个“前缀与 profile 不一致”。

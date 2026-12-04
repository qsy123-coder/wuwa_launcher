# 鸣潮 DX11 / DX12 三模式启动器 v0.5.11

发布日期：2026-12-04

## Overtone 衣柜汉化（26.1130.2 zh-CN）

启动器自带的 Overtone 运行时换成 **26.1130.2 衣柜简中** 版：游戏内衣柜、设置页、
诊断页都显示中文。之前一直是 Timbre 26.1114.0 的英文构建。

### 为什么不是改 `overtone.settings.json`

实测三份汉化包对应不同构建：

| 汉化包 | 内容 | 说明 |
|---|---|---|
| `Overtone 衣柜简体中文 26.1123.0.zip` | 只有 `dxgi.dll` | 文案编译在宿主里 |
| `Overtone 衣柜简中 26.1130.0.zip` | `dxgi.dll` + `settings.json` | 同上，另带翻译表 |
| `Overtone 衣柜简中 26.1130.2.zip` | `dxgi.dll` + `settings.json` | 本项目采用 |

对 26.1130.2 的 `dxgi.dll` 做过字符串核对：`启用手柄`、`二分排查`、`隐藏 UID`
等 108 条 zh-CN 文案以 UTF-8 常量形式编进宿主，`overtone.settings.json` 里的
`translations.zh-CN` 是同一份内容。反过来，26.1114.0 的宿主既没有
`translations` 查表、也没有任何中文文案，只改 JSON 只会显示英文——所以汉化必须
换宿主。`overtone-d3d12.dll` 与 `dxcompiler.dll` 两个版本一致，不需要动。

### 汉化的真正开关：`[Overtone] Language=`

换完宿主后实测界面仍是英文（右侧 WARDROBE / LOADOUTS / SETTINGS / TOOLS），
`overtone.log` 里 `settings: ...; names in English`。反汇编 26.1130.2 的
`dxgi.dll` 找到运行时用 `Overtone` + `Language` / `Names` 两个键查自己的配置表，
键就写在 `%APPDATA%\Overtone\settings.ini` 的 `[Overtone]` 段；缺省即英文。
在 `settings.ini` 的 `[Overtone]` 下加一行：

```ini
[Overtone]
Settings=2
Defaults=2
Language=zh-CN
```

再进游戏，日志变成 `names in zh-CN`，衣柜侧栏变成 **衣柜 / 穿搭方案 / 设置 / 工具**
（截图对照：`data\overtone-zh-check\zhCN5-home.png`）。

启动器现在会自动做这件事：创建 `settings.ini` 时按 Windows 界面语言写入
`Language=`（中文系统写 `zh-CN`，日/韩/德/法/西同理，其他语言留空 = 英文）；
已有文件里没有这个键时补上，用户自己选过的值不覆盖。这样干净机器上装完
启动器直接就是中文，不需要手改 ini。

### 改了哪些东西

- `core/overtone_mode.py`：`OVERTONE_VERSION` → `26.1130.2`；`overtone-dxgi.dll`
  与 `overtone.settings.json` 的 SHA-256 pin 换成汉化版；其余两个文件 pin 不变。
- `tools/build_payload.py`：新增 `--overtone-zh <zip>`；缺省时在 `overtone_汉化\`
  里自动找与固定版本一致的 `*简中*.zip`。把包内 `dxgi.dll` 落成
  `overtone-dxgi.dll`、`settings.json` 原样落盘，然后按 pin 校验；拿不到汉化版
  或版本不一致时构建直接失败，不会打出“看着像汉化、其实是英文”的包。
- `core/overtone_mode.py`：新增 `system_overtone_language()`（按
  `GetUserDefaultUILanguage` 的主语言 ID 映射到 Overtone 的语言码），
  `ensure_overtone_library()` 创建/补全 `[Overtone] Language=`。
- `core/mode_assets.py`：修掉版本升级时的一个实际坑——`ensure_overtone()` 原来
  只要 `modes\overtone` 里四个文件名都在就直接返回，于是旧版英文宿主一直留在
  暂存目录，每次部署又被拷回 Win64。现在先比对 pin，发现暂存的是旧版就重新暂存。
  `overtone_allow_drift` 打开时保持“接受现有暂存”的旧行为。
- 新增回归测试 `OvertoneRestageTests.test_stale_staged_copy_is_replaced`。

### 怎么用

1. 用启动器切到 **DX12 Overtone**（`--switch overtone`，或 GUI 里的 Overtone）
   正常启动；启动器会自动把汉化版四个文件部署到 `Client\Binaries\Win64`。
2. 进游戏后开衣柜，界面即为中文，`overtone.log` 首行是
   `=== run started ... by overtone 26.1130.2 ... ===`。
3. 想确认部署的字节：

   ```powershell
   Get-FileHash "F:\Wuthering Waves\Wuthering Waves Game\Client\Binaries\Win64\dxgi.dll" -Algorithm SHA256
   # 应为 613acaf37b755c4c3a9b9c5de9d5b0bbe5f532ec1eba05d220800909f879c8de
   ```

### 注意

- 语言按系统 UI 语言自动选择（本机 `zh-CN`）。非中文系统的机器上仍是英文。
- **不要用 Timbre 的 Play 启动**：Timbre 会重新部署它自带的 26.1114.0 payload，
  把汉化覆盖回英文；用启动器的 Overtone 模式启动即可。
- 回滚：`data\backups\overtone-en-<时间戳>\` 里是替换前的 26.1114.0 四个文件，
  拷回 `Win64` 即恢复英文版；随后打开 `overtone_allow_drift` 或把 pin 改回旧值，
  启动器才不会再次拒绝。

### 验证

- 269 个单元测试全部通过（原 268 + 新增 1）。
- `--status`：`detected_mode=overtone`、`overtone_problems=[]`、
  `overtone_deployed=true`。
- 部署后 `Win64` 四个文件的 SHA-256 与 pin 完全一致。

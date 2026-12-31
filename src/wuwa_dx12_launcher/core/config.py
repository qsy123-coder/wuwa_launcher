from __future__ import annotations

import copy
import json
import os
import tempfile
from dataclasses import asdict, dataclass, field, fields
from datetime import datetime
from pathlib import Path
from typing import Any

from .errors import AppError, ErrorCode


def _appdata_dir() -> Path:
    appdata = os.environ.get("APPDATA")
    if appdata:
        return Path(appdata)
    return Path.home() / "AppData" / "Roaming"


@dataclass
class AppPaths:
    base: Path = field(default_factory=lambda: _appdata_dir() / "WuWaDX12Launcher")

    @property
    def config(self) -> Path:
        return self.base / "config.json"

    @property
    def backups(self) -> Path:
        return self.base / "backups"

    @property
    def cache(self) -> Path:
        return self.base / "cache"

    @property
    def logs(self) -> Path:
        return self.base / "logs"

    @property
    def modes(self) -> Path:
        return self.base / "modes"

    @property
    def presets(self) -> Path:
        return self.base / "presets"

    @property
    def switch_journal(self) -> Path:
        return self.base / "switch-journal.json"

    def ensure(self) -> None:
        for directory in (self.base, self.backups, self.cache, self.logs, self.modes):
            directory.mkdir(parents=True, exist_ok=True)


@dataclass
class ProxyConfig:
    mode: str = "auto"  # auto | manual | direct
    url: str = ""

    def normalized_mode(self) -> str:
        return self.mode if self.mode in {"auto", "manual", "direct"} else "auto"


@dataclass
class AppConfig:
    schema_version: int = 1
    game_root: str = ""
    wwmi_dir: str = ""
    xxmi_exe: str = ""
    mode: str = "dx12"  # dx12 | dx11 | overtone
    resource_tier: str = "hd"  # uhd | hd | sd
    # 用户在界面上手动选过档位后置 True：自动检测不再覆盖他的选择
    # （3.8.x 的目录探测会把没装全的档位也算成已安装）。
    resource_tier_user_set: bool = False
    proxy: ProxyConfig = field(default_factory=ProxyConfig)
    debug_log: bool = False
    backup_keep: int = 10
    extra_args: str = ""
    last_addon_version: str = ""
    last_game_launch: str = ""
    portable: bool = False
    bootstrapped: bool = False
    payload_version: str = ""
    # E039 的逃生口：用户确认便携包文件完好（OneDrive 未同步完、杀软占用
    # 等情况会让哈希/读取失败）时，界面提供「跳过校验并继续」。只对这一个
    # payload 版本生效：校验通过或换包后自动清空。
    skip_payload_verify_for: str = ""
    update_base_url: str = "https://CDN_BASE_URL/wuwa/"
    auto_check_update: bool = True
    # Isolated WuWa network service (Tencent host, nginx prefix /wuwa/):
    # failure log uploads for the second launch mode and launcher patch updates.
    remote_base_url: str = "https://43-135-10-175.sslip.io/wuwa/"
    failure_report_enabled: bool = True
    launcher_update_enabled: bool = True
    advanced_ui: bool = False
    use_bundled_xxmi: bool = False
    # On by default since 0.2.31: the swap-chain proxy fixed the Smooth Motion
    # / IDXGISwapChain3 conflict and was verified on PC114 (patched=1,
    # Present -> HackerSwapChain, include_recursive=Mods).  Uncheck it to get
    # the plain XXMI chain (no 150 ms delay, no proxy DLL).
    coexist: bool = True
    # Init delay enforced while coexisting.  150 ms is the value the bundled
    # d3dx.ini documents as required for co-injecting ReShade; raise it if the
    # game hangs during startup.
    coexist_delay_ms: int = 150
    # Optional explicit path to WuWaSwapchainProxy.dll; the launcher also
    # looks next to itself and in payload\XXMI\WWMI.
    swapchain_proxy: str = ""
    # Overtone DX12 mode (replicated from Timbre).  Payload defaults to
    # %APPDATA%\Overtone\payload; pin_drift allows a payload newer than the
    # pinned Overtone build hashes (26.1224.0, zh-CN via Language=); direct starts
    # Client-Win64-Shipping.exe instead of Kuro's wrapper (Timbre's
    # start_client_directly option).
    overtone_payload: str = ""
    overtone_allow_drift: bool = False
    # 跟随官方 Overtone/Timbre：payload 取自 Timbre 自己维护的
    # %APPDATA%\Overtone\payload，不校验固定哈希、不改写描述格式/库标记，
    # 启动器不再自动导入（官方 Timbre 负责描述）；timbre_exe 应指向官方
    # Timbre。默认关闭，使用钉死的内置 26.1224.0 版（自带 zh-CN 翻译表）。
    overtone_official: bool = False
    # 原生 Timbre 壳子：Overtone 的部署/启动/档位/Mod 管理/更新全部调用隐藏的
    # 内置 Timbre 原生 IPC，不再用 Python 复刻。设为 False 可回退旧实现。
    overtone_native_backend: bool = True
    # 启动器启动后自动检查上游 Timbre 更新（只检查显示更新按钮，不自动安装）。
    overtone_update_check: bool = True
    overtone_start_client_directly: bool = False
    # 提权直启：本机实测 Timbre 中权限 play_game（无论 wrapper 还是直启
    # Client-Win64-Shipping.exe）都会触发 Client 自启循环，只有由已提权的
    # 启动器用 ShellExecuteW(runas) 直接启动 Client 才能进入游戏。成功一次后
    # 自动置 True，下次跳过 Timbre play_game 直接提权启动。
    overtone_elevated_direct: bool = False
    # 实验开关：不传 -krqlv，让游戏沿用自己保存的画质档位。实测 3.8.x 的
    # Kuro 封装在缺少 -krqlv 时会卡在引擎初始化前（Client.log 0 字节、
    # 0 DXGI factories、60 秒后进程被关），所以默认关闭，只在排查时打开。
    overtone_follow_game_tier: bool = False
    # 启动后 2 分钟内若检测到「图集缺失 + EXCEPTION_ACCESS_VIOLATION」，
    # 自动换到 SD（没有 HD 覆盖包）重试一次，并把结论写日志。
    overtone_tier_fallback: bool = True
    # Overtone 的 Mod 库（含 overtone.profile.toml 的目录）。留空时按
    # %APPDATA%\Overtone\settings.ini 的 [Game.wuwa] Library= 自动发现。
    # Overtone 不读 3DMigoto 的 DISABLED_ 前缀，只认 profile 的 [drawn]
    # selected；启动前按文件夹前缀同步 profile，JASM/XXMI 的开关才生效。
    overtone_library: str = ""
    overtone_sync_mods: bool = True
    # 一键配置：Overtone 启动前若发现 JASM/XXMI 新装的 Mod 还没有
    # overtone.mod.toml，就用便携包自带的 Timbre 自动 intake，再启动游戏。
    overtone_auto_intake: bool = True
    # 游戏运行中新装的 Mod：在一个隔离的 APPDATA 下用“影子库”（只含新
    # Mod 的硬链接副本）跑 Timbre，再把生成的 overtone.mod.toml/.overtone
    # 拷回，无需重启游戏；失败时退回“重启后导入”的提示。
    overtone_shadow_intake: bool = True
    # 严格热更新：Overtone 启动后拉起一个独立的隐藏后台进程，持续把
    # JASM 浮窗对 Mod 文件夹做的增/删/改名同步进 overtone.profile.toml，
    # 并在游戏运行中给新 Mod 跑影子导入。关闭启动器窗口不影响它。
    overtone_bridge: bool = True
    # 后台监视的轮询间隔（毫秒）：越小越即时，目录很多时可调大。
    overtone_bridge_interval_ms: int = 400
    # 单次 Timbre 影子导入的超时（秒）。
    overtone_intake_timeout_s: int = 180
    # 没有游戏、也没有变更时，后台进程最多保留多少小时。
    overtone_bridge_idle_hours: float = 12.0
    # 外部 F7 按键菜单默认关闭：Overtone 的 Home 覆盖层自带 switch/slider/look
    # 控件面板，F7 留给 Overtone 的 Close-up fade。需要旧的外部菜单时再打开。
    overtone_key_menu: bool = False
    # Timbre 可执行文件；Overtone 的库描述（overtone.mod.toml）由 Timbre 的
    # intake 生成，JASM/XXMI 只复制文件。留空时自动查找常见安装位置。
    timbre_exe: str = ""
    # ReShade 滤镜：启动前把 shader/texture 搜索路径与预设写进对应模式的
    # ReShade.ini。Overtone 模式按 <base>.reshade.dll 约定把 ReShade 链在
    # 宿主后面（实验特性，默认开，关掉则 Overtone 不带滤镜）。
    reshade_enabled: bool = True
    reshade_preset: str = ""
    reshade_shader_dirs: str = ""
    reshade_preset_dirs: str = ""
    # Overtone 模式不加载 ReShade：不部署 dxgi.reshade.dll，也不应用滤镜。
    # DX11 / DX12 不受影响，仍使用 payload 里的 ReShade。
    reshade_overtone_chain: bool = False
    # Overtone DX12 DLSS5 NR（Lecram v15.6.67）：通过 dxgi.reshade.dll 链入
    # ReShade，只加载 dlss5-nr.addon64 与对应显卡代际的 nvngx_dlssnr.dll，
    # 不应用滤镜预设。20/30/40 系可选带 renodx-mfgunlock.addon64（6 倍帧生成）。
    overtone_dlss5_enabled: bool = True
    overtone_dlss5_generation: str = "auto"  # auto | 20-30-40 | 50 | off
    overtone_mfg_unlock: bool = True
    # DX12 Overtone DLSS 5 NR 面板快捷键（ReShade [INPUT] KeyOverlay）：
    # VK,ctrl,shift,alt；默认 Home(36,0,0,0)，可在设置 → 滤镜里选择。
    overtone_dlss_hotkey: str = "36,0,0,0"
    # Chained ReShade sees Overtone's mod draws but the game's depth buffer,
    # so depth-based effects (MXAO, SuperDepth3D, DOF) smear a ghost layer
    # behind characters.  The light preset keeps colour/sharpen only.
    reshade_light_for_overtone: bool = True

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["proxy"] = asdict(self.proxy)
        return data

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "AppConfig":
        config = cls()
        if not isinstance(data, dict):
            return config
        for item in fields(cls):
            if item.name == "proxy" or item.name not in data:
                continue
            value = data[item.name]
            if item.name == "backup_keep":
                try:
                    value = max(1, min(100, int(value)))
                except (TypeError, ValueError):
                    value = 10
            if item.name == "resource_tier":
                value = value if value in {"uhd", "hd", "sd"} else "hd"
            if item.name == "mode":
                value = value if value in {"dx12", "dx11", "overtone"} else "dx12"
            if item.name == "overtone_dlss5_generation":
                value = value if value in {"auto", "20-30-40", "50", "off"} else "auto"
            if item.name == "overtone_dlss_hotkey":
                from .dlss_hotkey import normalize_hotkey

                value = normalize_hotkey(value)
            if item.name == "overtone_bridge_interval_ms":
                try:
                    value = max(200, min(2000, int(value)))
                except (TypeError, ValueError):
                    value = 400
            if item.name == "overtone_intake_timeout_s":
                try:
                    value = max(30, min(600, int(value)))
                except (TypeError, ValueError):
                    value = 180
            if item.name == "overtone_bridge_idle_hours":
                try:
                    value = max(0.25, min(72.0, float(value)))
                except (TypeError, ValueError):
                    value = 12.0
            if item.name in {
                "debug_log",
                "portable",
                "bootstrapped",
                "auto_check_update",
                "failure_report_enabled",
                "launcher_update_enabled",
                "advanced_ui",
                "use_bundled_xxmi",
                "overtone_allow_drift",
                "overtone_official",
                "overtone_native_backend",
                "overtone_update_check",
                "overtone_start_client_directly",
                "overtone_elevated_direct",
                "resource_tier_user_set",
                "overtone_follow_game_tier",
                "overtone_tier_fallback",
                "overtone_sync_mods",
                "overtone_auto_intake",
                "overtone_shadow_intake",
                "overtone_bridge",
                "overtone_key_menu",
                "reshade_enabled",
                "reshade_overtone_chain",
                "reshade_light_for_overtone",
                "overtone_dlss5_enabled",
                "overtone_mfg_unlock",
            }:
                value = bool(value)
            setattr(config, item.name, value)
        proxy_data = data.get("proxy")
        if isinstance(proxy_data, dict):
            config.proxy = ProxyConfig(
                mode=proxy_data.get("mode", "auto"),
                url=str(proxy_data.get("url", "") or ""),
            )
        return config

    def clone(self) -> "AppConfig":
        return copy.deepcopy(self)

    def save(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        payload = json.dumps(self.to_dict(), ensure_ascii=False, indent=2)
        handle = tempfile.NamedTemporaryFile(
            "w",
            encoding="utf-8",
            dir=str(path.parent),
            prefix=".config-",
            suffix=".tmp",
            delete=False,
        )
        temp_path = Path(handle.name)
        try:
            with handle:
                handle.write(payload)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temp_path, path)
        finally:
            if temp_path.exists():
                try:
                    temp_path.unlink()
                except OSError:
                    pass

    @classmethod
    def load(cls, path: Path) -> "AppConfig":
        if not path.is_file():
            return cls()
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
            backup = path.with_name(
                f"{path.name}.bad-{datetime.now().strftime('%Y%m%d-%H%M%S')}"
            )
            try:
                path.replace(backup)
            except OSError:
                pass
            raise AppError(
                ErrorCode.CONFIG_ERROR,
                "启动器配置读取失败，已重置为默认配置",
                hint="检查 config.json 是否被手工改坏",
                detail=str(exc),
            )
        return cls.from_dict(data)

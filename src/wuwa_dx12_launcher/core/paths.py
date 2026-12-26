from __future__ import annotations

import json
import os
import re
import winreg
from pathlib import Path
from typing import TYPE_CHECKING, Any, Iterable, Iterator

from .errors import AppError, ErrorCode
from .ini_manager import IniDocument
from .models import (
    AddonInfo,
    EnvironmentReport,
    GamePaths,
    ReshadeInfo,
    TierInfo,
    WwmiInfo,
)
from .win32 import get_file_version_info, parse_version

if TYPE_CHECKING:
    from .config import AppConfig

GAME_EXE = "Wuthering Waves.exe"
GAME_FOLDER = "Wuthering Waves Game"
MIN_RESHADE = (6, 8, 0, 0)
MAX_WWMI_PATH = 247


def _appdata() -> Path:
    return Path(os.environ.get("APPDATA") or (Path.home() / "AppData" / "Roaming"))


def is_game_root(path: Path | str) -> bool:
    root = Path(path)
    try:
        return (
            root.is_dir()
            and (root / GAME_EXE).is_file()
            and (root / "Client").is_dir()
            and (root / "Engine").is_dir()
        )
    except OSError:
        return False


def build_game_paths(root: Path | str) -> GamePaths:
    base = Path(root)
    return GamePaths(
        root=base,
        exe=base / GAME_EXE,
        win64=base / "Client" / "Binaries" / "Win64",
        engine_ini=base / "Client" / "Saved" / "Config" / "WindowsNoEditor" / "Engine.ini",
        user_engine_ini=base / "Client" / "Config" / "UserEngine.ini",
        content_dir=base / "Client" / "Content",
    )


def _strip_path_value(value: str) -> str:
    text = str(value).strip()
    if not text:
        return ""
    match = re.match(r'^"([^"]+)"', text)
    if match:
        text = match.group(1)
    else:
        text = text.strip('"').strip("'")
        if "," in text and re.search(r",\s*\d+\s*$", text):
            text = text.rsplit(",", 1)[0].strip()
    return os.path.expandvars(text)


def normalize_game_path(value: Path | str) -> Path | None:
    text = str(value).strip()
    if not text:
        return None
    try:
        path = Path(text).expanduser()
    except (OSError, ValueError):
        return None
    if not path.is_absolute():
        path = Path.cwd() / path
    try:
        if path.is_file():
            path = path.parent
    except OSError:
        return None

    candidates: list[Path] = []
    current = path
    for _ in range(5):
        candidates.append(current)
        if current.parent == current:
            break
        current = current.parent

    parts = list(path.parts)
    for index, part in enumerate(parts):
        if part.lower() == GAME_FOLDER.lower():
            candidates.insert(0, Path(*parts[: index + 1]))
            break

    for candidate in candidates:
        try:
            if is_game_root(candidate):
                return candidate.resolve()
            child = candidate / GAME_FOLDER
            if is_game_root(child):
                return child.resolve()
            if candidate.is_dir():
                for entry in candidate.iterdir():
                    if entry.is_dir() and is_game_root(entry):
                        return entry.resolve()
        except OSError:
            continue
    return None


def _iter_strings(value: Any, depth: int = 0, budget: list[int] | None = None) -> Iterator[str]:
    if budget is None:
        budget = [0]
    if depth > 8 or budget[0] > 20000:
        return
    if isinstance(value, str):
        budget[0] += 1
        yield value
    elif isinstance(value, dict):
        for item in value.values():
            yield from _iter_strings(item, depth + 1, budget)
    elif isinstance(value, (list, tuple)):
        for item in value:
            yield from _iter_strings(item, depth + 1, budget)


def _walk_registry(root: int, subkey: str, depth: int = 2) -> Iterator[tuple[str, Any]]:
    try:
        key = winreg.OpenKey(root, subkey)
    except OSError:
        return
    stack: list[tuple[str, Any, int]] = [(subkey, key, depth)]
    seen = 0
    while stack:
        name, handle, remaining = stack.pop()
        try:
            value_count = winreg.QueryInfoKey(handle)[1]
            for index in range(min(value_count, 200)):
                try:
                    value_name, value, _ = winreg.EnumValue(handle, index)
                    seen += 1
                    if seen > 2000:
                        return
                    yield value_name, value
                except OSError:
                    continue
            if remaining > 0:
                key_count = winreg.QueryInfoKey(handle)[0]
                for index in range(min(key_count, 60)):
                    try:
                        child_name = winreg.EnumKey(handle, index)
                        child_path = f"{name}\\{child_name}"
                        child_handle = winreg.OpenKey(root, child_path)
                        stack.append((child_path, child_handle, remaining - 1))
                    except OSError:
                        continue
        finally:
            handle.Close()


def _registry_candidates() -> Iterator[str]:
    direct_keys = [
        (winreg.HKEY_CURRENT_USER, r"Software\KuroGame"),
        (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\KuroGame"),
        (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\WOW6432Node\KuroGame"),
    ]
    for root, subkey in direct_keys:
        for _name, value in _walk_registry(root, subkey, depth=2):
            if isinstance(value, str) and value.strip():
                yield value

    uninstall_keys = [
        (winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\Uninstall"),
        (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall"),
        (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall"),
    ]
    for root, subkey in uninstall_keys:
        try:
            parent = winreg.OpenKey(root, subkey)
        except OSError:
            continue
        try:
            count = winreg.QueryInfoKey(parent)[0]
            for index in range(min(count, 400)):
                try:
                    child_name = winreg.EnumKey(parent, index)
                    with winreg.OpenKey(parent, child_name) as child:
                        try:
                            display = str(winreg.QueryValueEx(child, "DisplayName")[0])
                        except OSError:
                            continue
                        lowered = display.lower()
                        if "wuthering" not in lowered and "鸣潮" not in display:
                            continue
                        for value_name in ("InstallLocation", "DisplayIcon", "InstallPath"):
                            try:
                                value = str(winreg.QueryValueEx(child, value_name)[0])
                            except OSError:
                                continue
                            if value.strip():
                                yield value
                except OSError:
                    continue
        finally:
            parent.Close()


def _krlauncher_candidates() -> Iterator[str]:
    base = _appdata() / "KRLauncher"
    if not base.is_dir():
        return
    count = 0
    for file in base.rglob("kr_starter_game.json"):
        count += 1
        if count > 20:
            break
        try:
            data = json.loads(file.read_text(encoding="utf-8", errors="ignore"))
        except (OSError, json.JSONDecodeError):
            continue
        for value in _iter_strings(data):
            if value.strip():
                yield value


def _xxmi_config_candidates() -> Iterator[str]:
    base = _appdata() / "XXMI Launcher"
    if not base.is_dir():
        return
    for file in (base / "XXMI Launcher Config.json",):
        if not file.is_file():
            continue
        try:
            data = json.loads(file.read_text(encoding="utf-8", errors="ignore"))
        except (OSError, json.JSONDecodeError):
            continue
        for value in _iter_strings(data):
            if value.strip():
                yield value


def _steam_roots() -> Iterator[Path]:
    seen: set[str] = set()
    candidates: list[str] = []
    if os.environ.get("STEAM_PATH"):
        candidates.append(os.environ["STEAM_PATH"])
    for root, subkey, value_name in [
        (winreg.HKEY_CURRENT_USER, r"Software\Valve\Steam", "SteamPath"),
        (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\WOW6432Node\Valve\Steam", "InstallPath"),
        (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Valve\Steam", "InstallPath"),
    ]:
        try:
            with winreg.OpenKey(root, subkey) as key:
                candidates.append(str(winreg.QueryValueEx(key, value_name)[0]))
        except OSError:
            continue
    for candidate in candidates:
        try:
            path = Path(candidate).resolve()
        except OSError:
            continue
        key = str(path).lower()
        if key in seen or not path.is_dir():
            continue
        seen.add(key)
        yield path


def _steam_libraries() -> Iterator[Path]:
    for steam_root in _steam_roots():
        yield steam_root
        vdf = steam_root / "steamapps" / "libraryfolders.vdf"
        if not vdf.is_file():
            continue
        try:
            text = vdf.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue
        for match in re.finditer(r'"path"\s+"([^"]+)"', text):
            raw = match.group(1).replace("\\\\", "\\")
            try:
                path = Path(raw)
            except OSError:
                continue
            if path.is_dir():
                yield path


def _steam_candidates() -> Iterator[str]:
    for library in _steam_libraries():
        common = library / "steamapps" / "common"
        if not common.is_dir():
            continue
        try:
            entries = list(common.iterdir())[:600]
        except OSError:
            continue
        for entry in entries:
            if not entry.is_dir():
                continue
            yield str(entry)
            yield str(entry / GAME_FOLDER)


def _epic_candidates() -> Iterator[str]:
    program_data = Path(os.environ.get("ProgramData", r"C:\ProgramData"))
    manifest_dir = program_data / "Epic" / "EpicGamesLauncher" / "Data" / "Manifests"
    if manifest_dir.is_dir():
        for file in list(manifest_dir.glob("*.item"))[:300]:
            try:
                data = json.loads(file.read_text(encoding="utf-8", errors="ignore"))
            except (OSError, json.JSONDecodeError):
                continue
            location = data.get("InstallLocation")
            if isinstance(location, str) and location.strip():
                yield location
    installed = program_data / "Epic" / "UnrealEngineLauncher" / "LauncherInstalled.dat"
    if installed.is_file():
        try:
            data = json.loads(installed.read_text(encoding="utf-8", errors="ignore"))
        except (OSError, json.JSONDecodeError):
            data = {}
        for item in data.get("InstallationList", []):
            if isinstance(item, dict):
                location = item.get("InstallLocation")
                if isinstance(location, str) and location.strip():
                    yield location


def _common_candidates() -> Iterator[str]:
    for letter in logical_drives():
        root = Path(f"{letter}:\\")
        try:
            if not root.is_dir():
                continue
        except OSError:
            continue
        for relative in (
            "Wuthering Waves Game",
            "Wuthering Waves/Wuthering Waves Game",
            "Games/Wuthering Waves Game",
            "SteamLibrary/steamapps/common/Wuthering Waves/Wuthering Waves Game",
        ):
            candidate = root / relative
            if candidate.is_dir():
                yield str(candidate)
        try:
            for child in list(root.iterdir())[:200]:
                if child.is_dir() and (child / GAME_EXE).is_file():
                    yield str(child)
        except OSError:
            continue


def detect_game_roots() -> list[GamePaths]:
    found: dict[str, GamePaths] = {}
    sources: list[Iterable[str]] = [
        _registry_candidates(),
        _krlauncher_candidates(),
        _xxmi_config_candidates(),
        _steam_candidates(),
        _epic_candidates(),
        _common_candidates(),
    ]
    for source in sources:
        try:
            for value in source:
                path = normalize_game_path(_strip_path_value(str(value)))
                if path is None:
                    continue
                key = str(path).lower()
                found.setdefault(key, build_game_paths(path))
        except OSError:
            continue
    return sorted(found.values(), key=lambda item: str(item.root).lower())


def wwmi_version(path: Path) -> str:
    file = Path(path) / "Core" / "WWMI" / "WuWa-Model-Importer.ini"
    if not file.is_file():
        return ""
    try:
        text = file.read_text(encoding="utf-8", errors="ignore")
    except OSError:
        return ""
    match = re.search(
        r"(?m)^[ \t]*global[ \t]+(?:persist[ \t]+)?\$wwmi_version[ \t]*=[ \t]*([0-9.]+)",
        text,
    )
    return match.group(1) if match else ""


def _display_version(text: str) -> str:
    text = str(text or "").strip()
    match = re.search(r"(\d+(?:\.\d+)+)", text)
    if not match:
        return ""
    parts = match.group(1).split(".")
    while len(parts) > 3 and parts[-1] == "0":
        parts.pop()
    return ".".join(parts)


def xxmi_version(path: Path | str) -> str:
    """File version of the XXMI Launcher next to a WWMI directory."""
    try:
        exe = expected_xxmi_exe(Path(path))
        info = get_file_version_info(exe)
        raw = info.get("FileVersion") or info.get("ProductVersion") or ""
        return _display_version(raw)
    except Exception:
        return ""


def clean_path_input(value: str | Path) -> str:
    """Normalize a path typed or pasted into a settings entry.

    Explorer's "Copy as path" adds double quotes; users also paste
    ``%USERPROFILE%``-style paths or surrounding whitespace.  None of those
    should make a valid WWMI/XXMI folder look invalid.  The path itself is
    left untouched otherwise (Chinese characters included).
    """
    text = str(value).strip()
    if len(text) >= 2 and text[0] == text[-1] and text[0] in {"'", '"'}:
        text = text[1:-1].strip()
    return os.path.expandvars(os.path.expanduser(text))


def validate_wwmi_dir(path: Path | str) -> bool:
    target = Path(path)
    try:
        return (target / "d3dx.ini").is_file() and (target / "Core" / "WWMI").is_dir()
    except OSError:
        return False


XXMI_REQUIRED_PARTS: tuple[tuple[tuple[str, ...], str], ...] = (
    (("WWMI", "d3dx.ini"), "d3dx.ini"),
    (("WWMI", "d3d11.dll"), "d3d11.dll"),
    # 3DMigoto compiles WWMI's custom shaders through its own copy; a tree
    # without it still passes the old d3dx.ini/Core check and then dies at
    # the first Present instead of on the launch screen.
    (("WWMI", "d3dcompiler_47.dll"), "d3dcompiler_47.dll"),
    (("WWMI", "reshade", "d3d12.dll"), "reshade\\d3d12.dll"),
    (("Resources", "Bin", "XXMI Launcher.exe"), "XXMI Launcher.exe"),
)


def missing_xxmi_parts(path: Path | str) -> list[str]:
    """Labels of the files ``is_xxmi_ready`` requires but *path* lacks."""
    root = Path(path)
    missing: list[str] = []
    for parts, label in XXMI_REQUIRED_PARTS:
        try:
            if not root.joinpath(*parts).is_file():
                missing.append(label)
        except OSError:
            missing.append(label)
    return missing


def is_xxmi_ready(path: Path | str) -> bool:
    """True only when the XXMI tree can actually drive the DX11 launch.

    The old check accepted ``d3dx.ini`` + ``XXMI Launcher.exe`` and then the
    launch failed with E030 because ``WWMI\\reshade\\d3d12.dll`` was missing.
    """
    return not missing_xxmi_parts(path)


def xxmi_root_from_wwmi(wwmi_dir: Path | str) -> Path:
    target = Path(wwmi_dir)
    return target.parent if target.name.lower() == "wwmi" else target


def expected_xxmi_exe(wwmi_dir: Path | str) -> Path:
    return xxmi_root_from_wwmi(wwmi_dir) / "Resources" / "Bin" / "XXMI Launcher.exe"


def normalize_wwmi_selection(value: Path | str) -> Path | None:
    """Accept either ``...\\XXMI`` or ``...\\XXMI\\WWMI``."""
    target = Path(value)
    try:
        if validate_wwmi_dir(target):
            return target.resolve()
        nested = target / "WWMI"
        if nested.is_dir() and validate_wwmi_dir(nested):
            return nested.resolve()
    except OSError:
        return None
    return None


def find_wwmi_near(value: Path | str, max_children: int = 400) -> Path | None:
    """Find a usable WWMI folder around a wrongly picked directory.

    Users routinely pick ``...\\XXMI\\WWMI\\Mods``, ``...\\XXMI\\WWMI\\Core``,
    ``...\\XXMI`` or the launcher root instead of the WWMI folder.  Look at the
    selected folder, its parents and one level of children through the layouts
    XXMI uses, then stop: no recursive crawl over the game or payload tree.
    """
    target = Path(value)
    seen: set[str] = set()

    def check(candidate: Path) -> Path | None:
        try:
            key = str(candidate).lower()
        except OSError:
            return None
        if key in seen:
            return None
        seen.add(key)
        try:
            if validate_wwmi_dir(candidate):
                return candidate.resolve()
        except OSError:
            pass
        return None

    ancestors: list[Path] = []
    current = target
    for _ in range(3):
        ancestors.append(current)
        parent = current.parent
        if parent == current:
            break
        current = parent

    for base in ancestors:
        for candidate in (
            base,
            base / "WWMI",
            base / "XXMI" / "WWMI",
            base / "data" / "XXMI" / "WWMI",
        ):
            found = check(candidate)
            if found is not None:
                return found

    try:
        children: list[Path] = []
        with os.scandir(target) as entries:
            for entry in entries:
                if len(children) >= max_children:
                    break
                try:
                    if entry.is_dir(follow_symlinks=False):
                        children.append(Path(entry.path))
                except OSError:
                    continue
    except OSError:
        children = []
    for child in children:
        for candidate in (child / "WWMI", child / "XXMI" / "WWMI"):
            found = check(candidate)
            if found is not None:
                return found
    return None


def logical_drives() -> list[str]:
    """Existing drive letters (includes mapped network drives such as Z:)."""
    if os.name != "nt":
        return []
    try:
        import ctypes

        mask = int(ctypes.windll.kernel32.GetLogicalDrives())
        letters = [chr(ord("A") + index) for index in range(26) if mask & (1 << index)]
        return letters or list("CDEFGH")
    except Exception:
        return list("CDEFGH")


def detect_wwmi_dirs(game_root: Path | None = None) -> list[WwmiInfo]:
    candidates: list[tuple[Path, str]] = []
    xxmi_base = _appdata() / "XXMI Launcher"
    candidates.append((xxmi_base / "WWMI", "XXMI 默认"))
    if xxmi_base.is_dir():
        try:
            for entry in xxmi_base.rglob("WWMI"):
                if len(entry.relative_to(xxmi_base).parts) <= 4:
                    candidates.append((entry, "XXMI 扫描"))
        except OSError:
            pass
    if game_root is not None:
        candidates.extend(
            [
                (game_root / "WWMI", "游戏目录"),
                (game_root.parent / "WWMI", "游戏上级"),
                (game_root.parent / "XXMI Launcher" / "WWMI", "游戏附近 XXMI"),
                (game_root.parent.parent / "WWMI", "游戏上级 2"),
            ]
        )
    candidates.append((Path.home() / "XXMI Launcher" / "WWMI", "用户目录"))
    for value in _xxmi_config_candidates():
        if "wwmi" in value.lower():
            candidates.append((Path(value), "XXMI 配置"))

    result: dict[str, WwmiInfo] = {}
    for path, source in candidates:
        try:
            resolved = path.resolve()
        except OSError:
            continue
        key = str(resolved).lower()
        if key in result or not validate_wwmi_dir(resolved):
            continue
        result[key] = WwmiInfo(
            path=resolved,
            version=wwmi_version(resolved),
            ok=True,
            source=source,
        )
    return sorted(result.values(), key=lambda item: str(item.path).lower())


def detect_xxmi_exe() -> Path | None:
    base = _appdata() / "XXMI Launcher"
    direct = [
        base / "Resources" / "Bin" / "XXMI Launcher.exe",
        base / "XXMI Launcher.exe",
        Path("F:/XXMI/Resources/Bin/XXMI Launcher.exe"),
        Path("C:/XXMI/Resources/Bin/XXMI Launcher.exe"),
    ]
    for candidate in direct:
        if candidate.is_file():
            return candidate.resolve()
    if base.is_dir():
        try:
            for candidate in base.rglob("XXMI Launcher.exe"):
                if len(candidate.relative_to(base).parts) <= 5:
                    return candidate.resolve()
        except OSError:
            pass
    return None


def parse_reshade_addon_path(win64: Path) -> tuple[Path, Path | None]:
    ini_path = Path(win64) / "ReShade.ini"
    if not ini_path.is_file():
        return Path(win64), None
    document = IniDocument.load(ini_path)
    value = document.get("ADDON", "AddonPath", "").strip()
    if not value:
        return Path(win64), ini_path
    path = Path(os.path.expandvars(value))
    if not path.is_absolute():
        path = Path(win64) / path
    try:
        return path.resolve(), ini_path
    except OSError:
        return Path(win64), ini_path


def detect_reshade(win64: Path) -> ReshadeInfo:
    dll = Path(win64) / "dxgi.dll"
    addon_dir, ini_path = parse_reshade_addon_path(win64)
    if not dll.is_file():
        return ReshadeInfo(
            dll=dll,
            addon_dir=addon_dir,
            ini_path=ini_path,
            ok=False,
            issue=AppError(
                ErrorCode.RESHADE_NOT_FOUND,
                "未检测到 ReShade（dxgi.dll）",
                hint="安装 ReShade 6.8.0+ Full Add-on Support 到 Win64 目录",
                context={"win64": str(win64)},
            ),
        )

    info = get_file_version_info(dll)
    product = info.get("ProductName") or info.get("FileDescription") or ""
    version_text = info.get("FileVersion") or info.get("ProductVersion") or ""
    version = parse_version(version_text)

    if "reshade" not in product.lower():
        return ReshadeInfo(
            dll=dll,
            product_name=product,
            version_text=version_text,
            version=version,
            addon_dir=addon_dir,
            ini_path=ini_path,
            ok=False,
            issue=AppError(
                ErrorCode.RESHADE_CONFLICT,
                "dxgi.dll 不是 ReShade",
                hint="该文件被其他组件占用；先处理冲突，再安装 ReShade",
                context={"dll": str(dll), "product": product},
            ),
        )

    if version < MIN_RESHADE:
        return ReshadeInfo(
            dll=dll,
            product_name=product,
            version_text=version_text,
            version=version,
            addon_dir=addon_dir,
            ini_path=ini_path,
            ok=False,
            issue=AppError(
                ErrorCode.RESHADE_TOO_OLD,
                f"ReShade 版本过低：{version_text or '未知'}",
                hint="升级到 ReShade 6.8.0 或更高版本（Full Add-on Support）",
                context={"dll": str(dll)},
            ),
        )

    return ReshadeInfo(
        dll=dll,
        product_name=product,
        version_text=version_text,
        version=version,
        addon_dir=addon_dir,
        ini_path=ini_path,
        ok=True,
    )


def inspect_reshade_log(win64: Path) -> tuple[str, str]:
    """Return (status, detail) for the latest ReShade run's WWMI-DX12 add-on."""
    log = Path(win64) / "ReShade.log"
    if not log.is_file():
        return "unknown", "ReShade.log 不存在（游戏还没用当前 ReShade 启动过）"
    dll = Path(win64) / "dxgi.dll"
    try:
        if dll.is_file() and dll.stat().st_mtime > log.stat().st_mtime + 1:
            return "unknown", "ReShade.log 早于当前 dxgi.dll，启动一次游戏后才有新日志"
    except OSError:
        pass
    try:
        text = log.read_text(encoding="utf-8", errors="ignore")
    except OSError:
        return "unknown", "ReShade.log 读取失败"
    marker = "Initializing crosire's ReShade version"
    index = text.rfind(marker)
    segment = text[index:] if index >= 0 else text
    if "wwmi_dx12.addon64" in segment:
        if "limited add-on functionality" in segment:
            return "limited", "当前 ReShade 构建只提供有限 add-on 功能，wwmi_dx12.addon64 被跳过"
        if "Skipped loading add-on" in segment and "wwmi_dx12.addon64" in segment:
            return "skipped", "ReShade 跳过了 wwmi_dx12.addon64"
        if "Loading add-on from" in segment and "wwmi_dx12.addon64" in segment:
            return "loaded", "wwmi_dx12.addon64 已被 ReShade 加载"
    return "unknown", "当前 ReShade 日志里没有 wwmi_dx12.addon64 的加载记录"


def detect_addon(win64: Path, addon_dir: Path | None) -> AddonInfo:
    runtime_dir = Path(win64) / "wwmi_dx12"
    candidates: list[Path] = [Path(win64) / "wwmi_dx12.addon64"]
    if addon_dir is not None:
        candidates.insert(0, Path(addon_dir) / "wwmi_dx12.addon64")
    existing = [path for path in candidates if path.is_file()]
    log_status, log_detail = inspect_reshade_log(win64)
    if not existing:
        return AddonInfo(
            runtime_dir=runtime_dir,
            ok=False,
            runtime_ok=(runtime_dir / "IbVbHash.cso").is_file(),
            build_supported=False if log_status == "limited" else None,
            log_status=log_status,
            log_detail=log_detail,
            issue=AppError(
                ErrorCode.ADDON_NOT_INSTALLED,
                "未检测到 WWMI-DX12 add-on",
                hint="点击“部署 / 修复”下载并放置 wwmi_dx12.addon64",
            ),
        )

    path = max(existing, key=lambda item: item.stat().st_mtime)
    info = get_file_version_info(path)
    version = info.get("ProductVersion") or info.get("FileVersion") or ""
    runtime_ok = (runtime_dir / "IbVbHash.cso").is_file() and (
        runtime_dir / "dxc" / "dxcompiler.dll"
    ).is_file()
    issue = None
    if not runtime_ok:
        issue = AppError(
            ErrorCode.ADDON_INCOMPATIBLE,
            "add-on 运行时目录不完整",
            hint="重新部署 wwmi-dx12 安装包",
            context={"runtime_dir": str(runtime_dir)},
        )
    return AddonInfo(
        path=path,
        version=version,
        win64_path=Path(win64) / "wwmi_dx12.addon64",
        addon_dir_path=Path(addon_dir) / "wwmi_dx12.addon64" if addon_dir else None,
        runtime_dir=runtime_dir,
        ok=True,
        runtime_ok=runtime_ok,
        build_supported=True if log_status == "loaded" else (False if log_status == "limited" else None),
        log_status=log_status,
        log_detail=log_detail,
        issue=issue,
    )


def detect_tiers(game_root: Path) -> list[TierInfo]:
    content = Path(game_root) / "Client" / "Content"
    tiers = []
    for name in ("uhd", "hd", "sd"):
        path = content / name.upper()
        tiers.append(
            TierInfo(
                name=name,
                label=name.upper(),
                path=path,
                installed=path.is_dir(),
            )
        )
    return tiers


def _dedupe_issues(issues: list[AppError]) -> list[AppError]:
    seen: set[str] = set()
    result: list[AppError] = []
    for issue in issues:
        if issue.code in seen:
            continue
        seen.add(issue.code)
        result.append(issue)
    return result


def check_environment(config: "AppConfig") -> EnvironmentReport:
    report = EnvironmentReport()

    game: GamePaths | None = None
    configured_game = normalize_game_path(config.game_root) if config.game_root else None
    if configured_game is not None:
        game = build_game_paths(configured_game)
    else:
        detected = detect_game_roots()
        if detected:
            game = detected[0]
            if config.game_root:
                report.warnings.append("配置的游戏目录无效，已改用自动检测结果")
            if len(detected) > 1:
                report.warnings.append(f"检测到 {len(detected)} 个游戏目录，当前使用第一个")
    if game is None:
        report.issues.append(
            AppError(
                ErrorCode.GAME_NOT_FOUND,
                "未检测到《鸣潮》游戏目录",
                hint="在设置中选择包含 Wuthering Waves.exe、Client、Engine 的目录",
            )
        )
    else:
        report.game = game

    wwmi: WwmiInfo | None = None
    configured_wwmi = Path(config.wwmi_dir) if config.wwmi_dir else None
    if configured_wwmi is not None and validate_wwmi_dir(configured_wwmi):
        wwmi = WwmiInfo(
            path=configured_wwmi.resolve(),
            version=wwmi_version(configured_wwmi),
            ok=True,
            source="配置",
        )
    else:
        detected_wwmi = detect_wwmi_dirs(game.root if game else None)
        if detected_wwmi:
            wwmi = detected_wwmi[0]
            if config.wwmi_dir:
                report.warnings.append("配置的 WWMI 目录无效，已改用自动检测结果")
            if len(detected_wwmi) > 1:
                report.warnings.append(f"检测到 {len(detected_wwmi)} 个 WWMI 目录，当前使用第一个")
    if wwmi is None:
        report.issues.append(
            AppError(
                ErrorCode.WWMI_NOT_FOUND,
                "未检测到 WWMI 目录",
                hint="先用 XXMI Launcher 安装 WWMI，或在设置中指定包含 d3dx.ini 与 Core\\WWMI 的目录",
            )
        )
    else:
        report.wwmi = wwmi
        if len(str(wwmi.path)) >= MAX_WWMI_PATH:
            report.issues.append(
                AppError(
                    ErrorCode.WWMI_PATH_TOO_LONG,
                    f"WWMI 路径过长（{len(str(wwmi.path))} 字符）",
                    hint="把 WWMI 移到更短的路径（建议少于 248 字符）",
                    context={"wwmi": str(wwmi.path)},
                )
            )

    if game is not None:
        report.reshade = detect_reshade(game.win64)
        if not report.reshade.ok and report.reshade.issue:
            report.issues.append(report.reshade.issue)

        report.addon = detect_addon(game.win64, report.reshade.addon_dir)
        if not report.addon.ok and report.addon.issue:
            report.issues.append(report.addon.issue)
        elif report.addon.issue is not None:
            report.warnings.append(report.addon.issue.message)
        if report.addon.build_supported is False:
            report.issues.append(
                AppError(
                    ErrorCode.ADDON_INCOMPATIBLE,
                    "当前 ReShade 构建不支持完整 add-on",
                    hint="换用 ReShade 6.8.0+ Full Add-on Support 构建",
                    detail=report.addon.log_detail,
                )
            )

        report.tiers = detect_tiers(game.root)
        installed = [tier for tier in report.tiers if tier.installed]
        if not installed:
            report.issues.append(
                AppError(
                    ErrorCode.TIER_NOT_INSTALLED,
                    "未检测到已安装的画质资源（UHD/HD/SD）",
                    hint="用官方启动器修复游戏资源",
                )
            )
        else:
            # 用户手选过的档位优先：目录探测会把没装全的档位也当成已安装，
            # 再把他的选择改回去，游戏就会去找不存在的资源。
            if getattr(config, "resource_tier_user_set", False):
                wanted = config.resource_tier
            elif config.resource_tier in {t.name for t in installed}:
                wanted = config.resource_tier
            else:
                wanted = installed[0].name
            report.selected_tier = wanted

    report.issues = _dedupe_issues(report.issues)
    report.ready = (
        report.game is not None
        and report.wwmi.ok
        and report.reshade.ok
        and report.addon.ok
        and report.addon.runtime_ok
        and report.addon.build_supported is not False
        and any(tier.installed for tier in report.tiers)
        and not any(
            issue.code in {ErrorCode.WWMI_PATH_TOO_LONG, ErrorCode.TIER_NOT_INSTALLED}
            for issue in report.issues
        )
    )
    return report

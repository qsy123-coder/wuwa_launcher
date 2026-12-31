"""ReShade 滤镜（effect shaders + preset）接入启动流程。

三个模式里 ReShade 的位置各不相同：

* DX11：XXMI 用 ``WWMI\\reshade\\d3d12.dll`` 作为 ReShade 代理，配置在
  ``WWMI\\reshade\\ReShade.ini``。
* DX12：启动器把 ReShade 作为 ``Win64\\dxgi.dll``，配置在 ``Win64\\ReShade.ini``。
  旧版只写 ``PerformanceMode`` 与 ``AddonPath``，没有 effect 搜索路径和预设，
  所以进游戏看不到任何滤镜。
* Overtone：宿主占用了 ``dxgi.dll``/``d3d12.dll``。Overtone 的链式加载约定是
  把要排在它之后加载的代理命名为 ``<base>.reshade.dll``（``dxgi.reshade.dll``），
  这里按同一约定部署，属于实验特性。

本模块只做两件事：把 shader/texture 搜索路径与预设写进对应的 ``ReShade.ini``，
以及在需要时把 ReShade 代理作为 ``dxgi.reshade.dll`` 链到 Overtone 后面。
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from .config import AppPaths
from .errors import AppError, ErrorCode
from .ini_manager import IniDocument
from .win32 import get_file_version_info, parse_version

GENERAL = "GENERAL"
RELATIVE_SHADERS = r".\reshade-shaders\Shaders\**"
RELATIVE_TEXTURES = r".\reshade-shaders\Textures\**"
CHAIN_PROXY_NAME = "dxgi.reshade.dll"
D3D12_CHAIN_PROXY_NAME = "d3d12.reshade.dll"
CHAIN_PROXY_NAMES = (CHAIN_PROXY_NAME, D3D12_CHAIN_PROXY_NAME)


def overtone_chain_proxy_name(win64: Path | str) -> str:
    """Which ``<base>.reshade.dll`` Overtone will chain-load in *win64*.

    Overtone 26.1224 and earlier used ``dxgi.dll`` as the host and looked for
    ``dxgi.reshade.dll``.  Overtone 26.1231+ replaced the game's
    ``d3d12.dll`` with ``overtone-d3d12-runtime.dll``, falls back to Windows'
    own ``dxgi.dll``, and looks for ``d3d12.reshade.dll`` beside it.  Deploying
    the old name leaves ReShade (and its DLSS 5 NR add-on/Home panel) unloaded.
    """
    root = Path(win64)
    dxgi = root / "dxgi.dll"
    d3d12 = root / "d3d12.dll"
    from .overtone_mode import is_overtone_d3d12_runtime, is_overtone_dxgi

    # An old Overtone dxgi host still takes precedence if one is present.
    if is_overtone_dxgi(dxgi):
        return CHAIN_PROXY_NAME
    if is_overtone_d3d12_runtime(d3d12):
        return D3D12_CHAIN_PROXY_NAME
    return CHAIN_PROXY_NAME

# 链在 Overtone 后面的 ReShade 只能安全做颜色/锐化类后处理：Overtone 的
# mod 角色绘制不进游戏的 depth buffer，MXAO / SuperDepth3D / DOF 这类
# 深度效果会把上一帧的深度套在当前画面上，人物边缘出现一层跟不上的人影。
LIGHT_PRESET_NAME = "WuWa Overtone Light"
LIGHT_TECHNIQUES = [
    "Clarity@Clarity.fx",
    "Vibrance@Vibrance.fx",
    "LumaSharpen@LumaSharpen.fx",
    "Levels@Levels.fx",
]


def light_preset_text() -> str:
    techniques = ",".join(LIGHT_TECHNIQUES)
    return (
        "; WuWa 启动器生成：Overtone 链式滤镜的轻量预设。\n"
        "; 只含颜色与锐化，不含任何需要 depth buffer 的效果\n"
        "; （MXAO / SuperDepth3D / DOF 在 Overtone 后面会留下残影）。\n"
        f"Techniques={techniques}\n"
        f"TechniqueSorting={techniques}\n"
    )


def ensure_light_preset(directory: Path | str) -> Path:
    target = Path(directory) / f"{LIGHT_PRESET_NAME}.ini"
    target.parent.mkdir(parents=True, exist_ok=True)
    text = light_preset_text()
    try:
        if not target.is_file() or target.read_text(encoding="utf-8") != text:
            target.write_text(text, encoding="utf-8")
    except OSError:
        pass
    return target


def split_paths(text: str) -> list[str]:
    """Split a settings field: ``;``/newline separated, ``|`` also accepted."""
    if not text:
        return []
    parts: list[str] = []
    for chunk in text.replace("\n", ";").replace("|", ";").split(";"):
        value = chunk.strip().strip('"')
        if value:
            parts.append(value)
    return parts


def _with_wildcard(path: Path, kind: str) -> str:
    return str(path / kind / "**")


def _merge_search_paths(current: str, additions: list[str]) -> str:
    seen: list[str] = []
    lowered: set[str] = set()
    for entry in current.split(","):
        value = entry.strip()
        if not value:
            continue
        key = value.lower().rstrip("\\/")
        if key in lowered:
            continue
        lowered.add(key)
        seen.append(value)
    for entry in additions:
        key = entry.lower().rstrip("\\/")
        if key in lowered:
            continue
        lowered.add(key)
        seen.append(entry)
    return ",".join(seen)


def is_reshade_proxy(path: Path | str) -> bool:
    target = Path(path)
    if not target.is_file():
        return False
    try:
        info = get_file_version_info(target)
    except OSError:
        return False
    product = (info.get("ProductName") or info.get("FileDescription") or "").lower()
    version = parse_version(info.get("FileVersion") or info.get("ProductVersion") or "")
    return "reshade" in product and version >= (6, 0, 0, 0)


@dataclass
class PresetEntry:
    name: str
    path: Path

    def to_dict(self) -> dict[str, str]:
        return {"name": self.name, "path": str(self.path)}


class ReshadeFilters:
    """ReShade 滤镜配置：搜索路径、预设选择、Overtone 链式代理。"""

    def __init__(
        self,
        config,
        game,
        wwmi_dir: Path | str | None = None,
        presets_dir: Path | str | None = None,
    ) -> None:
        self.config = config
        self.game = game
        self.wwmi_dir = Path(wwmi_dir) if wwmi_dir else (
            Path(config.wwmi_dir) if getattr(config, "wwmi_dir", "") else None
        )
        self.presets_dir = (
            Path(presets_dir) if presets_dir else AppPaths().presets
        )

    # ------------------------------------------------------------------ state
    @property
    def enabled(self) -> bool:
        return bool(getattr(self.config, "reshade_enabled", False))

    @property
    def chain_overtone(self) -> bool:
        return bool(getattr(self.config, "reshade_overtone_chain", False))

    def reshade_dir(self) -> Path | None:
        if self.wwmi_dir is None:
            return None
        candidate = self.wwmi_dir / "reshade"
        return candidate if candidate.is_dir() else None

    def shader_roots(self) -> list[Path]:
        roots: list[Path] = []
        for value in split_paths(getattr(self.config, "reshade_shader_dirs", "")):
            roots.append(Path(value))
        reshade = self.reshade_dir()
        if reshade is not None:
            roots.append(reshade / "reshade-shaders" / "Shaders")
        roots.append(Path(self.game.win64) / "reshade-shaders" / "Shaders")
        unique: dict[str, Path] = {}
        for root in roots:
            unique.setdefault(str(root).lower(), root)
        return [root for root in unique.values() if root.is_dir()]

    def texture_roots(self) -> list[Path]:
        roots: list[Path] = []
        reshade = self.reshade_dir()
        if reshade is not None:
            roots.append(reshade / "reshade-shaders" / "Textures")
        roots.append(Path(self.game.win64) / "reshade-shaders" / "Textures")
        unique: dict[str, Path] = {}
        for root in roots:
            unique.setdefault(str(root).lower(), root)
        return [root for root in unique.values() if root.is_dir()]

    def preset_roots(self) -> list[Path]:
        roots: list[Path] = []
        ensure_light_preset(self.presets_dir)
        roots.append(self.presets_dir)
        for value in split_paths(getattr(self.config, "reshade_preset_dirs", "")):
            roots.append(Path(value))
        reshade = self.reshade_dir()
        if reshade is not None:
            roots.append(reshade / "presets")
            roots.append(reshade)
        roots.append(Path(self.game.win64) / "presets")
        roots.append(Path(self.game.win64))
        # Whatever folder the active PresetPath lives in is the handiest
        # source of sibling presets (most packs ship 5-10 in one folder).
        current = self.ini_preset_path()
        if current is not None:
            roots.append(current.parent)
        unique: dict[str, Path] = {}
        for root in roots:
            unique.setdefault(str(root).lower(), root)
        return [root for root in unique.values() if root.is_dir()]

    def list_presets(self) -> list[PresetEntry]:
        entries: list[PresetEntry] = []
        seen: set[str] = set()
        current = self.ini_preset_path()
        if current is not None:
            entries.append(PresetEntry(current.stem, current))
            seen.add(str(current).lower())
        for root in self.preset_roots():
            try:
                files = sorted(root.glob("*.ini"))
            except OSError:
                continue
            for path in files:
                key = str(path).lower()
                if key in seen or path.name.lower() == "reshade.ini":
                    continue
                seen.add(key)
                entries.append(PresetEntry(path.stem, path))
        return entries

    def _configured_preset(self) -> Path | None:
        value = str(getattr(self.config, "reshade_preset", "") or "").strip()
        if not value:
            return None
        candidate = Path(value)
        if candidate.is_file():
            return candidate
        for root in self.preset_roots():
            named = root / (value if value.lower().endswith(".ini") else f"{value}.ini")
            if named.is_file():
                return named
        return None

    def ini_preset_path(self) -> Path | None:
        ini = self.ini_path("dx11")
        if ini is None or not ini.is_file():
            return None
        try:
            value = IniDocument.load(ini).get(GENERAL, "PresetPath", "")
        except OSError:
            return None
        if not value.strip():
            return None
        candidate = Path(value.strip())
        return candidate if candidate.is_file() else None

    def resolve_preset(self) -> Path | None:
        return self._configured_preset()

    def light_preset_enabled(self) -> bool:
        return bool(getattr(self.config, "reshade_light_for_overtone", True))

    def effective_preset(self, mode: str, chained: bool = False) -> Path | None:
        """Chained Overtone runs force the depth-free light preset.

        The user's own preset is still used for DX11 and plain DX12; only the
        Overtone chain swaps it, because depth-based effects there leave a
        ghost layer behind modded characters.
        """
        if chained and self.light_preset_enabled():
            return ensure_light_preset(self.presets_dir)
        return self.resolve_preset()

    def ini_path(self, mode: str) -> Path | None:
        if mode == "dx11":
            reshade = self.reshade_dir()
            return reshade / "ReShade.ini" if reshade is not None else None
        return Path(self.game.win64) / "ReShade.ini"

    # ------------------------------------------------------------------ apply
    def _search_values(self, mode: str) -> tuple[list[str], list[str]]:
        shader_entries: list[str] = []
        texture_entries: list[str] = []
        ini = self.ini_path(mode)
        if ini is not None:
            parent = ini.parent
            if (parent / "reshade-shaders" / "Shaders").is_dir():
                shader_entries.append(RELATIVE_SHADERS)
            if (parent / "reshade-shaders" / "Textures").is_dir():
                texture_entries.append(RELATIVE_TEXTURES)
        for root in self.shader_roots():
            shader_entries.append(_with_wildcard(root, ""))
        for root in self.texture_roots():
            texture_entries.append(_with_wildcard(root, ""))
        return shader_entries, texture_entries

    def apply(self, mode: str, chained: bool = False) -> dict[str, object]:
        """Write effect/texture paths and the chosen preset into ReShade.ini.

        Existing entries are kept; only missing roots are appended, so a
        hand-tuned ReShade.ini survives.  An empty preset setting keeps the
        file's current ``PresetPath`` untouched.
        """
        ini = self.ini_path(mode)
        if ini is None:
            return {"mode": mode, "applied": False, "reason": "没有 ReShade 目录"}
        document = IniDocument.load(ini)
        shader_entries, texture_entries = self._search_values(mode)
        current_shaders = document.get(GENERAL, "EffectSearchPaths", "")
        current_textures = document.get(GENERAL, "TextureSearchPaths", "")
        values: dict[str, object] = {
            "EffectSearchPaths": _merge_search_paths(current_shaders, shader_entries),
            "TextureSearchPaths": _merge_search_paths(current_textures, texture_entries),
        }
        if not document.get(GENERAL, "PerformanceMode", ""):
            values["PerformanceMode"] = "0"

        preset = self.effective_preset(mode, chained)
        if preset is not None:
            values["PresetPath"] = str(preset)
            if not document.get(GENERAL, "PresetTransitionDuration", ""):
                values["PresetTransitionDuration"] = "1000"
        if chained and self.light_preset_enabled():
            # Only the light preset's techniques are loaded or compiled, and
            # ReShade skips its per-effect cache bookkeeping.
            values["PerformanceMode"] = "1"
            values["SkipLoadingDisabledEffects"] = "1"

        document.upsert(GENERAL, values)
        document.save()
        return {
            "mode": mode,
            "ini": str(ini),
            "preset": str(preset) if preset else "",
            "shader_roots": [str(path) for path in self.shader_roots()],
            "texture_roots": [str(path) for path in self.texture_roots()],
            "applied": True,
        }

    def apply_for_launch(self, mode: str, chained: bool = False) -> dict[str, object]:
        if not self.enabled:
            return {"mode": mode, "applied": False, "reason": "未启用滤镜"}
        return self.apply(mode, chained=chained)

    # ------------------------------------------------------------- overtone
    def chain_proxy_source(self, dx12_asset_dir: Path | None) -> Path | None:
        """The ReShade dxgi proxy to chain after Overtone."""
        candidates: list[Path] = []
        if dx12_asset_dir is not None:
            candidates.append(Path(dx12_asset_dir) / "dxgi.dll")
        reshade = self.reshade_dir()
        if reshade is not None:
            candidates.append(reshade / "d3d12.dll")
        for candidate in candidates:
            if is_reshade_proxy(candidate):
                return candidate
        return None

    def chain_status(self) -> dict[str, object]:
        win64 = Path(self.game.win64)
        proxy = win64 / overtone_chain_proxy_name(win64)
        return {
            "enabled": self.enabled and self.chain_overtone,
            "proxy": str(proxy),
            "present": proxy.is_file(),
        }

    def require_chain_proxy(self, dx12_asset_dir: Path | None) -> Path:
        source = self.chain_proxy_source(dx12_asset_dir)
        if source is None:
            raise AppError(
                ErrorCode.RESHADE_NOT_FOUND,
                "Overtone 滤镜需要 ReShade 6.x 代理",
                hint="先准备 DX12 模式的 ReShade 资产，或在设置里指定 WWMI\\reshade",
            )
        return source

"""Select the Overtone DX12 DLSS5 NR bundle shipped in the payload.

The package is the Lecram "DLSS5 NR v11" hand-install set (build v15.6.67):
``dlss5-nr.addon64`` (ReShade add-on) plus one NVIDIA neural-rendering
runtime per GPU family.  RTX 20/30/40 share a runtime and also get the
``renodx-mfgunlock.addon64`` multi-frame-generation unlock; RTX 50 uses its
own runtime and ships no MFG add-on.  Overtone chains ReShade as
``dxgi.reshade.dll``; the add-on looks for ``nvngx_dlssnr.dll`` beside
itself / the game exe / ``NRRuntimePath``, so both files live in Win64.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

from . import startup_log
from .gpu import nvidia_generation

PAYLOAD_DIR = "dlss5-nr"
ADDON_NAME = "dlss5-nr.addon64"
BUILD_JSON = "dlss5-nr.build.json"
RUNTIME_NAME = "nvngx_dlssnr.dll"
MFG_ADDON_NAME = "renodx-mfgunlock.addon64"

RUNTIME_FILES = {
    "20-30-40": "nvngx_dlssnr_20-30-40.dll",
    "50": "nvngx_dlssnr_50.dll",
}

ADDON_SHA256 = "9f31d06ca7ae77bdd493c34740c646c940761aae9e3cf6cd2d9befd7fb3e07e0"
RUNTIME_SHA256 = {
    "20-30-40": "cdfa6c1ec784867182164c7836f324f087b5c9f374d0c9fe46f54999feabf3ed",
    "50": "2bc19bc09a7b89dd44f73e2ac0108fcc586e2154bdd0830f242f4f040e28789f",
}
MFG_SHA256 = "2495b4079892217435fad32ca70e9d86ece1fb158e8d396e30cbafe8994177dd"
ADDON_VERSION = "v15.6.67"
DLSS_VERSION = "310.9.16"

_GENERATION_ALIASES = {
    "auto": "",
    "": "",
    "20-30": "20-30-40",
    "20-30-40": "20-30-40",
    "30": "20-30-40",
    "40": "20-30-40",
    "50": "50",
}
VALID_GENERATIONS = ("auto", "20-30-40", "50", "off")


@dataclass(frozen=True)
class Dlss5Bundle:
    generation: str = ""
    addon: Path | None = None
    build_json: Path | None = None
    runtime: Path | None = None
    mfg: Path | None = None
    version: str = ""
    reason: str = ""

    @property
    def active(self) -> bool:
        return self.addon is not None and self.runtime is not None

    def description(self) -> str:
        if not self.active:
            return self.reason or "未启用"
        parts = [f"DLSS5 NR {self.version}", self.generation]
        if self.mfg is not None:
            parts.append("MFG")
        return " · ".join(parts)


def normalize_generation(value: str | None) -> str:
    lowered = str(value or "auto").strip().lower()
    return _GENERATION_ALIASES.get(lowered, lowered)


def _build_version(path: Path | None) -> str:
    if path is None or not path.is_file():
        return ADDON_VERSION
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return ADDON_VERSION
    name = str(data.get("build_name") or "").strip()
    return name or ADDON_VERSION


def select_bundle(
    payload_root: Path | str | None,
    *,
    enabled: bool = True,
    generation: str = "auto",
    mfg_unlock: bool = True,
) -> Dlss5Bundle:
    """Return the per-generation DLSS5 bundle staged under ``payload``.

    Never raises: an absent payload directory, an unsupported GPU or ``off``
    simply yields an inactive bundle so Overtone still starts without DLSS5.
    """
    if not enabled:
        return Dlss5Bundle(reason="disabled")
    requested = normalize_generation(generation)
    if requested == "off":
        return Dlss5Bundle(reason="disabled")
    if payload_root in (None, ""):
        return Dlss5Bundle(reason="payload_missing")
    root = Path(payload_root) / PAYLOAD_DIR
    if not root.is_dir():
        return Dlss5Bundle(reason="payload_missing")
    if requested:
        selected = requested
    else:
        detected = nvidia_generation()
        selected = _GENERATION_ALIASES.get(str(detected or ""), "")
    if selected not in RUNTIME_FILES:
        return Dlss5Bundle(reason="unknown_gpu")
    addon = root / ADDON_NAME
    runtime = root / RUNTIME_FILES[selected]
    if not addon.is_file() or not runtime.is_file():
        startup_log.log(
            f"dlss5-overtone: payload DLSS5 文件不完整 addon={addon.is_file()} "
            f"runtime={runtime.is_file()} gen={selected}",
            "WARNING",
        )
        return Dlss5Bundle(generation=selected, reason="incomplete")
    build_json = root / BUILD_JSON
    mfg: Path | None = None
    if selected == "20-30-40" and mfg_unlock:
        candidate = root / MFG_ADDON_NAME
        if candidate.is_file():
            mfg = candidate
    return Dlss5Bundle(
        generation=selected,
        addon=addon,
        build_json=build_json if build_json.is_file() else None,
        runtime=runtime,
        mfg=mfg,
        version=_build_version(build_json),
    )


def bundle_problems(bundle: Dlss5Bundle) -> list[str]:
    """Missing or hash-mismatched files for a supposedly active bundle."""
    if not bundle.active:
        return []
    from .mode_assets import sha256_file

    problems: list[str] = []
    checks = [
        ("插件", bundle.addon, ADDON_SHA256),
        ("运行库", bundle.runtime, RUNTIME_SHA256.get(bundle.generation, "")),
    ]
    if bundle.mfg is not None:
        checks.append(("MFG 插件", bundle.mfg, MFG_SHA256))
    for label, path, expected in checks:
        if path is None or not path.is_file():
            problems.append(f"缺少 DLSS5 {label}：{path}")
            continue
        if expected:
            try:
                actual = sha256_file(path).lower()
            except OSError as exc:
                problems.append(f"无法读取 DLSS5 {label}：{exc}")
                continue
            if actual != expected.lower():
                problems.append(f"DLSS5 {label}版本不一致：{path}")
    return problems

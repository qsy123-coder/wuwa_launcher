"""Select the per-generation ``nvngx_dlssnr.dll`` shipped in the payload."""

from __future__ import annotations

from pathlib import Path

from .gpu import nvidia_generation

RUNTIME_FILES = {
    "20-30": "nvngx_dlssnr_20-30.dll",
    "40": "nvngx_dlssnr_40.dll",
    "50": "nvngx_dlssnr_50.dll",
}

# Written after a launch failure when the selected per-generation runtime is
# suspected; forces the universal 310.8 build from then on.
FORCE_UNIVERSAL_MARKER = "force-universal-runtime"


def force_universal(payload_root: Path | str) -> bool:
    root = Path(payload_root)
    return (root.parent / "data" / FORCE_UNIVERSAL_MARKER).is_file()


def select_runtime(payload_root: Path | str) -> Path | None:
    """Return the best available runtime for this GPU.

    Preference: exact generation from ``payload/runtimes``, then the universal
    fallback, then the payload's default ReShade DLL.  ``None`` means the
    launcher should leave an existing user-supplied DLL alone.
    """
    root = Path(payload_root)
    runtimes = root / "runtimes"
    universal = runtimes / "nvngx_dlssnr_universal.dll"
    if force_universal(root) and universal.is_file():
        return universal
    if runtimes.is_dir():
        generation = nvidia_generation()
        if generation:
            candidate = runtimes / RUNTIME_FILES[generation]
            if candidate.is_file():
                return candidate
    if universal.is_file():
        return universal
    default = root / "XXMI" / "WWMI" / "reshade" / "nvngx_dlssnr.dll"
    return default if default.is_file() else None

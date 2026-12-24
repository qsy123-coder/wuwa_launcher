"""Backwards-compatible shim: MainWindow now lives in the SPA shell."""

from __future__ import annotations

from .app_window import AppWindow
from .launch_page import MODE_LABELS, MODE_OPTIONS, TARGET_NAMES

MainWindow = AppWindow
MODE_VALUES = list(MODE_LABELS.values())
LABEL_MODES = {label: key for key, label in MODE_LABELS.items()}

__all__ = [
    "LABEL_MODES",
    "MODE_LABELS",
    "MODE_OPTIONS",
    "MODE_VALUES",
    "MainWindow",
    "TARGET_NAMES",
]

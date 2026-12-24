"""Backwards-compatible shim: SimpleWindow now lives in the SPA shell."""

from __future__ import annotations

from .app_window import AppWindow
from .launch_page import MODE_LABELS, MODE_OPTIONS, TARGET_NAMES

SimpleWindow = AppWindow

__all__ = ["MODE_LABELS", "MODE_OPTIONS", "SimpleWindow", "TARGET_NAMES"]

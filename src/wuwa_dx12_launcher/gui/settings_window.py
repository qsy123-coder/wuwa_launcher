"""Backwards-compatible shim: SettingsWindow is now an embedded page."""

from __future__ import annotations

from .settings_page import SettingsPage

SettingsWindow = SettingsPage

__all__ = ["SettingsPage", "SettingsWindow"]

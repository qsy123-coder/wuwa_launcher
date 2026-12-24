"""Backwards-compatible shim: BackupWindow is now an embedded page."""

from __future__ import annotations

from .backup_page import BackupPage

BackupWindow = BackupPage

__all__ = ["BackupPage", "BackupWindow"]

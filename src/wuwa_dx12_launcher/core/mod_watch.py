"""Watch the Mods folder for external Mod additions/removals.

The native Timbre backend does not notify the launcher when a Mod folder is
added, deleted or renamed outside the launcher (Explorer, JASM, 7-Zip, ...).
Polling the small set of Mod roots (``iter_mod_roots`` stops at each Mod) is
cheap and lets the Mod management page refresh itself immediately.
"""

from __future__ import annotations

import os
import threading
import time
from pathlib import Path
from typing import Callable


def mod_root_snapshot(root: Path | str | None) -> tuple[str, ...]:
    """Stable snapshot of every Mod root under *root* (paths only)."""
    if root is None:
        return ()
    try:
        base = Path(root)
        if not base.is_dir():
            return ()
        from .overtone_mods import iter_mod_roots

        return tuple(
            os.path.normcase(str(path)) for path in iter_mod_roots(base)
        )
    except Exception:
        return ()


class ModsFolderWatcher:
    """Call *on_change* after the Mod root set changes and settles."""

    def __init__(
        self,
        root_provider: Callable[[], Path | str | None],
        on_change: Callable[[], None],
        *,
        interval: float = 0.3,
        settle: float = 0.25,
    ) -> None:
        self._root_provider = root_provider
        self._on_change = on_change
        self.interval = max(0.05, float(interval))
        self.settle = max(0.0, float(settle))
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    @property
    def is_running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def start(self) -> "ModsFolderWatcher":
        if self.is_running:
            return self
        self._stop.clear()
        self._thread = threading.Thread(
            target=self._run, name="mods-folder-watch", daemon=True
        )
        self._thread.start()
        return self

    def stop(self, wait: float = 1.0) -> None:
        self._stop.set()
        thread = self._thread
        if thread is not None and thread.is_alive():
            thread.join(timeout=wait)

    def _run(self) -> None:
        last: tuple[str, ...] | None = None
        pending: tuple[str, ...] | None = None
        dirty_at: float | None = None
        while not self._stop.wait(self.interval):
            try:
                root = self._root_provider()
            except Exception:
                root = None
            if root is None or not Path(root).is_dir():
                last = None
                pending = None
                dirty_at = None
                continue
            snapshot = mod_root_snapshot(root)
            if last is None:
                last = snapshot
                continue
            now = time.monotonic()
            if snapshot != last:
                if snapshot != pending:
                    pending = snapshot
                    dirty_at = now
            elif pending is not None:
                pending = None
                dirty_at = None
            if dirty_at is not None and now - dirty_at >= self.settle:
                if pending is not None and pending != last:
                    last = pending
                    try:
                        self._on_change()
                    except Exception:
                        pass
                pending = None
                dirty_at = None

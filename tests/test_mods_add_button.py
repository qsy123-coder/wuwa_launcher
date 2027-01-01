from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from wuwa_dx12_launcher.gui.mods_window import ModsPage


class _FakePage:
    """Bare ModsPage surface for the add/drop intake flows."""

    _alive = ModsPage._alive
    _set_busy = ModsPage._set_busy
    _install_paths = ModsPage._install_paths
    on_drop_paths = ModsPage.on_drop_paths
    on_add_mods = ModsPage.on_add_mods
    _pick_mod_source = ModsPage._pick_mod_source
    _post_banner = ModsPage._post_banner
    _drop_done = ModsPage._drop_done

    def __init__(self, choice: str | None = "files") -> None:
        self._busy = False
        self.banner = mock.Mock()
        self.buttons = [mock.Mock(), mock.Mock()]
        self.add_button = mock.Mock()
        self.app = mock.Mock()
        self.app.install_dropped_mods.return_value = SimpleNamespace(
            summary=lambda: "已安装 1 个 Mod", errors=[]
        )
        self.window = mock.Mock()
        self.window.choose_add_source.side_effect = lambda anchor, select: select(choice) if choice else None
        self._log = mock.Mock()
        self.refreshed = 0
        self.failed: list[BaseException] = []

    def winfo_exists(self) -> bool:
        return True

    def winfo_toplevel(self):
        return self.window

    def after(self, _delay: int, callback) -> None:
        callback()

    def refresh(self) -> None:
        self.refreshed += 1

    def _thread(self, fn, done, error) -> None:
        try:
            result = fn()
        except BaseException as exc:  # noqa: BLE001
            error(exc)
        else:
            done(result)

    def _action_failed(self, exc: Exception) -> None:
        self.failed.append(exc)


class LibraryChoiceTests(unittest.TestCase):
    def test_wwmi_root_resolves_to_its_mods_folder(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "d3dx.ini").write_text("", encoding="utf-8")
            (root / "Mods").mkdir()
            self.assertEqual(
                ModsPage._resolve_library_choice(root), root / "Mods"
            )

    def test_plain_folder_is_kept_as_library(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "MyMods"
            root.mkdir()
            self.assertEqual(
                ModsPage._resolve_library_choice(root), root
            )


class AddModsButtonTests(unittest.TestCase):
    def test_add_button_runs_in_window_chooser_and_installs_selected_files(
        self,
    ) -> None:
        page = _FakePage(choice="files")
        picked = ("C:/mods/a.zip", "C:/mods/b.exe")
        with mock.patch(
            "tkinter.filedialog.askopenfilenames", return_value=picked
        ) as ask:
            page.on_add_mods()
        ask.assert_called_once()
        kwargs = ask.call_args.kwargs
        self.assertEqual(kwargs["parent"], page.window)
        patterns = " ".join(
            pattern for _label, pattern in kwargs["filetypes"]
        )
        for ext in ("*.zip", "*.rar", "*.7z", "*.exe"):
            self.assertIn(ext, patterns)
        page.app.install_dropped_mods.assert_called_once()
        args, call_kwargs = page.app.install_dropped_mods.call_args
        self.assertEqual(list(args[0]), list(picked))
        status_handler = call_kwargs["on_status"]
        self.assertIs(status_handler.__self__, page)
        self.assertIs(status_handler.__func__, page._post_banner.__func__)
        banner_texts = [
            call.kwargs.get("text")
            for call in page.banner.configure.call_args_list
            if "text" in call.kwargs
        ]
        self.assertTrue(any("正在安装所选的 Mod" in t for t in banner_texts))
        self.assertFalse(page._busy)
        self.assertEqual(page.refreshed, 1)

    def test_add_button_can_install_folder(self) -> None:
        page = _FakePage(choice="folder")
        with mock.patch(
            "tkinter.filedialog.askdirectory", return_value="C:/mods/MyMod"
        ) as ask:
            page.on_add_mods()
        ask.assert_called_once()
        self.assertTrue(ask.call_args.kwargs["mustexist"])
        page.app.install_dropped_mods.assert_called_once()
        self.assertEqual(
            list(page.app.install_dropped_mods.call_args.args[0]),
            ["C:/mods/MyMod"],
        )

    def test_add_button_cancel_does_nothing(self) -> None:
        page = _FakePage(choice=None)
        with mock.patch(
            "tkinter.filedialog.askopenfilenames"
        ) as ask_files, mock.patch(
            "tkinter.filedialog.askdirectory"
        ) as ask_dir:
            page.on_add_mods()
        ask_files.assert_not_called()
        ask_dir.assert_not_called()
        page.app.install_dropped_mods.assert_not_called()

    def test_add_button_cancelled_native_dialog_does_nothing(self) -> None:
        page = _FakePage(choice="files")
        with mock.patch(
            "tkinter.filedialog.askopenfilenames", return_value=""
        ):
            page.on_add_mods()
        page.app.install_dropped_mods.assert_not_called()

    def test_add_button_busy_blocks_before_chooser(self) -> None:
        page = _FakePage(choice="files")
        page._busy = True
        page.on_add_mods()
        page.window.choose_add_source.assert_not_called()
        page.banner.configure.assert_called_once_with(
            text="当前有任务进行中，稍后再添加 Mod。"
        )

    def test_drop_paths_keeps_existing_busy_and_status_wording(self) -> None:
        page = _FakePage()
        page.on_drop_paths(["C:/mods/demo.zip"])
        banner_texts = [
            call.kwargs.get("text")
            for call in page.banner.configure.call_args_list
            if "text" in call.kwargs
        ]
        self.assertTrue(any("正在安装拖入的 Mod" in t for t in banner_texts))
        page.app.install_dropped_mods.assert_called_once()

        busy = _FakePage()
        busy._busy = True
        busy.on_drop_paths(["C:/mods/demo.zip"])
        busy.banner.configure.assert_called_once_with(
            text="当前有任务进行中，稍后再拖入 Mod。"
        )
        busy.app.install_dropped_mods.assert_not_called()

    def test_set_busy_toggles_add_button_and_action_buttons(self) -> None:
        page = _FakePage()
        page._set_busy(True, "working")
        page.add_button.configure.assert_called_with(state="disabled")
        page.buttons[0].configure.assert_called_with(state="disabled")
        page.banner.configure.assert_called_with(
            text="working", text_color=mock.ANY
        )
        page._set_busy(False)
        page.add_button.configure.assert_called_with(state="normal")
        self.assertFalse(page._busy)


if __name__ == "__main__":
    unittest.main()

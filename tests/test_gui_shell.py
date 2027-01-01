from __future__ import annotations

import unittest
from types import SimpleNamespace
from unittest import mock

from wuwa_dx12_launcher.core.errors import AppError
from wuwa_dx12_launcher.gui import theme, widgets
from wuwa_dx12_launcher.gui.app_window import AppWindow
from wuwa_dx12_launcher.gui.mods_window import mod_state
from wuwa_dx12_launcher.gui.simple_window import SimpleWindow


class _FakeHost:
    def __init__(self, confirm_result: bool = True) -> None:
        self.notifications: list[tuple[str, str, int | None]] = []
        self.confirm_calls: list[dict] = []
        self.confirm_result = confirm_result

    def notify(self, text: str, tone: str = "info", auto_hide_ms=None) -> None:
        self.notifications.append((text, tone, auto_hide_ms))

    def confirm_dialog(self, message: str, **kwargs) -> bool:
        self.confirm_calls.append({"message": message, **kwargs})
        return self.confirm_result


class _FakeParent:
    def __init__(self, host=None) -> None:
        self._host = host
        self.app = SimpleNamespace(gui_window=host) if host is not None else None

    def winfo_toplevel(self):
        return self._host


class WidgetRoutingTests(unittest.TestCase):
    def test_show_error_routes_to_host_banner(self) -> None:
        host = _FakeHost()
        with mock.patch.object(widgets.messagebox, "showerror") as showerror:
            widgets.show_error(
                _FakeParent(host),
                AppError("E001", "boom", hint="fix it"),
            )
        showerror.assert_not_called()
        text, tone, auto_hide = host.notifications[0]
        self.assertEqual(tone, "error")
        self.assertIsNone(auto_hide)
        self.assertIn("[E001] boom", text)
        self.assertIn("fix it", text)

    def test_show_info_and_warning_use_tones(self) -> None:
        host = _FakeHost()
        parent = _FakeParent(host)
        widgets.show_info(parent, "done")
        widgets.show_warning(parent, "careful")
        self.assertEqual(host.notifications[0][1], "info")
        self.assertEqual(host.notifications[0][2], 5000)
        self.assertEqual(host.notifications[1][1], "warning")
        self.assertIsNone(host.notifications[1][2])

    def test_notify_falls_back_to_app_gui_window(self) -> None:
        host = _FakeHost()
        parent = SimpleNamespace(
            winfo_toplevel=lambda: None,
            app=SimpleNamespace(gui_window=host),
        )
        self.assertTrue(widgets._notify(parent, "hello", "success", auto_hide_ms=1000))
        self.assertEqual(host.notifications, [("hello", "success", 1000)])

    def test_ask_confirm_uses_in_window_dialog(self) -> None:
        host = _FakeHost(confirm_result=True)
        ok = widgets.ask_confirm(
            _FakeParent(host),
            "Title",
            "Sure?",
            confirm_text="Go",
            cancel_text="No",
            danger=True,
        )
        self.assertTrue(ok)
        call = host.confirm_calls[0]
        self.assertEqual(call["confirm_text"], "Go")
        self.assertEqual(call["cancel_text"], "No")
        self.assertTrue(call["danger"])
        self.assertEqual(call["title"], "Title")

    def test_ask_confirm_falls_back_without_host(self) -> None:
        parent = _FakeParent(None)
        parent.app = None
        with mock.patch.object(widgets.messagebox, "askyesno", return_value=False) as ask:
            self.assertFalse(widgets.ask_confirm(parent, "T", "M"))
        ask.assert_called_once()

    def test_choose_from_list_short_circuits_single_item(self) -> None:
        self.assertIsNone(widgets.choose_from_list(None, "T", []))
        self.assertEqual(widgets.choose_from_list(None, "T", ["only"]), "only")


class ShellStyleTests(unittest.TestCase):
    def test_theme_button_kwargs_use_tokens(self) -> None:
        primary = theme.primary_button_kwargs()
        secondary = theme.secondary_button_kwargs()
        ghost = theme.ghost_button_kwargs()
        self.assertEqual(primary["fg_color"], theme.BLACK)
        self.assertEqual(secondary["fg_color"], theme.WHITE)
        self.assertEqual(secondary["border_color"], theme.BLACK)
        self.assertEqual(secondary["border_width"], theme.BORDER_W)
        self.assertEqual(ghost["fg_color"], theme.WHITE)

    def test_single_window_start_labels_match_modes(self) -> None:
        window = AppWindow.__new__(AppWindow)
        self.assertEqual(window._start_text("dx11"), "用 DX11 开始游戏")
        self.assertEqual(window._start_text("dx12"), "用 DX12 WWMI 开始游戏")
        self.assertEqual(window._start_text("overtone"), "用 DX12 Overtone 开始游戏")

    def test_simple_window_alias_is_the_spa_shell(self) -> None:
        self.assertIs(SimpleWindow, AppWindow)

    def test_mod_state_colors_use_theme_tokens(self) -> None:
        text, color = mod_state(
            {"enabled": True, "converted": True, "readable": True, "in_profile": True}
        )
        self.assertEqual(text, "Overtone 已激活")
        self.assertEqual(color, theme.SUCCESS)

    def test_flat_design_tokens(self) -> None:
        self.assertEqual(theme.BLACK, "#000000")
        self.assertEqual(theme.WHITE, "#ffffff")
        self.assertEqual(theme.PINK, "#ff3366")
        self.assertEqual(theme.MINT, "#00d4aa")
        self.assertEqual(theme.YELLOW, "#ffcc00")
        self.assertEqual(theme.OCHRE, "#b45700")
        self.assertEqual(theme.RADIUS_CARD, 0)
        self.assertEqual(theme.RADIUS_CONTROL, 0)
        self.assertEqual(theme.RADIUS_TAG, 0)
        self.assertEqual(theme.BORDER_W, 2)

    def test_flat_button_state_colors(self) -> None:
        primary = widgets.FlatButton.__new__(widgets.FlatButton)
        primary._flat_variant = "primary"
        primary._flat_selected = False
        self.assertEqual(primary._flat_colors("normal"), (theme.BLACK, theme.WHITE, theme.BLACK))
        self.assertEqual(primary._flat_colors("hover"), (theme.WHITE, theme.BLACK, theme.BLACK))
        self.assertEqual(primary._flat_colors("active"), (theme.PINK, theme.WHITE, theme.PINK))

        secondary = widgets.FlatButton.__new__(widgets.FlatButton)
        secondary._flat_variant = "secondary"
        secondary._flat_selected = False
        self.assertEqual(secondary._flat_colors("normal"), (theme.WHITE, theme.BLACK, theme.BLACK))
        self.assertEqual(secondary._flat_colors("hover"), (theme.BLACK, theme.WHITE, theme.BLACK))

        segment = widgets.FlatButton.__new__(widgets.FlatButton)
        segment._flat_variant = "segment"
        segment._flat_selected = True
        self.assertEqual(segment._flat_colors("normal"), (theme.BLACK, theme.WHITE, theme.BLACK))
        segment._flat_selected = False
        self.assertEqual(segment._flat_colors("normal"), (theme.WHITE, theme.BLACK, theme.WHITE))

    def test_mods_page_refreshes_on_every_visit_even_after_prefetch(self) -> None:
        from wuwa_dx12_launcher.gui.mods_window import ModsPage

        class _Fake:
            _busy = False
            _needs_refresh = True

            def __init__(self) -> None:
                self.calls = 0

            def refresh(self) -> None:
                self.calls += 1

        fake = _Fake()
        ModsPage.on_show(fake)
        fake._needs_refresh = False
        ModsPage.on_show(fake)
        self.assertEqual(fake.calls, 2)
        fake._needs_refresh = True
        ModsPage.on_show(fake)
        self.assertEqual(fake.calls, 3)

    def test_backup_page_on_show_skips_when_signature_unchanged(self) -> None:
        from wuwa_dx12_launcher.gui.backup_page import BackupPage

        class _Fake:
            _populated = True
            _signature = 42

            def __init__(self) -> None:
                self.calls = 0
                self.signature = 42

            def _backup_signature(self):
                return self.signature

            def _refresh_list(self) -> None:
                self.calls += 1

        fake = _Fake()
        BackupPage.on_show(fake)
        self.assertEqual(fake.calls, 0)
        fake.signature = 43
        BackupPage.on_show(fake)
        self.assertEqual(fake.calls, 1)


if __name__ == "__main__":
    unittest.main()

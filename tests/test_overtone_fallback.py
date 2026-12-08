from __future__ import annotations

import argparse
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from wuwa_dx12_launcher import cli
from wuwa_dx12_launcher.core.config import AppConfig
from wuwa_dx12_launcher.core.overtone_mode import OvertoneLauncher
from wuwa_dx12_launcher.core.paths import build_game_paths

ATLAS = (
    "[{when}][461][GameThread]LogTemp: Error: [ULGUITexturePackerSpriteData] "
    "未能正确找到AtlasTexture!, 请检查相关资产:"
    "/Game/Aki/UI/UIResources/Common/Atlas/SP_FrmBgA.SP_FrmBgA"
)
FATAL = (
    "[{when}][461][GameThread]LogWindows: Error: Unhandled Exception: "
    "EXCEPTION_ACCESS_VIOLATION reading address 0x0000000000000178"
)


def obfuscate(plain: bytes) -> bytes:
    return bytes(value ^ (0xEF if value & 1 else 0xA5) for value in plain)


def crash_log(start: str, atlas_at: str, fatal_at: str) -> bytes:
    text = "\n".join(
        [
            f"﻿Log file open, [{start}]",
            ATLAS.format(when=atlas_at),
            FATAL.format(when=fatal_at),
        ]
    )
    return obfuscate(text.encode("utf-8"))


class TierFallbackWatchTests(unittest.TestCase):
    def _launcher(self, tmp: str, payload: bytes) -> OvertoneLauncher:
        root = Path(tmp) / "Wuthering Waves Game"
        (root / "Client" / "Binaries" / "Win64").mkdir(parents=True)
        (root / "Wuthering Waves.exe").write_bytes(b"MZ")
        logs = root / "Client" / "Saved" / "Logs"
        logs.mkdir(parents=True)
        (logs / "Client.log").write_bytes(payload)
        return OvertoneLauncher(AppConfig(), build_game_paths(root))

    def _watch(self, launcher: OvertoneLauncher, attempt: int, plan: list) -> mock.Mock:
        process = mock.Mock()
        process.wait.return_value = 0
        with (
            mock.patch(
                "wuwa_dx12_launcher.core.overtone_mode.psutil.Process",
                return_value=process,
            ),
            mock.patch(
                "wuwa_dx12_launcher.core.launcher.LaunchService.is_game_running",
                return_value=(False, ""),
            ),
            mock.patch("wuwa_dx12_launcher.core.overtone_mode.time.sleep"),
            mock.patch.object(launcher, "launch") as launch,
        ):
            launcher._watch_tier_crash(
                pid=4321,
                extra_args="-novid",
                direct=None,
                on_status=None,
                started_at=time.monotonic(),
                attempt=attempt,
                plan=plan,
            )
        return launch

    def test_retries_with_the_next_tier(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            launcher = self._launcher(
                tmp,
                crash_log(
                    "2026.12.08-21.39.55",
                    "2026.12.08-21.40.28:335",
                    "2026.12.08-21.40.32:957",
                ),
            )
            launch = self._watch(launcher, 0, [("hd", True), ("sd", False)])
        launch.assert_called_once()
        kwargs = launch.call_args.kwargs
        self.assertEqual(kwargs["tier"], "hd")
        self.assertTrue(kwargs["follow_game"])
        self.assertEqual(kwargs["extra_args"], "-novid")
        self.assertEqual(kwargs["_fallback_attempt"], 1)

    def test_ignores_a_crash_long_after_startup(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            launcher = self._launcher(
                tmp,
                crash_log(
                    "2026.12.08-21.00.00",
                    "2026.12.08-21.40.28:335",
                    "2026.12.08-21.40.32:957",
                ),
            )
            launch = self._watch(launcher, 0, [("sd", False)])
        launch.assert_not_called()

    def test_ignores_other_crashes(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            launcher = self._launcher(
                tmp,
                obfuscate(
                    b"Log file open, [2026.12.08-21.39.55]\n"
                    b"ERROR: EXCEPTION_ACCESS_VIOLATION 0x178\n"
                ),
            )
            launch = self._watch(launcher, 0, [("sd", False)])
        launch.assert_not_called()

    def test_stops_when_the_plan_is_exhausted(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            launcher = self._launcher(
                tmp,
                crash_log(
                    "2026.12.08-21.39.55",
                    "2026.12.08-21.40.28:335",
                    "2026.12.08-21.40.32:957",
                ),
            )
            launch = self._watch(launcher, 2, [("hd", True), ("sd", False)])
        launch.assert_not_called()

    def test_schedule_respects_the_disable_switch(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            launcher = self._launcher(tmp, b"")
            launcher.config.overtone_tier_fallback = False
            with (
                mock.patch(
                    "wuwa_dx12_launcher.core.overtone_mode.threading.Thread"
                ) as thread,
                mock.patch.object(launcher, "launch") as launch,
            ):
                launcher._schedule_tier_fallback(
                    pid=4321,
                    extra_args="",
                    direct=None,
                    on_status=None,
                    started_at=time.monotonic(),
                    attempt=0,
                    plan=[("sd", False)],
                )
        thread.assert_not_called()
        launch.assert_not_called()


class CliTierOverrideTests(unittest.TestCase):
    def _app(self) -> SimpleNamespace:
        return SimpleNamespace(
            config=AppConfig(),
            dual_mode=SimpleNamespace(require_admin=True),
        )

    def _args(self, **overrides: object) -> argparse.Namespace:
        base: dict[str, object] = {
            "game_root": None,
            "wwmi_dir": None,
            "xxmi": None,
            "tier": None,
            "debug": False,
            "advanced": False,
            "no_admin": False,
        }
        base.update(overrides)
        return argparse.Namespace(**base)

    def test_explicit_tier_disables_follow_game(self) -> None:
        app = self._app()
        cli._apply_overrides(app, self._args(tier="uhd"))
        self.assertEqual(app.config.resource_tier, "uhd")
        self.assertTrue(app.config.resource_tier_user_set)
        self.assertFalse(app.config.overtone_follow_game_tier)

    def test_follow_flag_wins_over_tier(self) -> None:
        app = self._app()
        cli._apply_overrides(
            app, self._args(tier="uhd", follow_game_tier=True)
        )
        self.assertTrue(app.config.overtone_follow_game_tier)

    def test_no_tier_fallback(self) -> None:
        app = self._app()
        cli._apply_overrides(app, self._args(tier_fallback=False))
        self.assertFalse(app.config.overtone_tier_fallback)

    def test_help_renders_with_the_new_flags(self) -> None:
        # argparse 的 %-format 会在 --help 时展开；帮助文本里的 %APPDATA%
        # 必须写成 %%APPDATA%%，否则 print_help 直接抛 ValueError。
        text = cli.build_parser().format_help()
        self.assertIn("--follow-game-tier", text)
        self.assertIn("--no-tier-fallback", text)
        self.assertIn("%APPDATA%", text)


if __name__ == "__main__":
    unittest.main()

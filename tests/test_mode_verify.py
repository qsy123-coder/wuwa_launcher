from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path

from wuwa_dx12_launcher.core.mode_assets import (
    ModeAssetStore,
    ModeFile,
    ModePlan,
    remove_path,
)


class VerifyPlanTests(unittest.TestCase):
    def test_volatile_file_hash_mismatch_is_ignored(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp)
            target = base / "Engine.ini"
            source = base / "baseline.ini"
            target.write_text("game rewrote this", encoding="utf-8")
            source.write_text("baseline", encoding="utf-8")
            plan = ModePlan(
                mode="dx11",
                files=[
                    ModeFile(
                        action="install",
                        target=target,
                        source=source,
                        sha256="0" * 64,
                        volatile=True,
                    )
                ],
            )
            self.assertEqual(ModeAssetStore.verify_plan(plan), [])

    def test_volatile_file_must_still_exist(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp)
            plan = ModePlan(
                mode="dx11",
                files=[
                    ModeFile(
                        action="install",
                        target=base / "Engine.ini",
                        volatile=True,
                    )
                ],
            )
            problems = ModeAssetStore.verify_plan(plan)
            self.assertEqual(len(problems), 1)
            self.assertIn("缺失", problems[0])

    @unittest.skipUnless(os.name == "nt", "WinError 32 sharing violations are Windows-specific")
    def test_locked_runtime_log_does_not_block_install(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp)
            log = base / "wwmi_dx12_addon.log"
            log.write_text("addon output", encoding="utf-8")
            dxgi = base / "dxgi.dll"
            dxgi.write_bytes(b"reshade proxy")
            plan = ModePlan(
                mode="dx11",
                files=[
                    ModeFile(action="remove", target=log),
                    ModeFile(action="remove", target=dxgi),
                ],
            )
            handle = open(log, "rb")  # no FILE_SHARE_DELETE, like the game
            try:
                ModeAssetStore.install_plan(plan)  # must not raise
                self.assertTrue(log.exists())
                self.assertFalse(dxgi.exists())
            finally:
                handle.close()
            self.assertEqual(ModeAssetStore.verify_plan(plan), [])
            self.assertTrue(remove_path(log))
            self.assertFalse(log.exists())

    def test_locked_log_verify_ignores_leftover(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            log = Path(temp) / "ReShade.log"
            log.write_text("x", encoding="utf-8")
            plan = ModePlan(
                mode="dx11", files=[ModeFile(action="remove", target=log)]
            )
            self.assertEqual(ModeAssetStore.verify_plan(plan), [])

    def test_regular_file_hash_mismatch_is_still_reported(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp)
            target = base / "dxgi.dll"
            source = base / "baseline.dll"
            target.write_bytes(b"changed")
            source.write_bytes(b"baseline")
            plan = ModePlan(
                mode="dx11",
                files=[
                    ModeFile(
                        action="install",
                        target=target,
                        source=source,
                        sha256="0" * 64,
                    )
                ],
            )
            problems = ModeAssetStore.verify_plan(plan)
            self.assertEqual(len(problems), 1)
            self.assertIn("哈希不一致", problems[0])


if __name__ == "__main__":
    unittest.main()

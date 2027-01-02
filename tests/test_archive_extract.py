from __future__ import annotations

import struct
import subprocess
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

from wuwa_dx12_launcher.core import archive_extract as ae
from wuwa_dx12_launcher.core.mod_installer import install_dropped


def make_pe_with_overlay(overlay: bytes) -> bytes:
    """Minimal valid PE header + section table followed by *overlay* bytes."""
    pe_offset = 0x80
    optional_size = 0xE0
    section_table = pe_offset + 24 + optional_size
    raw_size = 0x200
    raw_pointer = 0x400
    size = max(raw_pointer + raw_size, section_table + 40)
    data = bytearray(size)
    data[0:2] = b"MZ"
    struct.pack_into("<i", data, 0x3C, pe_offset)
    data[pe_offset : pe_offset + 4] = b"PE\0\0"
    struct.pack_into("<H", data, pe_offset + 6, 1)  # NumberOfSections
    struct.pack_into("<H", data, pe_offset + 20, optional_size)
    entry = section_table
    struct.pack_into("<I", data, entry + 16, raw_size)  # SizeOfRawData
    struct.pack_into("<I", data, entry + 20, raw_pointer)  # PointerToRawData
    # Concrete section range ends at 0x600 = overlay start.
    data[raw_pointer : raw_pointer + raw_size] = b"\x00" * raw_size
    return bytes(data[: raw_pointer + raw_size]) + overlay


class SfxDetectorTests(unittest.TestCase):
    def test_detects_zip_and_7z_overlays(self) -> None:
        cases = [
            (b"PK\x03\x04" + b"x" * 32, "zip", 0x600),
            (b"\x37\x7a\xbc\xaf\x27\x1c" + b"x" * 32, "7z", 0x600),
            (b"\x52\x61\x72\x21\x1a\x07\x01\x00" + b"x" * 32, "rar5", 0x600),
            (b"\x52\x61\x72\x21\x1a\x07\x00" + b"x" * 32, "rar4", 0x600),
        ]
        for overlay, kind, offset in cases:
            with tempfile.TemporaryDirectory() as tmp:
                path = Path(tmp) / "Pack.exe"
                path.write_bytes(make_pe_with_overlay(overlay))
                self.assertEqual(ae.detect_sfx_payload(path), (kind, offset))

    def test_plain_pe_returns_none(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "Normal.exe"
            path.write_bytes(make_pe_with_overlay(b""))
            self.assertIsNone(ae.detect_sfx_payload(path))
            path.write_bytes(b"MZ" + b"\x00" * 100)
            self.assertIsNone(ae.detect_sfx_payload(path))
            self.assertIsNone(ae.detect_sfx_payload(Path(tmp) / "missing.exe"))


class ClassifierTests(unittest.TestCase):
    def test_success_exit_codes(self) -> None:
        self.assertIsNone(ae.classify_7z_failure(0, "", ""))
        self.assertIsNone(ae.classify_7z_failure(1, "warning", ""))

    def test_wrong_password(self) -> None:
        reason = ae.classify_7z_failure(
            2, "Cannot open encrypted archive. Wrong password?", ""
        )
        self.assertIs(reason, ae.ArchiveFailureReason.WRONG_PASSWORD)
        self.assertIs(
            ae.classify_7z_failure(2, "", "ERROR: Wrong password : Mod\\mod.ini"),
            ae.ArchiveFailureReason.WRONG_PASSWORD,
        )
        self.assertIs(
            ae.classify_7z_failure(2, "Wrong password?", "", password_supplied=False),
            ae.ArchiveFailureReason.CORRUPT,
        )

    def test_not_archive_and_disk_full_and_corrupt(self) -> None:
        self.assertIs(
            ae.classify_7z_failure(2, "ERROR: Cannot open the file as archive", ""),
            ae.ArchiveFailureReason.NOT_AN_ARCHIVE,
        )
        self.assertIs(
            ae.classify_7z_failure(
                2, "ERROR: Cannot set length for output file", ""
            ),
            ae.ArchiveFailureReason.DISK_FULL,
        )
        self.assertIs(
            ae.classify_7z_failure(2, "", "", free_bytes=1024),
            ae.ArchiveFailureReason.DISK_FULL,
        )
        self.assertIs(
            ae.classify_7z_failure(2, "data error", ""),
            ae.ArchiveFailureReason.CORRUPT,
        )
        self.assertIs(
            ae.classify_7z_failure(7, "bad command", ""),
            ae.ArchiveFailureReason.TOOL_FAILED,
        )


class RedactionTests(unittest.TestCase):
    def test_command_and_messages_never_expose_password(self) -> None:
        rendered = ae.redact_command(
            ["7z.exe", "x", "Pack.exe", f"-p{ae.ARCHIVE_PASSWORD}", "-y"]
        )
        self.assertIn("-p***", rendered)
        self.assertNotIn(ae.ARCHIVE_PASSWORD, rendered)
        self.assertEqual(ae.ARCHIVE_PASSWORD, "x77syq")


class ExtractFlowTests(unittest.TestCase):
    def test_seven_zip_invocation_is_noninteractive_and_uses_builtin_password(
        self,
    ) -> None:
        captured = {}
        logged = []

        class Result:
            returncode = 0
            stdout = b"Everything is Ok"
            stderr = b""

        def fake_run(args, **kwargs):
            captured["args"] = args
            captured["kwargs"] = kwargs
            out = Path(next(a[2:] for a in args if a.startswith("-o")))
            out.mkdir(parents=True, exist_ok=True)
            (out / "Mod").mkdir(exist_ok=True)
            (out / "Mod" / "mod.ini").write_text("[TextureOverride]\n", encoding="utf-8")
            return Result()

        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            exe = base / "Pack.exe"
            exe.write_bytes(make_pe_with_overlay(b"\x37\x7a\xbc\xaf\x27\x1c" + b"x" * 32))
            dest = base / "out"
            with patch.object(ae, "find_7z", return_value=Path("7z.exe")), patch.object(
                ae.subprocess, "run", side_effect=fake_run
            ), patch.object(ae.startup_log, "log", side_effect=logged.append):
                ae.extract_archive(exe, dest)
            self.assertTrue((dest / "Mod" / "mod.ini").is_file())
            args = captured["args"]
            self.assertEqual(args[1:3], ["x", str(exe)])
            self.assertIn("-y", args)
            self.assertIn("-sccUTF-8", args)
            self.assertIn(f"-p{ae.ARCHIVE_PASSWORD}", args)
            self.assertIn(f"-o{dest}", args)
            self.assertIs(captured["kwargs"]["stdin"], subprocess.DEVNULL)
            self.assertEqual(captured["kwargs"]["timeout"], 600)
            self.assertNotIn(ae.ARCHIVE_PASSWORD, "\n".join(logged))

    def test_wrong_password_reports_typed_error_without_password(self) -> None:
        class Result:
            returncode = 2
            stdout = b""
            stderr = b"ERROR: Cannot open encrypted archive. Wrong password?"

        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            exe = base / "Locked.exe"
            exe.write_bytes(make_pe_with_overlay(b"\x37\x7a\xbc\xaf\x27\x1c" + b"x" * 32))
            with patch.object(ae, "find_7z", return_value=Path("7z.exe")), patch.object(
                ae.subprocess, "run", return_value=Result()
            ), patch.object(ae.startup_log, "log"):
                with self.assertRaises(ae.ArchiveExtractionError) as ctx:
                    ae.extract_archive(exe, base / "out")
            self.assertIs(ctx.exception.reason, ae.ArchiveFailureReason.WRONG_PASSWORD)
            self.assertNotIn(ae.ARCHIVE_PASSWORD, str(ctx.exception))

    def test_timeout_is_tool_failure_and_does_not_hang(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            exe = base / "Slow.exe"
            exe.write_bytes(make_pe_with_overlay(b"\x37\x7a\xbc\xaf\x27\x1c" + b"x" * 32))
            with patch.object(ae, "find_7z", return_value=Path("7z.exe")), patch.object(
                ae.subprocess,
                "run",
                side_effect=subprocess.TimeoutExpired("7z", 600),
            ), patch.object(ae.startup_log, "log"):
                with self.assertRaises(ae.ArchiveExtractionError) as ctx:
                    ae.extract_archive(exe, base / "out")
            self.assertIs(ctx.exception.reason, ae.ArchiveFailureReason.TOOL_FAILED)

    def test_plain_pe_exe_is_rejected_without_running_7z(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            exe = base / "Ordinary.exe"
            exe.write_bytes(make_pe_with_overlay(b""))
            with patch.object(ae, "_run_7z") as runner:
                with self.assertRaises(ae.ArchiveExtractionError) as ctx:
                    ae.extract_archive(exe, base / "out")
            self.assertIs(ctx.exception.reason, ae.ArchiveFailureReason.NOT_AN_ARCHIVE)
            runner.assert_not_called()

    def test_zip_with_builtin_password_works(self) -> None:
        # Plain zip still works through the Python fast path.
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            archive = base / "ZipPack.zip"
            with zipfile.ZipFile(archive, "w") as zf:
                zf.writestr("Inner/mod.ini", b"[TextureOverride]\n")
            dest = base / "out"
            ae.extract_archive(archive, dest)
            self.assertTrue((dest / "Inner" / "mod.ini").is_file())

    def test_work_dir_is_cleaned_by_mod_installer(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            library = base / "Mods"
            library.mkdir()
            archive = base / "Pack.zip"
            with zipfile.ZipFile(archive, "w") as zf:
                zf.writestr("Pack/Inner/mod.ini", b"[TextureOverride]\n")
            created: list[Path] = []

            def fake_create(lib):
                path = base / "work-1"
                path.mkdir()
                created.append(path)
                return path

            with patch(
                "wuwa_dx12_launcher.core.mod_installer.create_work_dir",
                side_effect=fake_create,
            ):
                report = install_dropped([archive], library)
            self.assertEqual(report.errors, [])
            self.assertEqual(report.installed, ["Pack"])
            self.assertTrue((library / "Pack" / "mod.ini").is_file())
            self.assertEqual(len(created), 1)
            self.assertFalse(created[0].exists())


class WrapperAndJasmPackageTests(unittest.TestCase):
    def test_single_child_wrapper_is_collapsed(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            library = base / "Mods"
            library.mkdir()
            archive = base / "Wrapper.zip"
            with zipfile.ZipFile(archive, "w") as zf:
                zf.writestr("Outer/Inner/mod.ini", b"[TextureOverride]\n")
            report = install_dropped([archive], library)
            self.assertEqual(report.installed, ["Outer"])
            self.assertTrue((library / "Outer" / "mod.ini").is_file())

    def test_jasm_package_keeps_variants_under_one_mod(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            library = base / "Mods"
            library.mkdir()
            archive = base / "Heart.zip"
            with zipfile.ZipFile(archive, "w") as zf:
                zf.writestr("Heart/.JASM_ModConfig.json", b"{}")
                zf.writestr("Heart/Alter/mod.ini", b"[TextureOverride]\n")
                zf.writestr("Heart/default/mod.ini", b"[TextureOverride]\n")
            report = install_dropped([archive], library)
            self.assertEqual(report.installed, ["Heart"])
            self.assertTrue((library / "Heart" / "Alter" / "mod.ini").is_file())
            self.assertTrue((library / "Heart" / "default" / "mod.ini").is_file())

    def test_app_uses_lightweight_mods_root_before_starting_timbre(self) -> None:
        from types import SimpleNamespace

        from wuwa_dx12_launcher.app import Application
        from wuwa_dx12_launcher.core.config import AppPaths

        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            library = base / "library"
            library.mkdir()
            archive = base / "Drop.zip"
            with zipfile.ZipFile(archive, "w") as zf:
                zf.writestr("DropMod/mod.ini", b"[TextureOverride]\n")
            calls: list[str] = []
            service = SimpleNamespace(
                game_config=lambda: {"mods_root": str(library)},
                prepare_library=lambda **kw: (
                    service.rescan(), service.describe_library(), service.rescan()
                ),
                rescan=lambda: calls.append("rescan") or {},
                describe_library=lambda: calls.append("describe") or {},
            )

            def native_service():
                calls.append("service")
                return service

            app = Application.__new__(Application)
            app.config = SimpleNamespace(wwmi_dir=str(base / "wwmi"))
            app.paths = AppPaths(base=base / "data")
            app.dual_mode = SimpleNamespace(
                native_mods_root=lambda: library,
                native_mod_service=native_service,
            )
            report = app.install_dropped_mods([archive])
            self.assertEqual(report.errors, [])
            self.assertEqual(report.installed, ["DropMod"])
            self.assertEqual(calls, ["service", "rescan", "describe", "rescan"])


if __name__ == "__main__":
    unittest.main()

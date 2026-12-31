from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest import mock

from wuwa_dx12_launcher.core import dlss5_overtone
from wuwa_dx12_launcher.core.config import AppConfig
from wuwa_dx12_launcher.core.dlss5_overtone import select_bundle
from wuwa_dx12_launcher.core.mode_assets import ModeAssetStore
from wuwa_dx12_launcher.core.paths import build_game_paths
from wuwa_dx12_launcher.core.reshade_filters import CHAIN_PROXY_NAME

DLSS5_NAMES = (
    "dlss5-nr.addon64",
    "dlss5-nr.build.json",
    "nvngx_dlssnr_20-30-40.dll",
    "nvngx_dlssnr_50.dll",
    "renodx-mfgunlock.addon64",
)


def make_dlss5_payload(base: Path) -> Path:
    root = base / "payload"
    directory = root / "dlss5-nr"
    directory.mkdir(parents=True)
    for name in DLSS5_NAMES:
        if name.endswith(".json"):
            (directory / name).write_text(
                '{"build_name": "v15.6.67"}', encoding="utf-8"
            )
        else:
            (directory / name).write_bytes(name.encode("ascii"))
    return root


class Dlss5SelectionTests(unittest.TestCase):
    def _select(self, base: Path, generation: str | None, **kwargs):
        payload = make_dlss5_payload(base)
        with mock.patch.object(
            dlss5_overtone, "nvidia_generation", return_value=generation
        ):
            return select_bundle(payload, **kwargs)

    def test_50_uses_its_runtime_without_mfg(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            bundle = self._select(Path(tmp), "50")
            self.assertTrue(bundle.active)
            self.assertEqual(bundle.generation, "50")
            self.assertEqual(bundle.runtime.name, "nvngx_dlssnr_50.dll")
            self.assertIsNone(bundle.mfg)
            self.assertEqual(bundle.version, "v15.6.67")

    def test_20_30_and_40_use_shared_runtime_and_mfg(self) -> None:
        for generation in ("20-30", "40"):
            with tempfile.TemporaryDirectory() as tmp:
                bundle = self._select(Path(tmp), generation)
                self.assertTrue(bundle.active)
                self.assertEqual(bundle.generation, "20-30-40")
                self.assertEqual(
                    bundle.runtime.name, "nvngx_dlssnr_20-30-40.dll"
                )
                self.assertIsNotNone(bundle.mfg)
                self.assertEqual(bundle.mfg.name, "renodx-mfgunlock.addon64")

    def test_mfg_can_be_disabled(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            bundle = self._select(Path(tmp), "40", mfg_unlock=False)
            self.assertTrue(bundle.active)
            self.assertIsNone(bundle.mfg)

    def test_unknown_gpu_or_off_is_inactive(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            bundle = self._select(Path(tmp), None)
            self.assertFalse(bundle.active)
            self.assertEqual(bundle.reason, "unknown_gpu")
        with tempfile.TemporaryDirectory() as tmp:
            payload = make_dlss5_payload(Path(tmp))
            bundle = select_bundle(payload, generation="off")
            self.assertFalse(bundle.active)
            self.assertEqual(bundle.reason, "disabled")
        with tempfile.TemporaryDirectory() as tmp:
            payload = make_dlss5_payload(Path(tmp))
            bundle = select_bundle(payload, enabled=False)
            self.assertFalse(bundle.active)

    def test_missing_payload_is_inactive(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            bundle = select_bundle(Path(tmp) / "payload")
            self.assertFalse(bundle.active)
            self.assertEqual(bundle.reason, "payload_missing")


class OvertoneExtrasPlanTests(unittest.TestCase):
    def _store(
        self,
        base: Path,
        *,
        generation: str = "20-30-40",
        enabled: bool = True,
        mfg: bool = True,
    ) -> tuple[ModeAssetStore, Path]:
        game_root = base / "Wuthering Waves Game"
        win64 = game_root / "Client" / "Binaries" / "Win64"
        win64.mkdir(parents=True)
        wwmi = base / "XXMI" / "WWMI"
        wwmi.mkdir(parents=True)
        payload = make_dlss5_payload(base)
        chain = base / "modes" / "dx12" / "dxgi.dll"
        chain.parent.mkdir(parents=True)
        chain.write_bytes(b"MZ-reshade")
        store = ModeAssetStore(
            base / "data",
            build_game_paths(game_root),
            wwmi,
            require_legacy_proxy=False,
            reshade_chain_source=chain,
            payload_root=payload,
            overtone_dlss5_enabled=enabled,
            overtone_dlss5_generation=generation,
            overtone_mfg_unlock=mfg,
        )
        store.dx12.mkdir(parents=True, exist_ok=True)
        return store, win64

    def test_plan_installs_chain_reshade_runtime_and_mfg(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            store, _ = self._store(Path(tmp))
            with mock.patch(
                "wuwa_dx12_launcher.core.mode_assets.is_reshade_proxy",
                return_value=True,
            ):
                plan = store._overtone_extras_plan()
            installs = {
                item.target.name: item.source
                for item in plan.files
                if item.action == "install"
            }
            for name in (
                CHAIN_PROXY_NAME,
                "ReShade.ini",
                "dlss5-nr.addon64",
                "dlss5-nr.build.json",
                "nvngx_dlssnr.dll",
                "renodx-mfgunlock.addon64",
            ):
                self.assertIn(name, installs, name)
            self.assertEqual(
                installs["nvngx_dlssnr.dll"].name,
                "nvngx_dlssnr_20-30-40.dll",
            )
            removes = {
                item.target.name
                for item in plan.files
                if item.action == "remove"
            }
            self.assertIn("d3d12.reshade.dll", removes)
            self.assertIn("renodx-dlss5.addon64", removes)

    def test_ensure_copies_files_and_preserves_reshade_ini(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            store, win64 = self._store(Path(tmp))
            with mock.patch(
                "wuwa_dx12_launcher.core.mode_assets.is_reshade_proxy",
                return_value=True,
            ):
                changed = store.ensure_overtone_extras()
                self.assertIn("dlss5-nr.addon64", changed)
                self.assertTrue((win64 / CHAIN_PROXY_NAME).is_file())
                self.assertEqual(
                    (win64 / "nvngx_dlssnr.dll").read_bytes(),
                    b"nvngx_dlssnr_20-30-40.dll",
                )
                self.assertTrue((win64 / "renodx-mfgunlock.addon64").is_file())
                ini = win64 / "ReShade.ini"
                ini.write_text(
                    "[GENERAL]\n[ADDON]\nAddonPath=.\nLoadFromDllMain=renodx-mfgunlock.addon64\n",
                    encoding="utf-8",
                )
                second = store.ensure_overtone_extras()
            self.assertEqual(second, [])
            self.assertIn("LoadFromDllMain", ini.read_text(encoding="utf-8"))

    def test_rtx50_removes_stale_mfg(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            store, win64 = self._store(
                Path(tmp), generation="50", mfg=False
            )
            (win64 / "renodx-mfgunlock.addon64").write_bytes(b"stale")
            with mock.patch(
                "wuwa_dx12_launcher.core.mode_assets.is_reshade_proxy",
                return_value=True,
            ):
                store.ensure_overtone_extras()
            self.assertFalse((win64 / "renodx-mfgunlock.addon64").exists())
            self.assertEqual(
                (win64 / "nvngx_dlssnr.dll").read_bytes(),
                b"nvngx_dlssnr_50.dll",
            )

    def test_disabled_removes_chain_and_dlss5(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            store, win64 = self._store(Path(tmp), enabled=False)
            (win64 / CHAIN_PROXY_NAME).write_bytes(b"old")
            (win64 / "dlss5-nr.addon64").write_bytes(b"old")
            (win64 / "nvngx_dlssnr.dll").write_bytes(b"old")
            with mock.patch(
                "wuwa_dx12_launcher.core.mode_assets.is_reshade_proxy",
                return_value=True,
            ):
                store.ensure_overtone_extras()
            self.assertFalse((win64 / CHAIN_PROXY_NAME).exists())
            self.assertFalse((win64 / "dlss5-nr.addon64").exists())
            self.assertFalse((win64 / "nvngx_dlssnr.dll").exists())

    def test_new_d3d12_runtime_temporarily_disables_reshade_chain(self) -> None:
        from wuwa_dx12_launcher.core.reshade_filters import (
            D3D12_CHAIN_PROXY_NAME,
            overtone_chain_proxy_name,
        )

        with tempfile.TemporaryDirectory() as tmp:
            store, win64 = self._store(Path(tmp))
            # Overtone 26.1231 deploys its full runtime as d3d12.dll.
            (win64 / "d3d12.dll").write_bytes(
                b"MZ" + b"\x00" * 128 + b"by overtone" + b"overtone.log"
            )
            (win64 / "d3d12.reshade.dll").write_bytes(b"deployed-chain")
            (win64 / "dxgi.reshade.dll").write_bytes(b"stale-old-chain")
            (win64 / "dlss5-nr.addon64").write_bytes(b"addon")
            (win64 / "nvngx_dlssnr.dll").write_bytes(b"runtime")
            (win64 / "renodx-mfgunlock.addon64").write_bytes(b"mfg")
            self.assertEqual(
                overtone_chain_proxy_name(win64), D3D12_CHAIN_PROXY_NAME
            )
            with mock.patch(
                "wuwa_dx12_launcher.core.mode_assets.is_reshade_proxy",
                return_value=True,
            ):
                plan = store._overtone_extras_plan()
                installs = {
                    item.target.name
                    for item in plan.files
                    if item.action == "install"
                }
                removes = {
                    item.target.name
                    for item in plan.files
                    if item.action == "remove"
                }
                self.assertNotIn(D3D12_CHAIN_PROXY_NAME, installs)
                self.assertNotIn("dlss5-nr.addon64", installs)
                self.assertIn(D3D12_CHAIN_PROXY_NAME, removes)
                self.assertIn("dxgi.reshade.dll", removes)
                self.assertIn("dlss5-nr.addon64", removes)
                changed = store.ensure_overtone_extras()
            self.assertIn("-d3d12.reshade.dll", changed)
            self.assertFalse((win64 / D3D12_CHAIN_PROXY_NAME).exists())
            self.assertFalse((win64 / "dxgi.reshade.dll").exists())
            self.assertFalse((win64 / "dlss5-nr.addon64").exists())
            self.assertFalse((win64 / "nvngx_dlssnr.dll").exists())
            self.assertFalse((win64 / "renodx-mfgunlock.addon64").exists())

    def test_old_dxgi_host_keeps_dxgi_reshade_chain(self) -> None:
        from wuwa_dx12_launcher.core.reshade_filters import (
            CHAIN_PROXY_NAME,
            D3D12_CHAIN_PROXY_NAME,
            overtone_chain_proxy_name,
        )

        with tempfile.TemporaryDirectory() as tmp:
            store, win64 = self._store(Path(tmp))
            (win64 / "dxgi.dll").write_bytes(
                b"MZ" + b"\x00" * 128 + b"by overtone" + b"overtone.log"
            )
            (win64 / "d3d12.reshade.dll").write_bytes(b"stale-new-chain")
            self.assertEqual(
                overtone_chain_proxy_name(win64), CHAIN_PROXY_NAME
            )
            with mock.patch(
                "wuwa_dx12_launcher.core.mode_assets.is_reshade_proxy",
                return_value=True,
            ):
                store.ensure_overtone_extras()
            self.assertTrue((win64 / CHAIN_PROXY_NAME).is_file())
            self.assertFalse((win64 / D3D12_CHAIN_PROXY_NAME).exists())

    def test_dx11_and_dx12_plans_remove_overtone_dlss5(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            store, _ = self._store(Path(tmp))
            dx11 = store.dx11_plan()
            dx11_removes = {
                item.target.name
                for item in dx11.files
                if item.action == "remove"
            }
            for name in (
                "dlss5-nr.addon64",
                "nvngx_dlssnr.dll",
                "renodx-mfgunlock.addon64",
                CHAIN_PROXY_NAME,
            ):
                self.assertIn(name, dx11_removes, name)
            for name in ("dxgi.dll", "ReShade.ini", "wwmi_dx12.addon64", "wwmi_dx12.ini"):
                (store.dx12 / name).write_bytes(b"asset")
            (store.dx12 / "wwmi_dx12").mkdir()
            dx12 = store.dx12_plan()
            dx12_removes = {
                item.target.name
                for item in dx12.files
                if item.action == "remove"
            }
            for name in (
                "dlss5-nr.addon64",
                "nvngx_dlssnr.dll",
                "renodx-mfgunlock.addon64",
                CHAIN_PROXY_NAME,
                "d3d12.reshade.dll",
            ):
                self.assertIn(name, dx12_removes, name)


class OvertoneDlss5WiringTests(unittest.TestCase):
    def test_launcher_ensure_delegates_and_swallows_errors(self) -> None:
        from wuwa_dx12_launcher.core.errors import AppError
        from wuwa_dx12_launcher.core.overtone_mode import OvertoneLauncher

        store = mock.MagicMock()
        store.ensure_overtone_extras.return_value = ["dlss5-nr.addon64"]
        launcher = OvertoneLauncher(
            AppConfig(), mock.MagicMock(), asset_store=store
        )
        self.assertEqual(launcher._ensure_dlss5_extras(), ["dlss5-nr.addon64"])
        store.ensure_overtone_extras.side_effect = AppError(
            "E010", "链代理缺失"
        )
        self.assertEqual(launcher._ensure_dlss5_extras(), [])

    def test_native_switch_ensures_overtone_extras(self) -> None:
        from wuwa_dx12_launcher.core.config import AppPaths
        from wuwa_dx12_launcher.core.mode_assets import ModePlan
        from wuwa_dx12_launcher.core.mode_switcher import ModeSwitcher

        class FakeOvertone:
            def native_enabled(self):
                return True

            def native_deploy(self, on_status=None):
                return [{"id": "native", "label": "ok", "did": "Wrote"}]

            def launch(self, tier, extra_args="", on_status=None, **kwargs):
                return {"mode": "overtone"}

        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            config = AppConfig(mode="dx11", game_root=str(base), wwmi_dir=str(base))
            paths = AppPaths(base=base / "data")
            paths.ensure()
            store = mock.MagicMock()
            store.detect_mode.return_value = "dx11"
            store.all_switch_targets.return_value = []
            store.verify_plan.return_value = []
            backup = mock.MagicMock()
            backup.create.return_value = base / "backup"
            guard = mock.MagicMock()
            guard.stop.return_value = []
            switcher = ModeSwitcher(
                config,
                paths,
                store,
                backup,
                guard,
                mock.MagicMock(),
                mock.MagicMock(),
                overtone_launcher=FakeOvertone(),
                require_admin=False,
            )
            with mock.patch(
                "wuwa_dx12_launcher.core.mode_switcher.is_admin",
                return_value=True,
            ):
                switcher.switch("overtone", launch=False)
            store.ensure_overtone_extras.assert_called_once()


class DlssHotkeyTests(unittest.TestCase):
    def test_seed_uses_home(self) -> None:
        from wuwa_dx12_launcher.core.mode_assets import (
            DLSS_PANEL_HOTKEY,
            OVERTONE_RESHADE_INI,
        )

        self.assertEqual(DLSS_PANEL_HOTKEY, "36,0,0,0")
        self.assertIn("KeyOverlay=36,0,0,0", OVERTONE_RESHADE_INI)
        self.assertNotIn("KeyOverlay=45,0,0,0", OVERTONE_RESHADE_INI)

    def test_apply_rewrites_key_overlay_only(self) -> None:
        from wuwa_dx12_launcher.core.dlss_hotkey import apply_dlss_hotkey

        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            stock = base / "stock.ini"
            stock.write_text(
                "[INPUT]\nKeyScreenshot=44,0,0,0\nKeyOverlay=45,0,0,0\n",
                encoding="utf-8",
            )
            self.assertTrue(apply_dlss_hotkey(stock, "36,0,0,0"))
            text = stock.read_text(encoding="utf-8")
            self.assertIn("KeyOverlay=36,0,0,0", text)
            self.assertIn("KeyScreenshot=44,0,0,0", text)
            self.assertFalse(apply_dlss_hotkey(stock, "36,0,0,0"))
            self.assertTrue(apply_dlss_hotkey(stock, "120,0,0,0"))
            self.assertIn("KeyOverlay=120,0,0,0", stock.read_text(encoding="utf-8"))

    def test_store_and_config_support_custom_hotkey(self) -> None:
        from wuwa_dx12_launcher.core import dlss_hotkey
        from wuwa_dx12_launcher.core.mode_assets import ModeAssetStore

        self.assertEqual(dlss_hotkey.normalize_hotkey("120,0,0,0"), "120,0,0,0")
        self.assertEqual(dlss_hotkey.normalize_hotkey("bad"), "36,0,0,0")
        self.assertEqual(dlss_hotkey.hotkey_code_from_label("F9"), "120,0,0,0")
        config = AppConfig.from_dict({"overtone_dlss_hotkey": "121,0,0,0"})
        self.assertEqual(config.overtone_dlss_hotkey, "121,0,0,0")
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            game_root = base / "game"
            win64 = game_root / "Client" / "Binaries" / "Win64"
            win64.mkdir(parents=True)
            (base / "wwmi").mkdir()
            store = ModeAssetStore(
                base / "data",
                build_game_paths(game_root),
                base / "wwmi",
                require_legacy_proxy=False,
                overtone_dlss_hotkey="121,0,0,0",
            )
            ini = store._overtone_reshade_ini()
            self.assertIn("KeyOverlay=121,0,0,0", ini.read_text(encoding="utf-8"))


class DlssHotkeyDisplayTests(unittest.TestCase):
    def test_describe_and_read_key_overlay(self) -> None:
        from wuwa_dx12_launcher.core.dlss_hotkey import (
            describe_hotkey,
            read_dlss_hotkey,
            read_dlss_hotkey_label,
        )

        self.assertEqual(describe_hotkey("36,0,0,0"), "Home")
        self.assertEqual(describe_hotkey("45,0,0,0"), "Insert")
        self.assertEqual(describe_hotkey("120,0,0,0"), "F9")
        self.assertEqual(describe_hotkey("36,1,0,0"), "Ctrl + Home")
        with tempfile.TemporaryDirectory() as tmp:
            ini = Path(tmp) / "ReShade.ini"
            ini.write_text(
                "[INPUT]\nKeyOverlay=121,0,0,0\n", encoding="utf-8"
            )
            self.assertEqual(read_dlss_hotkey(ini), "121,0,0,0")
            self.assertEqual(read_dlss_hotkey_label(ini), "F10")
            missing = Path(tmp) / "missing.ini"
            self.assertEqual(read_dlss_hotkey(missing), "36,0,0,0")
            self.assertEqual(read_dlss_hotkey_label(missing), "Home")


class OvertoneOverlayKeyTests(unittest.TestCase):
    def test_read_and_set_overlay_key(self) -> None:
        from wuwa_dx12_launcher.core.overtone_mode import (
            normalize_overtone_overlay,
            overtone_overlay_label,
            read_overtone_overlay_key,
            set_overtone_overlay_key,
        )

        with tempfile.TemporaryDirectory() as tmp:
            ini = Path(tmp) / "settings.ini"
            self.assertEqual(read_overtone_overlay_key(ini), "Home")
            self.assertTrue(set_overtone_overlay_key("F9", ini))
            text = ini.read_text(encoding="utf-8")
            self.assertIn("[Runtime.wuwa]", text)
            self.assertIn("OverlayKey=F9", text)
            self.assertEqual(read_overtone_overlay_key(ini), "F9")
            self.assertEqual(overtone_overlay_label("F9"), "F9")
            self.assertFalse(set_overtone_overlay_key("F9", ini))

            ini.write_text(
                "[Overtone]\nSettings=3\n\n[Runtime.wuwa]\n"
                "HideUid=0\nOverlayKey=Ctrl+Home\n",
                encoding="utf-8",
            )
            self.assertEqual(read_overtone_overlay_key(ini), "Ctrl+Home")
            self.assertEqual(
                overtone_overlay_label("Ctrl+Home"), "Ctrl + Home"
            )
            self.assertTrue(set_overtone_overlay_key("Insert", ini))
            updated = ini.read_text(encoding="utf-8")
            self.assertIn("HideUid=0", updated)
            self.assertIn("OverlayKey=Insert", updated)
            self.assertEqual(normalize_overtone_overlay("bad"), "Home")
            self.assertEqual(normalize_overtone_overlay("f8"), "F8")


class OvertoneDlss5ConfigTests(unittest.TestCase):
    def test_defaults_and_invalid_generation(self) -> None:
        config = AppConfig()
        self.assertTrue(config.overtone_dlss5_enabled)
        self.assertEqual(config.overtone_dlss5_generation, "auto")
        self.assertTrue(config.overtone_mfg_unlock)
        loaded = AppConfig.from_dict({"overtone_dlss5_generation": "bogus"})
        self.assertEqual(loaded.overtone_dlss5_generation, "auto")


if __name__ == "__main__":
    unittest.main()

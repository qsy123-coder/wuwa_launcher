from __future__ import annotations

import shutil
import tempfile
import unittest
from pathlib import Path

from wuwa_dx12_launcher.core.overtone_vault import (
    has_description,
    prune_vault,
    restore_description,
    save_description,
    vault_key,
    vault_path,
)


def make_mod(root: Path, relative: str = "character/lily/NewMod") -> Path:
    mod = root / relative
    mod.mkdir(parents=True)
    (mod / "mod.ini").write_text("[TextureOverrideX]\n", encoding="utf-8")
    (mod / "overtone.mod.toml").write_text(
        'format = 43\nid = "abc"\nname = "NewMod"\nobject = "lily"\n',
        encoding="utf-8",
    )
    meta = mod / ".overtone"
    meta.mkdir()
    (meta / "state.toml").write_text("serial = 1\n", encoding="utf-8")
    return mod


class VaultTests(unittest.TestCase):
    def test_save_then_restore_after_jasm_wipes_metadata(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            cache = base / "cache"
            mod = make_mod(base / "Mods")
            relative = "character/lily/NewMod"
            self.assertFalse(has_description(cache, relative))

            self.assertTrue(save_description(cache, mod, relative))
            self.assertTrue(has_description(cache, relative))
            self.assertTrue(
                (vault_path(cache, relative) / "overtone.mod.toml").is_file()
            )

            (mod / "overtone.mod.toml").unlink()
            shutil.rmtree(mod / ".overtone")

            self.assertTrue(restore_description(cache, mod, relative))
            self.assertTrue((mod / "overtone.mod.toml").is_file())
            self.assertTrue((mod / ".overtone" / "state.toml").is_file())

    def test_disabled_toggle_keeps_the_same_vault_key(self) -> None:
        self.assertEqual(
            vault_key("character/lily/DISABLED_NewMod"),
            vault_key("character/lily/NewMod"),
        )

    def test_restore_after_a_disabled_prefix_rename(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            cache = base / "cache"
            mod = make_mod(base / "Mods")
            relative = "character/lily/NewMod"
            save_description(cache, mod, relative)

            disabled = mod.with_name("DISABLED_NewMod")
            mod.rename(disabled)
            (disabled / "overtone.mod.toml").unlink()
            shutil.rmtree(disabled / ".overtone")

            self.assertTrue(
                restore_description(
                    cache, disabled, "character/lily/DISABLED_NewMod"
                )
            )
            self.assertTrue((disabled / "overtone.mod.toml").is_file())

    def test_changed_mod_version_is_not_restored(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            cache = base / "cache"
            mod = make_mod(base / "Mods")
            relative = "character/lily/NewMod"
            self.assertTrue(save_description(cache, mod, relative))

            # JASM installs a different version under the same folder name.
            (mod / "mod.ini").write_text(
                "[TextureOverrideY]\n; new version\n", encoding="utf-8"
            )
            (mod / "overtone.mod.toml").unlink()
            shutil.rmtree(mod / ".overtone")

            self.assertFalse(restore_description(cache, mod, relative))
            self.assertFalse((mod / "overtone.mod.toml").exists())

    def test_prune_drops_mods_no_longer_in_the_library(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            cache = base / "cache"
            keep = make_mod(base / "Mods", "character/lily/A")
            drop = make_mod(base / "Mods", "character/lily/B")
            self.assertTrue(save_description(cache, keep, "character/lily/A"))
            self.assertTrue(save_description(cache, drop, "character/lily/B"))

            self.assertEqual(prune_vault(cache, ["character/lily/A"]), 1)
            self.assertTrue(has_description(cache, "character/lily/A"))
            self.assertFalse(has_description(cache, "character/lily/B"))

    def test_missing_vault_is_a_noop(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            mod = make_mod(Path(tmp) / "Mods")
            self.assertFalse(
                restore_description(Path(tmp) / "cache", mod, "character/lily/NewMod")
            )
            # The live description is untouched.
            self.assertTrue((mod / "overtone.mod.toml").is_file())


if __name__ == "__main__":
    unittest.main()

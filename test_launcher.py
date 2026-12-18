"""Check launcher behavior without Steam or a TF3 installation."""

import contextlib
import io
import tempfile
import unittest
import zipfile
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

import additional_map_size as maps
import restore_1850_start_year as years
from launcher import Selection
from launcher_checks import fixture


class LauncherTests(unittest.TestCase):
    """Run the patch selectors and backup checks on temporary game files."""

    def setUp(self):
        """Prepare an isolated Steam client and take a hash snapshot."""
        temp = tempfile.TemporaryDirectory(prefix="EGK test ")
        self.addCleanup(temp.cleanup)
        steam = Path(temp.name).resolve() / "Demo Steam"
        game, self.profile = fixture(steam)
        self.options = Selection(
            game, True, True, True, True, steam=str(steam)
        )
        # The fixture cannot affect an active Steam installation.
        for tool in (maps, years):
            guard = patch.object(tool, "ensure_closed")
            guard.start()
            self.addCleanup(guard.stop)
        self.base = game / "base"
        self.original = maps.file_hashes(
            self.base, set(maps.FILES) | set(years.FILES)
        )
        self.settings = self.profile.read_bytes()
        self.output = io.StringIO()
        capture = contextlib.redirect_stdout(self.output)
        capture.__enter__()
        self.addCleanup(capture.__exit__, None, None, None)

    def verify_files(self):
        """Check the selected game directory still matches the fixture."""
        self.assertEqual(
            maps.file_hashes(self.base, self.original), self.original
        )

    def test_combined(self):
        """Check, apply and undo the default selection in dependency order."""
        self.options.run("check")
        self.verify_files()
        self.assertEqual(self.profile.read_bytes(), self.settings)
        self.options.run("apply")
        self.assertIn(b"= true", self.profile.read_bytes())
        with self.assertRaises(ValueError):
            replace(self.options, early=False).run("restore")
        self.options.run("restore")
        self.verify_files()

    def test_individual(self):
        """Verify density-only and year-only choices independently."""
        for options in [
            replace(self.options, sizes=False, early=False),
            replace(self.options, sizes=False, density=False),
            replace(
                self.options, experimental=False, density=False, early=False
            ),
        ]:
            options.run("apply")
            self.assertEqual(self.profile.read_bytes(), self.settings)
            options.run("restore")
            self.verify_files()

    def test_update(self):
        """An updated shared menu must survive both layers and restoration."""
        self.options.run("apply")
        gui = self.base / years.GUI
        backup = self.options.game / maps.BACKUP / years.GUI
        gui.write_bytes(backup.read_bytes() + b"updated")
        self.original[years.GUI] = maps.digest(gui)
        with self.assertRaises(ValueError):
            self.options.run("restore")
        self.options.run("repatch")
        self.options.run("check")
        self.options.run("restore")
        self.verify_files()

    def test_repatch_individual(self):
        """Handle unchanged year-only, map-only and density-only installs."""
        for options in [
            replace(self.options, early=False, density=False),
            replace(self.options, early=False, sizes=False),
            replace(self.options, sizes=False, density=False),
        ]:
            options.run("apply")
            options.run("repatch")
            options.run("restore")
            self.verify_files()

    def test_repatch_rejects_damage(self):
        """A damaged backup or incompatible vehicle must stop publication."""
        self.options.run("apply")
        for path in [
            self.base / "content/vehicle/car/coach_01.zip",
            self.options.game / maps.BACKUP / "mod.json",
        ]:
            data = path.read_bytes()
            path.write_bytes(b"damaged")
            before = maps.file_hashes(self.base, self.original)
            with self.assertRaises((ValueError, zipfile.BadZipFile)):
                self.options.run("repatch")
            self.assertEqual(maps.file_hashes(self.base, before), before)
            self.assertEqual(path.read_bytes(), b"damaged")
            path.write_bytes(data)
        self.options.run("restore")
        self.verify_files()

    def test_rollback(self):
        """A locked menu during publication must undo earlier swaps."""
        self.options.run("apply")
        gui = self.base / years.GUI
        backup = self.options.game / maps.BACKUP / years.GUI
        gui.write_bytes(backup.read_bytes() + b"updated")
        before = maps.file_hashes(self.base, self.original)
        rename = Path.rename
        failed = False

        def fail_once(source, dest):
            nonlocal failed
            if dest == gui and not failed:
                failed = True
                raise PermissionError("locked")
            return rename(source, dest)

        with patch.object(Path, "rename", fail_once):
            with self.assertRaises(PermissionError):
                self.options.run("repatch")
        self.assertTrue(failed)
        self.assertEqual(maps.file_hashes(self.base, before), before)
        gui.write_bytes(backup.read_bytes())
        self.options.run("repatch")
        self.options.run("restore")
        self.verify_files()

    def test_game_running(self):
        """A running game must stop installation before any writing."""
        with patch.object(maps, "ensure_closed", side_effect=ValueError):
            with self.assertRaises(ValueError):
                self.options.run("apply")
        self.verify_files()
        self.assertEqual(self.profile.read_bytes(), self.settings)

    def test_bad_year_archive(self):
        """Preflight must catch a broken second patch before applying maps."""
        coach = self.base / "content/vehicle/car/coach_01.zip"
        coach.rename(coach.with_suffix(".disabled"))
        with self.assertRaises(ValueError):
            self.options.run("apply")
        self.assertFalse((self.options.game / maps.BACKUP).exists())
        self.assertEqual(self.profile.read_bytes(), self.settings)

    def test_modified_files(self):
        """Preserve an external edit made after installation."""
        self.options.run("apply")
        gui = self.base / "content/gui.zip"
        gui.write_bytes(b"changed")
        with self.assertRaises(ValueError):
            self.options.run("restore")
        self.assertEqual(gui.read_bytes(), b"changed")
        self.assertTrue((self.options.game / years.BACKUP).is_dir())


if __name__ == "__main__":
    unittest.main()

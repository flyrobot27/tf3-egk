"""Check launcher behavior without Steam or a TF3 installation."""

import contextlib
import io
import tempfile
import unittest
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

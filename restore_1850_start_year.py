#!/usr/bin/env python3
"""Restore 1850 starts and horse-drawn transport in Transport Fever 3.

Requires Python 3.9+. Close the game before --apply or --restore. Check
the selected year before starting. Saved slider indices shift by five.
The default for a fresh configuration remains 1900.

  python3 restore_1850_start_year.py --check
  python3 restore_1850_start_year.py --apply
  python3 restore_1850_start_year.py --repatch
  python3 restore_1850_start_year.py --restore

For combined use, install additional_map_size.py first and restore this
patch first. After a Steam update, use the map script with --repatch
for combined installations, or this script for 1850 alone.
"""

import argparse
import binascii
import hashlib
import json
import os
import re
import shutil
import struct
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path

APP_ID = "3493540"
BACKUP = ".restore-1850-backup"
GUI = "content/gui.zip"
MENU_UTIL = "gui/menu/new_game_react_util.tl"
# Each archive can contain multiple purchase models.
VEHICLES = {
    "bus/american_post_coach": ("PASSENGERS",),
    "bus/droshky": ("PASSENGERS",),
    "truck/horse_cart_small": ("UNIVERSAL",),
    "truck/horse_cart_medium": ("UNIVERSAL",),
    "truck/horse_cart_barrels": ("LIQUID",),
    "tram/double_horse": ("PASSENGERS", "UNIVERSAL"),
}
LEGACY_FILES = (GUI, *(f"content/vehicle/{key}.zip" for key in VEHICLES))
PRIVATE_COACHES = ("coach_01", "coach_02", "coach_03")
FILES = LEGACY_FILES + tuple(
    f"content/vehicle/car/{name}.zip" for name in PRIVATE_COACHES
)


def require(condition, message):
    """Raise ValueError if the condition fails."""
    if not condition:
        raise ValueError(message)


def xdg(name, fallback):
    """Resolve an XDG path or use the home directory fallback."""
    path = Path(os.environ.get("XDG_" + name + "_HOME", ""))
    return path if path.is_absolute() else Path.home() / fallback


def steam_roots(override):
    """Find Steam client folders or use the supplied directory."""
    if override:
        require(override.expanduser().is_dir(), "Invalid --steam-dir")
        return [override.expanduser().resolve()]

    home = Path.home()
    roots = [
        home / ".steam/root",
        home / ".steam/steam",
        xdg("DATA", ".local/share") / "Steam",
        home / ".local/share/Steam",
        home / ".var/app/com.valvesoftware.Steam/.local/share/Steam",
        home / "snap/steam/common/.local/share/Steam",
        home / "Library/Application Support/Steam",
    ]

    if os.name == "nt":
        import winreg

        try:
            with winreg.OpenKey(
                winreg.HKEY_CURRENT_USER, r"Software\Valve\Steam"
            ) as reg:
                roots.append(Path(winreg.QueryValueEx(reg, "SteamPath")[0]))
        except OSError:
            pass

        for var in ("ProgramFiles(x86)", "ProgramFiles"):
            if var in os.environ:
                roots.append(Path(os.environ[var]) / "Steam")

    return list(dict.fromkeys(p.resolve() for p in roots if p.is_dir()))


def vdf_values(path, field):
    """Read all quoted values for a field in a Steam text VDF file."""
    # Only the repeated string fields needed from Steam's text VDF
    # files.
    if not path.is_file():
        return []

    pattern = rf'(?im)^\s*"{re.escape(field)}"\s+"((?:[^"\\]|\\.)*)"'
    return [
        re.sub(r'\\(["\\])', r"\1", v)
        for v in re.findall(pattern, path.read_text(encoding="utf-8-sig"))
    ]


def discover(args):
    """Find the game base folder and Steam client."""
    roots = steam_roots(args.steam_dir)

    if args.game_dir:
        game = args.game_dir.expanduser().resolve()
        client = next(
            (root for root in roots if root == game.parent.parent.parent), None
        )
    else:
        found = {}

        for root in roots:
            libraries = [root]
            for config in (
                "steamapps/libraryfolders.vdf",
                "config/libraryfolders.vdf",
            ):
                libraries.extend(
                    Path(v)
                    for v in vdf_values(root / config, "path")
                    if Path(v).is_absolute()
                )

            for library in dict.fromkeys(libraries):
                apps = library / "steamapps"
                manifest = apps / f"appmanifest_{APP_ID}.acf"
                if vdf_values(manifest, "appid") != [APP_ID]:
                    continue

                for name in vdf_values(manifest, "installdir"):
                    if name not in ("", ".", "..") and Path(name).name == name:
                        folder = (apps / "common" / name).resolve()
                        if (folder / "base/mod.json").is_file():
                            found.setdefault(folder, root)

        require(
            found,
            "TF3 not found in Steam libraries. Specify --game-dir or "
            "--steam-dir.",
        )
        require(
            len(found) == 1,
            "Several TF3 installs found. Select one with --game-dir.",
        )
        game, client = next(iter(found.items()))

    require(
        (game / "base/mod.json").is_file(),
        "Expected --game-dir to contain base/mod.json",
    )
    if len(roots) == 1:
        client = roots[0]

    print(f"Game directory: {game}")
    return game / "base", client


def digest(path):
    """Compute the SHA-256 hex digest of a file in bounded chunks."""
    result = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            result.update(block)
    return result.hexdigest()


def once(text, old, new):
    """Replace a source fragment only if it occurs exactly once."""
    require(text.count(old) == 1, "Unexpected source layout: " + old)
    return text.replace(old, new)


def patch_archive(path, edits):
    """Patch stored ZIP entries and verify their data and offsets."""
    with zipfile.ZipFile(path) as archive:
        pos = archive.start_dir
        changes = {}

        for name, transform in edits.items():
            info = archive.getinfo(name)
            require(
                info.compress_type == zipfile.ZIP_STORED
                and info.flag_bits == 0,
                "Unexpected ZIP encoding",
            )

            original = archive.read(name)
            data = transform(original.decode("utf-8")).encode("utf-8")
            require(
                len(data) == len(original), f"Member length changed: {name}"
            )
            changes[name] = (info, data)

    with path.open("r+b") as f:
        f.seek(pos)
        directory = f.read()

        for name, (info, data) in changes.items():
            filename = name.encode()
            require(directory.count(filename) == 1, "Ambiguous ZIP entry")
            central = pos + directory.index(filename) - 46
            local = info.header_offset

            f.seek(central)
            h = f.read(46)
            require(
                h[:4] == b"PK\x01\x02"
                and struct.unpack_from("<I", h, 42)[0] == local,
                "Unexpected ZIP central directory",
            )

            f.seek(local)
            h = f.read(30)
            require(
                h[:4] == b"PK\x03\x04" and f.read(len(filename)) == filename,
                "Unexpected local ZIP header",
            )

            f.seek(local + 30 + sum(struct.unpack_from("<HH", h, 26)))
            f.write(data)
            for offset in (local + 14, central + 16):
                f.seek(offset)
                f.write(struct.pack("<I", binascii.crc32(data)))

    with zipfile.ZipFile(path) as archive:
        for name, (info, data) in changes.items():
            require(
                archive.read(name) == data
                and archive.getinfo(name).header_offset == info.header_offset,
                "ZIP verification failed",
            )


def earlier(src):
    """Add five decades while keeping 1900 as the default."""
    # Five new decades precede 1900. Keep the original default year.
    src = once(src, "YearParams = {1900,", "YearParams = {1850,")
    return once(
        src,
        "yearScriptParam.defaultIndex = 1",
        "yearScriptParam.defaultIndex = 6",
    )


def vehicle(src, cargo, carrier):
    """Change the introduction year and preserve retirement."""
    require(
        re.search(r'carrier\s*=\s*"' + carrier + '"', src)
        and re.search(r'cargoClassesIncluded\s*=\s*\{\s*"' + cargo + '"', src),
        "Unexpected starter vehicle type",
    )

    return earlier_availability(src)


def private_coach(src):
    """Validate a horse-drawn private car before enabling early traffic."""
    require(
        re.search(r"\bcar\s*=\s*\{", src)
        and re.search(r"\bspawnWeight\s*=\s*1\s*,", src)
        and '"horse_grp"' in src,
        "Unexpected private coach model",
    )
    return earlier_availability(src, expected_year=1900)


def earlier_availability(src, expected_year=None):
    """Move a single verified availability window back to 1850."""
    pattern = (
        r"availability\s*=\s*\{\s*yearFrom\s*=\s*(\d{4})\s*,"
        r"\s*yearTo\s*=\s*(\d+)"
    )
    matches = list(re.finditer(pattern, src))
    require(len(matches) == 1, "Unknown vehicle availability layout")

    m = matches[0]
    start, end = map(int, m.groups())
    require(1850 < start <= 1910 and end > start, "Unexpected vehicle years")

    if expected_year is not None:
        require(start == expected_year, "Unexpected introduction year")

    left, right = m.span(1)
    return src[:left] + "1850" + src[right:]


def prepare(base, tmp):
    """Stage and verify the requested game changes."""
    menu = tmp / "gui.zip"
    shutil.copy2(base / GUI, menu)
    patch_archive(menu, {MENU_UTIL: earlier})
    print("Start year slider verified from 1850 in ten-year steps.")

    for key, cargo_types in VEHICLES.items():
        name = key.split("/")[1]
        src = base / "content/vehicle" / (key + ".zip")
        dst = tmp / src.name
        shutil.copy2(src, dst)
        carrier = "TRAM" if key.startswith("tram/") else "ROAD"
        edits = {}

        for i, cargo in enumerate(cargo_types):
            model = name + ("_cargo" if i else "")
            edits[f"{name}/{model}.mdl"] = lambda text, c=cargo: vehicle(
                text, c, carrier
            )

        patch_archive(dst, edits)
        print(f"Verified {key} from 1850 ({', '.join(cargo_types)})")

    # SimPersonSystem needs a private car even before players buy vehicles.
    for name in PRIVATE_COACHES:
        src = base / "content/vehicle/car" / f"{name}.zip"
        dst = tmp / src.name
        shutil.copy2(src, dst)
        patch_archive(dst, {f"{name}/{name}.mdl": private_coach})
        print(f"Verified private traffic coach {name} from 1850.")


def ensure_closed():
    """Require Transport Fever 3 to be closed before patching."""
    if os.name == "nt":
        tasklist = Path(os.environ["SystemRoot"]) / "System32/tasklist.exe"
        tasks = subprocess.check_output(
            [str(tasklist), "/FO", "CSV", "/NH"],
            creationflags=subprocess.CREATE_NO_WINDOW,
        ).lower()
        running = b"transportfever3.exe" in tasks
    elif Path("/proc/self/exe").exists():
        running = False
        for exe in Path("/proc").glob("[0-9]*/exe"):
            try:
                if exe.readlink().name.removesuffix(" (deleted)").lower() in (
                    "transportfever3",
                    "transportfever3.exe",
                ):
                    running = True
                    break
            except (FileNotFoundError, ProcessLookupError, PermissionError):
                continue
    else:
        running = b"TransportFever3" in subprocess.check_output(
            ["ps", "-A", "-o", "comm="]
        )

    require(not running, "Please close TF3 first.")


def file_hashes(base, files):
    """Hash each file after checking its path."""
    hashes = {}
    for rel in files:
        target = base / rel
        require(
            target.resolve() == target and target.is_file(),
            f"Missing or linked file: {target}",
        )
        hashes[rel] = digest(target)

    return hashes


def read_backup(base):
    """Validate the saved inventory independently of live game files."""
    backup = base.parent / BACKUP
    require(
        backup.is_dir() and not backup.is_symlink(),
        "No installation backup found.",
    )
    state = json.loads((backup / "state.json").read_text(encoding="utf-8"))
    originals, patched = state["original"], state["patched"]
    require(
        set(originals) == set(patched)
        and set(originals) in (set(FILES), set(LEGACY_FILES)),
        "Invalid backup inventory",
    )
    require(
        file_hashes(backup, originals) == originals,
        "Backup damaged. No files restored.",
    )
    return originals, patched


def verify_backup(base):
    """Verify backups and return original, patched and live hashes."""
    originals, patched = read_backup(base)
    current = file_hashes(base, originals)

    for rel, value in current.items():
        require(
            value in (originals[rel], patched[rel]),
            f"{rel} changed externally. Restoration stopped to preserve the "
            "newer installation.",
        )

    return originals, patched, current


def restore(base):
    """Restore verified originals before removing the recovery files."""
    backup = base.parent / BACKUP
    originals, _, current = verify_backup(base)
    ensure_closed()

    for rel, value in current.items():
        if value != originals[rel]:
            # Keep the original available even if restoration is
            # interrupted.
            with tempfile.TemporaryDirectory(dir=base.parent) as folder:
                copy = Path(folder) / "restore"
                shutil.copy2(backup / rel, copy)
                require(
                    digest(copy) == originals[rel]
                    and digest(base / rel) == value,
                    f"File changed during restoration: {rel}",
                )
                copy.replace(base / rel)

    require(
        file_hashes(base, originals) == originals,
        "Restoration verification failed",
    )

    for rel in originals:
        (backup / rel).unlink()
    (backup / "state.json").unlink()
    if set(originals) == set(FILES):
        (backup / "content/vehicle/car").rmdir()

    for folder in (
        "vehicle/bus",
        "vehicle/truck",
        "vehicle/tram",
        "vehicle",
        "",
    ):
        (backup / "content" / folder).rmdir()
    backup.rmdir()
    print("Verified restoration of all original game files.")


def install(base, tmp, originals):
    """Install staged files with backups and rollback on failure."""
    backup = base.parent / BACKUP
    require(
        not backup.exists(),
        "Already patched. Use --restore before applying again.",
    )
    patched = {rel: digest(tmp / Path(rel).name) for rel in originals}
    # Publish the recovery inventory before replacing any installed
    # file.
    stage = tmp / "originals"
    for rel in originals:
        (stage / rel).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(base / rel, stage / rel)

    require(
        file_hashes(stage, originals) == originals,
        "Source files changed while staging",
    )
    (stage / "state.json").write_text(
        json.dumps({"original": originals, "patched": patched}),
        encoding="utf-8",
    )
    ensure_closed()
    stage.rename(backup)

    try:
        for rel, expected in originals.items():
            require(
                digest(base / rel) == expected,
                f"Game updated during patching: {rel}",
            )
            (tmp / Path(rel).name).replace(base / rel)

        require(
            file_hashes(base, originals) == patched,
            "Installation verification failed",
        )
    except BaseException:
        print(
            f"Installation interrupted. Attempting rollback from {backup}",
            file=sys.stderr,
        )
        restore(base)
        raise

    print(f"Installed and verified. Backups: {backup}")
    print("Start TF3 through Steam and select 1850 in New Game.")


def main(argv=None):
    """Parse the command line and run the selected operation."""
    parser = argparse.ArgumentParser(
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument(
        "--repatch",
        action="store_true",
        help="Rebuild installed patches after a Steam update",
    )
    mode.add_argument(
        "--check",
        action="store_true",
        help="Verify temporary copies or the installed patch (default)",
    )
    mode.add_argument(
        "--apply", action="store_true", help="Install with verified backups"
    )
    mode.add_argument(
        "--restore", action="store_true", help="Remove the 1850 patch"
    )

    parser.add_argument(
        "--game-dir", type=Path, help="TF3 installation directory"
    )
    parser.add_argument(
        "--steam-dir",
        type=Path,
        help="Steam client directory containing steamapps",
    )

    args = parser.parse_args(argv)
    base, _ = discover(args)

    if args.repatch:
        from repatch import repatch

        repatch(base)
        return

    if args.restore:
        restore(base)
        return

    if (base.parent / BACKUP).exists():
        _, patched, current = verify_backup(base)
        require(
            current == patched, "Partial installation. Use --restore first."
        )
        require(
            set(patched) == set(FILES),
            "Older 1850 patch lacks private coaches. Run --restore, then "
            "--apply with this script before playing pre-1900 saves.",
        )
        print(
            "Verified the 1850 menu, seven starter models and three "
            "private coaches."
        )
        return

    if args.apply:
        ensure_closed()
    originals = file_hashes(base, FILES)

    with tempfile.TemporaryDirectory(
        prefix="tf3-1850-", dir=base.parent if args.apply else None
    ) as folder:
        tmp = Path(folder).resolve()
        prepare(base, tmp)

        if args.apply:
            install(base, tmp, originals)
        else:
            print("Check only. Use --apply to install.")


if __name__ == "__main__":
    try:
        main()
    except (
        ValueError,
        OSError,
        KeyError,
        IndexError,
        zipfile.BadZipFile,
        subprocess.CalledProcessError,
    ) as error:
        sys.exit(f"Cannot change start year: {error}")

"""Rebuild installed EGK layers against a partially updated Steam game."""

import shutil
import zipfile
import tempfile
from pathlib import Path

import additional_map_size as maps
import restore_1850_start_year as years
from additional_map_size import require


def baseline(base, layers):
    """Peel off exact EGK hashes in reverse order, retaining updated files."""
    files = set().union(*(module.FILES for module in layers))
    live = maps.file_hashes(base, files)
    clean = live.copy()
    sources = {rel: base / rel for rel in files}

    for module in reversed(layers):
        backup = base.parent / module.BACKUP
        originals, patched = module.read_backup(base)
        expected = {backup / rel for rel in originals}
        expected.add(backup / "state.json")
        require(
            all(
                not p.is_symlink() and (p.is_dir() or p in expected)
                for p in backup.rglob("*")
            ),
            f"Unexpected file or link in {backup}. Keep the backup intact.",
        )
        for rel, value in patched.items():
            if clean[rel] == value:
                sources[rel] = backup / rel
                clean[rel] = originals[rel]
            elif clean[rel] != originals[rel]:
                print(f"Checking updated file: {rel}")

    if maps in layers:
        metadata = sources["mod.json"].read_bytes()
        require(
            b"The community reports an engine limit" not in metadata
            and b"Very sparse uses half" not in metadata,
            "Unrecognized EGK edits in mod.json. Check the installation.",
        )

    with zipfile.ZipFile(sources[years.GUI]) as menu:
        require(
            b"Additional Map Sizes loaded" not in menu.read(maps.MENU)
            and b"YearParams = {1850," not in menu.read(maps.MENU_UTIL),
            "Unrecognized EGK menu edits. Check the installation.",
        )

    return live, clean, sources


def publish(base, stage, layers, live, final):
    """Exchange validated files and backups, undoing interrupted moves."""
    root = base.parent
    paths = [Path(m.BACKUP) for m in layers]
    paths.extend(Path("base") / rel for rel in live if live[rel] != final[rel])
    moves = []
    maps.ensure_closed()
    require(
        maps.file_hashes(base, live) == live, "Game changed during staging."
    )
    saved = Path(tempfile.mkdtemp(prefix="egk-rollback-", dir=root))

    try:
        for rel in paths:
            old = saved / rel
            old.parent.mkdir(parents=True, exist_ok=True)
            (root / rel).rename(old)
            moves.append((old, root / rel))
            (stage / rel).rename(root / rel)
            moves.append((root / rel, stage / rel))

        require(
            maps.file_hashes(base, final) == final,
            "Installed files failed verification.",
        )
        for module in layers:
            module.verify_backup(base)
    except BaseException:
        try:
            for src, dst in reversed(moves):
                src.rename(dst)
        except OSError as error:
            raise OSError(f"Rollback incomplete. Keep {saved}") from error
        shutil.rmtree(saved)
        raise

    shutil.rmtree(saved)


def repatch(base, args=None, presets=None):
    """Stage complete patches before touching the live installation."""
    maps.ensure_closed()
    layers = [
        module for module in (maps, years)
        if (base.parent / module.BACKUP).exists()
    ]
    require(layers, "No EGK backup found. Use --apply for a new installation.")
    if args is None:
        require(
            layers == [years],
            "Use additional_map_size.py --repatch with your map options "
            "to rebuild both patches together.",
        )
    else:
        require(maps in layers, "Only 1850 is installed. Use its --repatch.")

    live, clean, sources = baseline(base, layers)
    with tempfile.TemporaryDirectory(
        prefix="egk-update-", dir=base.parent
    ) as folder:
        stage = Path(folder) / "game"
        target = stage / "base"
        for rel, source in sources.items():
            dest = target / rel
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(source, dest)

        require(
            maps.file_hashes(target, clean) == clean,
            "Source changed while staging.",
        )
        for module in layers:
            tmp = Path(folder) / module.BACKUP
            tmp.mkdir()
            files = module.FILES
            if module is maps:
                maps.prepare(tmp, args, target, presets=presets)
                if not args.low_density:
                    files = [f for f in files if f != "content/base.zip"]
            else:
                years.prepare(target, tmp)

            module.install(target, tmp, module.file_hashes(target, files))

        final = maps.file_hashes(target, live)
        publish(base, stage, layers, live, final)

    print("Repatched and verified. Restore now targets the updated game.")

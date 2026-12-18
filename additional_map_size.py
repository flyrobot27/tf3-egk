#!/usr/bin/env python3
"""Add map sizes to Transport Fever 3 (Steam). Requires Python 3.9+.

  python3 additional_map_size.py --check --low-density
  python3 additional_map_size.py --apply --low-density
  python3 additional_map_size.py --repatch --low-density
  python3 additional_map_size.py --restore

Close TF3 before applying or restoring. After --apply, launch normally
in Steam. --apply enables experimental map features in settings.lua by
default. Use --disable-experimental-map-features to skip settings.lua
entirely. Use --apply --density-only for density controls without custom
sizes or profile changes. --check previews changes. The preference
persists after --restore. The game files are backed up under the game
directory. After Steam updates, use --repatch with the same options.
This includes any installed 1850 patch. Use --game-dir to
specify the folder containing base, or --steam-dir to specify the Steam
client folder. --sandbox is an optional Linux launch with isolated
saves, no mod.io and a separate RAM budget. Steam may keep showing TF3
as running after a sandbox session ends. If so, exit and reopen Steam.
The sandbox process ID can belong to a different process on the host.

Edit map_sizes.csv beside this script. Append rows to preserve saved
menu indices. The community-reported engine limit is 2,000 km². We also
cap each side at 65 km and the ratio at 1:5. The 256 m grid permits a
maximum square of 44.544 km and a longest side of 64.768 km. The largest
preset labels its 31.488 by 63.488 km rectangle (1,999.11 km²) as 1:2.
Its actual ratio is about 1:2.02. Large maps can still fail during
loading or exhaust RAM. Normal Steam launches have no RAM cap from this
script. The patch relies on internal game scripts. A successful
structural check does not guarantee compatibility after a game update.
--low-density adds two lower steps to the town and industry sliders and
starting caps in New Game > Civilization. Blank or 0 means unlimited.
Press Enter or leave the field to refresh. Small caps may omit
production chains. Industry Target Density controls later spawning. For
1850, apply restore_1850_start_year.py after this patch. Restore it
first.
"""

import argparse
import binascii
import csv
import hashlib
import json
import math
import os
import re
import shutil
import struct
import subprocess
import sys
import tempfile
import unicodedata
import zipfile
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from pathlib import Path

APP_ID = "3493540"
CSV = Path(__file__).resolve().with_name("map_sizes.csv")
BACKUP = ".additional-map-size-backup"
FILES = ("content/gui.zip", "content/base.zip", "mod.json")
MENU = "gui/menu/new_game_or_map_settings_page.tl"
MENU_UTIL = "gui/menu/new_game_react_util.tl"
SLIDERS = "gui/main/script_param_util.tl"
SCALES = "base/difficulty_util.tl"
DENSITIES = (
    "locations.towns.frequency",
    "locations.industry.initialIndustryDensity",
    "locations.industry.targetIndustryDensity",
)
TILE_KM = Decimal("0.256")
MAX_AREA_KM2 = 2000
MAX_AREA_TILES = int(MAX_AREA_KM2 // (TILE_KM**2))
MAX_SQUARE_TILES = math.isqrt(MAX_AREA_TILES)
MAX_KM = 65
MAX_TILES = int(MAX_KM // TILE_KM)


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


def key(name):
    """Normalize Unicode, case and spacing for name comparisons."""
    return " ".join(unicodedata.normalize("NFKC", name).casefold().split())


def layouts(side, ratios):
    """Calculate valid tile dimensions in menu order."""
    # Preserve the game's one-based format IDs. With the stock ascending
    # ratios, valid layouts form a prefix of the format list.
    require(
        1 <= side and side <= MAX_SQUARE_TILES, "Invalid square preset size"
    )
    result = []

    for ratio in ratios:
        short = max(1, math.floor(side / math.sqrt(ratio) + 0.5))
        long = short * ratio
        if long > MAX_TILES:
            # When 1:5 fits in theory but rounds up past the edge, use
            # the longest exact 1:5 rectangle that fits instead.
            if side * side * ratios[-1] <= MAX_TILES**2:
                short = MAX_TILES // ratios[-1]
                result.append((short, short * ratios[-1]))
            else:
                short = min(
                    round(side * side / MAX_TILES), MAX_AREA_TILES // MAX_TILES
                )
                result.append((short, MAX_TILES))
            break
        result.append((short, long))

    if side == MAX_SQUARE_TILES:
        # Extend the 1:2 slot to use the available area without adding a
        # near-duplicate.
        width, _ = result[1]
        result[1] = (width, min(MAX_TILES, MAX_AREA_TILES // width))

    require(
        all(
            x <= y <= min(MAX_TILES, 5 * x) and x * y <= MAX_AREA_TILES
            for x, y in result
        ),
        "Invalid map layout",
    )
    return result


def format_ratio(pair):
    """Format the long side of a 1:N ratio for the map menu."""
    x, y = pair
    if abs(y / x - 2) < 0.02:
        return "2"
    return str(y // x) if y % x == 0 else f"{y / x:.2f}"


def read_presets(path, stock_names, stock_tiles, ratios):
    """Return valid CSV preset names and tile counts."""
    names = {key(n.split("<|ctx|>")[-1]): "built-in" for n in stock_names}
    tiles = {n: "built-in" for n in stock_tiles}
    added = []

    with path.open(encoding="utf-8-sig", newline="") as stream:
        reader = csv.reader(stream, skipinitialspace=True, strict=True)
        header = next(reader, [])
        require(
            [key(s) for s in header] == ["name", "dimension_km"],
            f"Expected name,dimension_km in {path}",
        )

        for row in reader:
            if not row or not any(s.strip() for s in row):
                continue

            line = f"CSV line {reader.line_num}"
            try:
                require(len(row) == 2, "expected two columns")
                name, value = (s.strip() for s in row)
                require(
                    name and name.isprintable() and "<|ctx|>" not in name,
                    "invalid name",
                )

                try:
                    km = Decimal(value)
                except InvalidOperation:
                    raise ValueError(
                        "expected a numeric dimension in kilometres"
                    ) from None

                require(
                    km.is_finite() and km > 0,
                    "expected positive finite kilometres",
                )
                require(
                    km <= MAX_KM and km * km <= MAX_AREA_KM2,
                    f"square exceeds the {MAX_AREA_KM2:,} km² engine limit",
                )
                side = min(
                    MAX_SQUARE_TILES,
                    int(
                        (km / TILE_KM).to_integral_value(
                            rounding=ROUND_HALF_UP
                        )
                    ),
                )
                require(side >= 1, "less than one rounded tile")
                allowed = layouts(side, ratios)
                require(allowed, f"no formats within {MAX_KM} km")
                require(
                    all(
                        (64 * x + 1) * (64 * y + 1) <= 2147483647
                        for x, y in allowed
                    ),
                    "heightmap exceeds a signed 32-bit sample count",
                )
                require(
                    key(name) not in names,
                    f"duplicate name {name!r} ({names.get(key(name))})",
                )
                require(
                    side not in tiles,
                    f"duplicate size {side * TILE_KM:.3f} km "
                    f"({tiles.get(side)})",
                )
            except (ValueError, OverflowError) as exc:
                print(f"{line} skipped: {exc}", file=sys.stderr)
                continue

            added.append((name, side))
            names[key(name)] = tiles[side] = line
            sizes = "  ".join(
                f"1:{format_ratio((x, y))} "
                f"{x * TILE_KM:.3f}×{y * TILE_KM:.3f} km "
                f"({x * y * TILE_KM**2:,.2f} km²)"
                for x, y in allowed
            )
            print(f"{name} ({km:g} km requested)  {sizes}")

            if side > 128:
                print(
                    f"Warning: {name} may exhaust RAM or fail to load even "
                    "within the size limit."
                )

    return added


def once(text, old, new):
    """Replace a source fragment only if it occurs exactly once."""
    require(text.count(old) == 1, "Unexpected source layout: " + old)
    return text.replace(old, new)


def extend_menu(src, count, added, ratios):
    """Compact the stock tile lookup and append validated map sizes."""
    # Keep the exact game rectangles, including irregular sizes. A flat
    # lookup table frees space for the extra UI in this fixed-length ZIP
    # member.
    require(
        src.count("local function getNumTiles(") == 1
        and src.count("local createMap") == 1,
        "Unsupported map menu structure",
    )
    start = src.index(
        "if size == 0 then", src.index("local function getNumTiles(")
    )
    end = src.index("local createMap", start)
    pairs = re.findall(
        r"if format == (\d+) then return api.type.Vec2i.new\((\d+), (\d+)\)",
        src[start:end],
    )
    block = src[start:end]
    require(
        re.findall(r"if size == (\d+) then", block)
        == list(map(str, range(count))),
        "Unexpected size selector order",
    )
    require(
        [int(f) for f, _, _ in pairs] == list(range(len(ratios))) * count,
        "Unexpected stock layouts",
    )
    # Reject unrecognised code in the section about to be replaced.
    for line in block.splitlines():
        stmt = line.partition("--")[0].strip()
        require(
            not stmt
            or stmt == "end"
            or re.fullmatch(
                r"(?:else)?if size == \d+ then|if format == \d+ then return "
                r"api\.type\.Vec2i\.new\(\d+, \d+\) end|return "
                r"api\.type\.Vec2i\.new\(16, 16\)",
                stmt,
            ),
            "Unexpected map size code. Review the game update before "
            "applying.",
        )

    values = [int(v) for _, x, y in pairs for v in (x, y)]
    for _, side in added:
        allowed = layouts(side, ratios)
        # The engine indexes a fixed-width row. Even stale or externally
        # set formats must resolve to the same safe dimensions as the
        # dropdown.
        row = allowed + [allowed[-1]] * (len(ratios) - len(allowed))
        values.extend(v for pair in row for v in pair)

    require(
        all(1 <= v <= MAX_TILES for v in values),
        f"Map table contains a side outside the {MAX_KM} km limit",
    )
    require(
        all(
            x * y <= MAX_AREA_TILES for x, y in zip(values[::2], values[1::2])
        ),
        "Map table exceeds the engine area limit",
    )

    if added:
        note = (
            f"Reported engine limit {MAX_AREA_KM2:,} km². Maximum side "
            f"{MAX_KM} km. Maximum ratio 1:5."
        )
        anchor = "table.insert(sChildren, content_card.ContentCard{"
        src = once(
            src,
            anchor,
            f'''if newMapSelected and settingsAndTitle == settings[1] and \
activeModsParamsState:old()[""]["map.size"] > {count} then
        table.insert(settingsChildren,builtin.TextView{{
            meta = {{class = "font-scale-body"}},
            text = "{note}",
        }})
    end
    '''
            + anchor,
        )

    marker = (
        f'log.message("Additional Map Sizes loaded ({count} stock, '
        f'{len(added)} extra, {len(ratios)} formats)")\n'
    )
    return (
        marker
        + src[:start]
        + f"""local tiles : {{integer}} = {{{",".join(map(str, values))}}}
local i = (size*{len(ratios)}+format)*2+1
return api.type.Vec2i.new(tiles[i] or 16,tiles[i+1] or 16)
end

"""
        + src[end:]
    )


def limit_formats(src, count, added, ratios):
    """Restrict the format menu to supported layouts for each preset."""
    # Shared by New Game and New Map. Update size and format in one
    # state change, and repair an old menu selection before building the
    # preview.
    rows = [layouts(side, ratios) for _, side in added]
    limits = ",".join(str(len(row)) for row in rows)
    labels = ",".join(
        f'"1 : {format_ratio(pair)}"'
        for row in rows
        for pair in row + [row[-1]] * (len(ratios) - len(row))
    )
    anchor = "new_game_react_util.prepareState = function("
    src = once(
        src,
        anchor,
        f"""local formatCounts : {{integer}} = {{{limits}}}
local formatLabels : {{string}} = {{{labels}}}
local function limitFormat(p : {{string:integer}})
    local n = formatCounts[p["map.size"] - {count}]
    if n then p["map.format"] = math.max(1,math.min(p["map.format"],n)) end
end
"""
        + anchor,
    )
    src = once(
        src,
        "return activeModParams\n",
        f"""local p = activeModParams[""]
if p["map.size"] > {count} then
    local tags = new_game_react_util.getFilterTags()
    for _,k in ipairs({{"map.size","map.format"}}) do
        p[k] = script_param_util.clampScriptParamValueIndex(p[k],\
script_param_util.getScriptParam(k,tags))
    end
end
limitFormat(p)
return activeModParams
""",
    )
    anchor = (
        "if not table_util.deepEquals(copy, activeModsParamsState:old()) then"
    )
    src = once(
        src, anchor, 'if mod == "" then limitFormat(copy[""]) end\n' + anchor
    )
    # Build a private list so switching back to a smaller size restores
    # all choices. Leave the shared game descriptor and stock menus
    # unchanged.
    anchor = (
        "new_game_react_util.searchBuildAndAddScriptParamComp("
        '\n\t\tsettings,\n\t\tactiveModsParamsState,\n\t\t"map.format",'
    )
    return once(
        src,
        anchor,
        f"""local p = activeModsParamsState:old()[""]
local n = formatCounts[p["map.size"] - {count}]
if n then
    local fmt = script_param_util.getScriptParam("map.format",filterTags)
    local labels : {{string}} = {{}}
    local offset = (p["map.size"] - {count + 1}) * {len(ratios)}
    for i = 1,n do labels[i] = formatLabels[offset+i] end
    local choice = api.type.ScriptParam.new()
    choice.key = "map.format"
    choice.name = fmt.name
    choice.uiType = fmt.uiType
    choice.values = labels
    local entry : NewGameReactUtil.SettingsEntry = {{
        title = fmt.name, description = fmt.tooltip, hintIdKey = "hintIdKey" \
.. fmt.name,
        element = script_param_util.buildScriptParamComp(choice,\
p["map.format"],
            function(value : integer)
                setModParamField(activeModsParamsState,"",{{"map.format"}},\
value)
            end,true,false,nil,true),
    }}
    table.insert(settings,entry)
    return
end
"""
        + anchor,
    )


def fit(src, size):
    """Pad the menu script to match the original byte count."""
    # base/_content.json records exact ZIP member sizes and offsets.
    if len(src.encode()) > size:
        src = re.sub(r"(?m)^[ \t]+", "", src)
    if len(src.encode()) > size:
        src = re.sub(r"(?m)^(?:--[^\n]*)?\n", "", src)
    data = src.encode()
    require(len(data) <= size, "Too many presets for this build's menu script")
    return data.ljust(size)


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
            data = fit(
                transform(original.decode("utf-8").replace("\r\n", "\n")),
                len(original),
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


def lower_density(src):
    """Add two lower scaling factors to the game density tables."""
    # Preserve all old values 1..5. Both initial and target industry use
    # the same scales.
    src = once(
        src,
        "level2TownFrequencyFactor = { 0.2, 0.3, 0.4, 0.65, 1.0}",
        "level2TownFrequencyFactor = { 0.2, 0.3, 0.4, 0.65, 1.0, 0.1, 0.05}",
    )
    return once(
        src,
        "level2IndustryDensityFactor = { 2/3, 5/6, 1.0, 6/5, 3/2 }",
        "level2IndustryDensityFactor = { 2/3, 5/6, 1.0, 6/5, 3/2, 1/3, 1/6 }",
    )


def density_sliders(src):
    """Expose the two lower density settings in the menu."""
    # Slider positions are ordered by density. Saved values retain the
    # original indices (1..5) and the previous --low-density choices (6
    # and 7).
    anchor = "local comp = script_param_util.buildScriptParamCompSimple({"
    keys = " or ".join(f'key == "{k}"' for k in DENSITIES)
    return once(
        src,
        anchor,
        f"""if ({keys}) and #paramForUI.values == 7 then
        local v = paramForUI.values
        paramForUI.values = {{v[7],v[6],v[1],v[2],v[3],v[4],v[5]}}
        paramForUI.numbers = {{7,6,1,2,3,4,5}}
    end
    """
        + anchor,
    )


# Use the same text field and settings wrapper as the seed control. Keep
# caps local to the New Game page, outside the mod params used to load
# saved games.
CAP_FIELDS = """
local townCap : ReactStateT<string> = react.useState("")
local industryCap : ReactStateT<string> = react.useState("")
local function limit(field : ReactStateT<string>) : integer
    return math.floor(tonumber(field:old()) or 0)
end
local nt,ni = limit(townCap),limit(industryCap)
if newMapSelected and not isMapEditor then
    local function addCap(index : integer, title : string, field : \
ReactStateT<string>, hint : string)
        local function digits(s : string) : boolean
            return s:match("^%d*$") ~= nil
        end
        local function change(s : string)
            if digits(s) then field:set(s) end
        end
        table.insert(settings[3].settings,index,{
            title = title, hintIdKey = title, description = hint,
            element = script_param_util.wrap(title,false,\
builtin.TextInputField{
                meta = {class = "right-parameters, font-scale-body"},
                value = field:old(), placeholderText = "0 = no limit",
                filter = digits, maxLength = 9, acceptOnFocusLoss = true,
                onValueChange = change,
                virtualKeyboardTitle = title, virtualKeyboardDescription = \
hint,
            }),
        })
    end
    addCap(3,"Starting town cap",townCap,"Keep at most this many towns when \
starting. Leave blank or enter 0 for no limit.")
    addCap(5,"Starting industry cap",industryCap,"Blank or 0 means no limit. \
Low caps can break supply chains. Industry Target Density controls later \
growth.")
end
"""

# The native preview uses frequency * maxNumberPerArea for towns.
# Convert counts using actual tile area, including rectangular maps.
# Never increase the chosen density to fill a cap. Industry placement
# may exceed its target.
PREVIEW_LIMITS = """
local loc = mapPreviewCompInput.locationsConfig
local area = map.numTilesX * map.numTilesY * 0.256 * 0.256
if nt > 0 then
    loc.town.townFrequency = math.min(loc.town.townFrequency,nt/(\
area*loc.town.maxNumberPerArea))
end
if ni > 0 then
    loc.industry.maxNumberPerArea = math.min(loc.industry.maxNumberPerArea,\
ni/area)
    loc.industry.absoluteMinimum = math.min(loc.industry.absoluteMinimum,ni)
end
"""

# Bound the native result before it becomes the playable preview. Keep
# one site per type where possible, including the offshore tutorial
# industry.
CAP_MAP = """
local towns = newMap.towns
if nt > 0 and nt < #towns then
    local kept : {GameMap.Town} = {}
    local distances : {number} = {}
    local pick = 1
    for i = 1,nt do
        kept[i] = towns[pick]
        local p = kept[i].pos
        distances[pick] = -1
        local best = -1.0
        for j,t in ipairs(towns) do
            local x,y = t.pos.x-p.x,t.pos.y-p.y
            local d = math.min(distances[j] or math.huge,x*x+y*y)
            distances[j] = d
            if d > best then best,pick = d,j end
        end
    end
    newMap.towns = kept
    newMap.townConnections = {}
end
local sites = newMap.industries
if ni > 0 and ni < #sites then
    local kept : {GameMap.Industry} = {}
    local seen : {string:boolean} = {}
    local priority = newMap.climateId == "::/climates/dry/dry.clima" and \
"oil_platform" or "fishing_grounds"
    local function add(i : integer)
        local site = sites[i]
        kept[#kept+1] = site
        seen[site.tag] = true
    end
    local chosen : {integer:boolean} = {}
    for pass = 1,3 do
        for i,site in ipairs(sites) do
            if #kept >= ni then break end
            if not chosen[i] and ((pass == 1 and site.tag == priority) or
                (pass == 2 and not seen[site.tag]) or pass == 3) then
                add(i)
                chosen[i] = true
            end
        end
    end
    newMap.industries = kept
end
"""


def cap_menu(src):
    """Apply starting caps to the game menu and preview."""
    require(
        "settings = settingsCiv," in src
        and "local settingsCiv :" in src
        and "onReady = function(newMap : GameMap," in src,
        "Unexpected preview or settings UI",
    )
    src = once(
        src, "local sChildren = {}", CAP_FIELDS + "\nlocal sChildren = {}"
    )
    anchor = "if initialMap and not table_util.deepEquals("
    src = once(src, anchor, PREVIEW_LIMITS + anchor)
    src = once(
        src,
        "mapPreviewReadyForInputRef:set(nil)",
        "mapPreviewReadyForInputRef:set(nil)\nmapState:set(nil)",
    )
    src = once(src, "mapState:set(newMap)", CAP_MAP + "mapState:set(newMap)")
    src = once(
        src,
        "showTownAndIndustryCount = true,",
        "showTownAndIndustryCount = nt == 0 and ni == 0,",
    )
    anchor = "elseif not isMapEditor then\n\t\tlocal makeSaveId"
    return once(
        src,
        anchor,
        """local preview = mapState:old()
if preview and (nt > 0 or ni > 0) then
    table.insert(childrenRight,builtin.TextView{
        meta = {class = "map-meta-display, font-scale-body"},
        text = string.format("Starting towns %d    Industries %d",\
#preview.towns,#preview.industries),
    })
end
"""
        + anchor,
    )


def prepare(tmp, args, base, originals=None, presets=CSV):
    """Stage and verify the requested game changes."""

    # --check can also preview new CSV settings against an installed
    # patch. Read a verified original from backup only for files the
    # patch changed.
    def source(rel):
        """Locate the original file for a patch check."""
        if originals and rel in originals:
            return base.parent / BACKUP / rel
        return base / rel

    desc = json.loads(source("mod.json").read_text(encoding="utf-8-sig"))
    (sizes,) = [
        p
        for p in desc["params"]
        if p["key"] == "map.size"
        and "experimentalMapFeatures" in p.get("tags", [])
    ]
    (formats,) = [
        p
        for p in desc["params"]
        if p["key"] == "map.format"
        and "experimentalMapFeatures" in p.get("tags", [])
    ]
    ratios = [
        int(v.split(":")[1])
        for v in formats["values"]
        if re.fullmatch(r"1\s*:\s*[1-9]\d*", v)
    ]
    require(
        ratios == [1, 2, 3, 4, 5]
        and len(ratios) == len(formats["values"])
        and formats["uiType"] == "ComboBox"
        and not formats.get("numbers")
        and not sizes.get("numbers"),
        "Unexpected map format definitions",
    )
    count = len(sizes["values"])

    with zipfile.ZipFile(source("content/gui.zip")) as z:
        menu = z.read(MENU).decode("utf-8")
    stock = [
        int(n)
        for n in re.findall(
            r"if format == 0 then return api.type.Vec2i.new\((\d+), \1\)", menu
        )
    ]
    require(len(stock) == count, "Stock menu and tile table disagree")

    if args.density_only:
        print(
            "Density controls only. Keeping stock map sizes and the "
            "existing profile settings."
        )
        added = []
    else:
        print(
            f"Reported engine limit: {MAX_AREA_KM2:,} km². Side limit: "
            f"{MAX_KM} km per side ({MAX_TILES} whole tiles, "
            f"{MAX_TILES * TILE_KM:.3f} km)."
        )
        added = read_presets(presets, sizes["values"], stock, ratios)

        if not added:
            print("No additional map sizes accepted.", file=sys.stderr)
        require(added or args.low_density, "No changes to apply")
        sizes["values"].extend(name for name, _ in added)

    def patch_menu(src):
        """Update the map selector and optional caps."""
        result = extend_menu(src, count, added, ratios)
        return cap_menu(result) if args.low_density else result

    patches = {"gui.zip": {MENU: patch_menu}}

    if added:
        patches["gui.zip"][MENU_UTIL] = lambda src: limit_formats(
            src, count, added, ratios
        )

        for field in (sizes, formats):
            field["tooltip"] += (
                "\nThe community reports an engine limit of "
                f"{MAX_AREA_KM2:,} km². Each side is capped at {MAX_KM} km. "
                "The longest format keeps a similar area and stops at 1:5 "
                "or the map edge."
            )

    if args.low_density:
        for field in DENSITIES:
            (p,) = [
                p
                for p in desc["params"]
                if p["key"] == field and not p.get("tags")
            ]
            require(len(p["values"]) == 5, "Unexpected density presets")
            require(p["uiType"] == "Slider", "Unexpected density control")
            p["values"].extend(["Very sparse", "Minimal"])
            p["tooltip"] += (
                "\nVery sparse uses half the Sparse density. Minimal uses a "
                "quarter."
            )

        patches["gui.zip"][SLIDERS] = density_sliders
        patches["base.zip"] = {SCALES: lower_density}
        print(
            "Town and industry scales now include half and quarter Sparse. "
            "Actual counts vary."
        )
        print(
            "Starting town and industry caps enabled. Blank or 0 means no "
            "limit."
        )

    (tmp / "mod.json").write_text(
        json.dumps(desc, indent=4) + "\n", encoding="utf-8"
    )
    shutil.copymode(source("mod.json"), tmp / "mod.json")

    for name, edits in patches.items():
        shutil.copy2(source("content/" + name), tmp / name)
        patch_archive(tmp / name, edits)

    print("Verified temporary menu and archive offsets.", flush=True)
    return list(patches)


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
        and set(originals) <= set(FILES)
        and "mod.json" in originals,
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
    # During --check only, verify both layers of the shared menu
    # archive.
    year = base.parent / ".restore-1850-backup"
    gui = "content/gui.zip"
    if year.exists() and gui in current:
        layer = json.loads((year / "state.json").read_text(encoding="utf-8"))
        require(
            current[gui] == layer["patched"][gui]
            and digest(year / gui) == layer["original"][gui] == patched[gui],
            "Could not verify the 1850 overlay on the map menu.",
        )
        current[gui] = patched[gui]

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
    (backup / "content").rmdir()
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
    (stage / "content").mkdir(parents=True)
    for rel in originals:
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


def steam_user(steam, override):
    """Select a Steam profile by ID or login history."""
    require(steam is not None, "Select the Steam client with --steam-dir.")
    profiles = {
        p.parents[2].name: p.parent.resolve()
        for p in (steam / "userdata").glob(f"*/{APP_ID}/local/settings.lua")
        if p.parents[2].name.isdecimal()
    }
    require(profiles, "Run TF3 normally once first to create a Steam profile.")

    if override:
        require(
            override in profiles,
            "--steam-user must match an existing Steam userdata folder name",
        )
        return profiles[override]

    if len(profiles) == 1:
        return next(iter(profiles.values()))
    # Use Steam's explicit most-recent flag when available. Never guess
    # from modification times or the account that happens to own the
    # install.
    login = steam / "config/loginusers.vdf"
    if login.is_file():
        users = re.findall(
            r'"(\d{17})"\s*\{([^{}]*)\}', login.read_text(encoding="utf-8-sig")
        )
        recent = [
            str(int(uid) & 0xFFFFFFFF)
            for uid, body in users
            if re.search(r'(?i)"MostRecent"\s*"1"', body)
        ]
        if len(recent) == 1 and recent[0] in profiles:
            return profiles[recent[0]]

    raise ValueError(
        "Multiple TF3 profiles. Use --steam-user with the numeric userdata "
        "folder name."
    )


def experimental_settings(steam, user):
    """Plan a profile update without writing to disk."""
    path = steam_user(steam, user) / "settings.lua"
    require(not path.is_symlink(), "Refusing to replace a linked settings.lua")
    original = path.read_bytes()
    pattern = (
        rb"(?m)^[ \t]*experimentalMapFeatures[ \t]*=[ \t]*(true|false)(?=[ "
        rb"\t]*[,;}]|[ \t]*\r?$)"
    )
    matches = list(re.finditer(pattern, original))
    require(
        len(matches) <= 1,
        f"Duplicate experimentalMapFeatures entries in {path}",
    )

    if matches:
        start, end = matches[0].span(1)
        updated = original[:start] + b"true" + original[end:]
    else:
        # Only insert into the game's standard data() table.
        header = re.match(
            rb"(?:\xef\xbb\xbf)?\s*function\s+data\s*\(\s*\)\s*return\s*\{[ "
            rb"\t]*(\r?\n)",
            original,
        )
        require(
            header and b"experimentalMapFeatures" not in original,
            f"Unrecognized settings format in {path}. Enable experimental "
            "map features manually.",
        )
        offset = header.end()
        updated = (
            original[:offset]
            + b"\t\texperimentalMapFeatures = true,"
            + header[1]
            + original[offset:]
        )

    if updated == original:
        print(
            f"Experimental map features already enabled in {path}. No "
            "settings changes needed."
        )
        return None

    print(f"Experimental map features are off or unset in {path}.")
    return path, original, updated


def enable_experimental(change):
    """Back up and atomically update the selected profile."""
    if change is None:
        return

    path, original, updated = change
    ensure_closed()
    with tempfile.TemporaryDirectory(dir=path.parent) as folder:
        temp = Path(folder) / "settings.lua"
        temp.write_bytes(updated)
        shutil.copymode(path, temp)

        with tempfile.NamedTemporaryFile(
            dir=path.parent,
            prefix="settings.lua.egk-",
            suffix=".bak",
            delete=False,
        ) as backup:
            backup.write(original)

        require(
            Path(backup.name).read_bytes() == original,
            "Settings backup verification failed",
        )
        print(f"Settings backup saved to {backup.name}")
        require(
            not path.is_symlink() and path.read_bytes() == original,
            "Settings changed during preparation. Close TF3 and retry.",
        )
        temp.replace(path)

    print(
        f"Enabled experimental map features in {path}. This preference "
        "persists after --restore."
    )


def sandbox_profile(local):
    """Prepare an isolated profile with experimental features."""
    root = xdg("DATA", ".local/share") / "tf3-additional-map-size"
    profile = root / local.parents[1].name
    # Retain saves from single-account releases.
    if (root / "settings.lua").is_file() and len(
        list(local.parents[2].glob(f"*/{APP_ID}/local/settings.lua"))
    ) == 1:
        profile = root

    require(
        not profile.is_symlink() and profile.resolve() != local,
        "Invalid sandbox profile",
    )
    profile.mkdir(parents=True, exist_ok=True)
    settings = profile / "settings.lua"
    require(not settings.is_symlink(), "Unexpected settings symlink")

    if not settings.exists():
        # Reuse display and audio preferences only, never the active mod
        # list.
        source = (local / "settings.lua").read_text(encoding="utf-8")
        prefs = []

        for field, pattern in (
            ("screenMode", r'"[A-Z_]+"'),
            ("windowSize", r"\{\s*-?\d+,\s*-?\d+,?\s*\}"),
            ("masterVolume", r"\d+(?:\.\d+)?"),
        ):
            match = re.search(
                rf"(?m)^\s*{field}\s*=\s*({pattern})\s*,", source
            )
            if match:
                prefs.append(f"{field} = {match[1]}, ")

        settings.write_text(
            "function data()\nreturn { experimentalMapFeatures = true, "
            + "".join(prefs)
            + "uploadCrashDumps = false }\nend\n",
            encoding="utf-8",
        )

    require(
        re.search(
            r"\bexperimentalMapFeatures\s*=\s*true",
            settings.read_text(encoding="utf-8"),
        ),
        f"Enable experimentalMapFeatures in {settings}",
    )
    return profile.resolve()


def memory_budget(available, requested):
    """Select and validate the sandbox memory limit in GiB."""
    limit = (
        requested
        if requested is not None
        else available - max(4, available // 4)
    )
    require(
        8 <= limit <= available,
        f"Sandbox RAM limit must be between 8 and {available} available GiB",
    )
    return limit


def launch_command(tmp, archives, base, steam, args):
    """Build the Linux command for an isolated game session."""
    require(
        sys.platform.startswith("linux"),
        "--sandbox requires native Linux. Use --apply otherwise.",
    )
    ensure_closed()

    for tool in ("bwrap", "setpriv", "systemd-run"):
        require(shutil.which(tool), f"{tool} is required for --sandbox")
    require(
        "--landlock-access"
        in subprocess.check_output(["setpriv", "--help"], text=True),
        "--sandbox needs setpriv with Landlock support",
    )
    require(
        Path("/dev/dri").exists() or Path("/dev/nvidia0").exists(),
        "No GPU accessible",
    )
    require(
        os.access(base.parent / "run.sh", os.X_OK),
        "Native Linux TF3 run.sh not found",
    )
    local = steam_user(steam, args.steam_user)
    available = (
        int(
            re.search(
                r"MemAvailable:\s+(\d+)", Path("/proc/meminfo").read_text()
            )[1]
        )
        // 1048576
    )
    cap = memory_budget(available, args.memory_limit)
    profile = sandbox_profile(local)
    print(
        f"Private profile {profile} | RAM cap {cap} GiB | swap and outgoing "
        "TCP disabled",
        flush=True,
    )
    cmd = [
        "systemd-run",
        "--user",
        "--scope",
        f"--property=MemoryMax={cap}G",
        "--property=MemorySwapMax=0",
        "--",
        "bwrap",
        "--die-with-parent",
        "--unshare-pid",
        "--ro-bind",
        "/",
        "/",
        "--dev-bind",
        "/dev",
        "/dev",
        "--proc",
        "/proc",
    ]
    # Mask TF3's home-based storage and XDG equivalents only inside the
    # sandbox. Missing directories are already inaccessible on the
    # read-only root.
    home = Path.home()
    private = {home / ".cache", xdg("CACHE", ".cache")}

    for parent in (
        home,
        xdg("DATA", ".local/share"),
        xdg("CONFIG", ".config"),
    ):
        private.update(
            (parent / "mod.io", parent / "PDX/SDK/transport_fever_3")
        )

    for path in sorted({p.resolve() for p in private if p.is_dir()}):
        require(
            path != Path("/")
            and all(
                path != p and path not in p.parents
                for p in (home, local, base, profile, tmp)
            ),
            f"Unsafe sandbox mount: {path}",
        )
        cmd.extend(["--tmpfs", str(path)])

    cmd.extend(
        [
            "--bind",
            str(profile),
            str(local),
            "--ro-bind",
            str(tmp / "mod.json"),
            str(base / "mod.json"),
        ]
    )

    for name in archives:
        cmd.extend(
            ["--ro-bind", str(tmp / name), str(base / "content" / name)]
        )

    cmd.extend(
        [
            "--chdir",
            str(base.parent),
            "--setenv",
            "SteamAppId",
            APP_ID,
            "--setenv",
            "SteamGameId",
            APP_ID,
            "setpriv",
            "--landlock-access",
            "net:connect-tcp",
            "./run.sh",
        ]
    )
    return cmd


def main(argv=None, *, presets=CSV):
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
        help="Verify temporary copies only (default)",
    )
    mode.add_argument(
        "--apply",
        action="store_true",
        help=(
            "Install the patch and enable experimental map features by default"
        ),
    )
    mode.add_argument(
        "--restore",
        action="store_true",
        help="Restore verified originals without launching",
    )
    mode.add_argument(
        "--sandbox",
        action="store_true",
        help="Run an isolated Linux session instead",
    )

    parser.add_argument(
        "--game-dir", type=Path, help="TF3 installation directory"
    )
    parser.add_argument(
        "--steam-dir",
        type=Path,
        help="Steam client directory containing steamapps",
    )
    parser.add_argument(
        "--steam-user",
        help="Numeric Steam userdata folder for profile selection",
    )
    features = parser.add_mutually_exclusive_group()
    features.add_argument(
        "--enable-experimental-map-features",
        action="store_true",
        help="Enable the profile setting alone for an existing installation",
    )
    features.add_argument(
        "--disable-experimental-map-features",
        action="store_true",
        help=(
            "Skip settings.lua entirely. Keep custom sizes and any "
            "requested density controls."
        ),
    )

    parser.add_argument(
        "--density-only",
        action="store_true",
        help=(
            "Install only density controls. Skip custom sizes and leave "
            "settings.lua unchanged."
        ),
    )
    parser.add_argument(
        "--memory-limit",
        type=int,
        metavar="GiB",
        help="Sandbox only, override the dynamic budget",
    )
    parser.add_argument(
        "--low-density",
        action="store_true",
        help="Add lower density sliders and starting town/industry caps",
    )

    args = parser.parse_args(argv)
    args.apply = args.apply or args.repatch
    if args.enable_experimental_map_features and args.density_only:
        parser.error("--density-only cannot enable experimental map features")
    if (
        args.enable_experimental_map_features
        or args.disable_experimental_map_features
        or args.density_only
    ) and (args.restore or args.sandbox):
        parser.error(
            "Profile and density-only options cannot accompany --restore or "
            "--sandbox"
        )

    if args.density_only:
        args.low_density = True

    if args.memory_limit is not None and not args.sandbox:
        parser.error("--memory-limit only applies to --sandbox")

    enable = not (
        args.restore
        or args.sandbox
        or args.density_only
        or args.disable_experimental_map_features
    )
    if args.steam_user and not (args.sandbox or enable):
        parser.error(
            "--steam-user requires an operation that selects a Steam profile"
        )

    base, steam = discover(args)
    if args.disable_experimental_map_features and not args.density_only:
        print(
            "Skipping settings.lua. Custom sizes require experimental map "
            "features to be enabled in TF3."
        )

    if enable:
        change = experimental_settings(steam, args.steam_user)

        if (
            args.enable_experimental_map_features
            and not args.apply
            and not args.check
        ):
            if args.low_density:
                parser.error(
                    "Include --apply or --check when combining the profile "
                    "change with --low-density"
                )

            enable_experimental(change)
            return 0

        if not args.apply and change:
            print(
                "Check only. Would back up settings.lua and set "
                "experimentalMapFeatures = true."
            )

    if args.repatch:
        from repatch import repatch

        repatch(base, args, presets)
        if enable:
            enable_experimental(change)
        return 0

    year_backup = base.parent / ".restore-1850-backup"
    if year_backup.exists():
        require(
            not (args.apply or args.restore or args.sandbox),
            "Restore restore_1850_start_year.py first with --restore, then "
            "apply map sizes before 1850.",
        )

    if args.restore:
        restore(base)
        return 0

    check_originals = None
    if (base.parent / BACKUP).exists():
        require(
            not (args.apply or args.sandbox),
            "Backup present. Use --restore before repatching.",
        )
        check_originals, patched, current = verify_backup(base)
        require(
            current == patched,
            "Partial installation. Use --restore before repatching.",
        )
        print(
            "Verified installed patch and backups. Checking the requested "
            "settings on temporary copies."
        )

    originals = {}
    if args.apply:
        ensure_closed()
        originals = file_hashes(
            base,
            [f for f in FILES if args.low_density or f != "content/base.zip"],
        )

    with tempfile.TemporaryDirectory(
        prefix="tf3-sizes-", dir=base.parent if args.apply else None
    ) as folder:
        tmp = Path(folder).resolve()
        archives = prepare(tmp, args, base, check_originals, presets)

        if args.apply:
            install(base, tmp, originals)
            if enable:
                try:
                    enable_experimental(change)
                except (ValueError, OSError):
                    print(
                        "Map patch installed. Retry "
                        "--enable-experimental-map-features alone after "
                        "resolving the error.",
                        file=sys.stderr,
                    )
                    raise

            print("Launch normally through Steam. No sandbox RAM limit.")
        elif args.sandbox:
            return subprocess.run(
                launch_command(tmp, archives, base, steam, args)
            ).returncode
        elif check_originals:
            print(
                "Check only. Use --restore before applying different settings."
            )
        else:
            print(
                "Check only. Use --apply to install or --sandbox to launch "
                "an isolated session."
            )

    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (
        ValueError,
        OSError,
        KeyError,
        IndexError,
        csv.Error,
        zipfile.BadZipFile,
        subprocess.CalledProcessError,
    ) as error:
        sys.exit(f"Cannot apply map settings: {error}")

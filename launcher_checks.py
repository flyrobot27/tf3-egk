"""Exercise EGK against a temporary Steam library without game assets."""

import json
import tempfile
import zipfile
from pathlib import Path

import additional_map_size as maps
import restore_1850_start_year as years


def archive(path, entries):
    """Make a stored ZIP with room for fixed-length menu edits."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(path, "w", zipfile.ZIP_STORED) as target:
        for name, text in entries.items():
            target.writestr(name, text.encode().ljust(16384, b"\n"))


def fixture(steam):
    """Create just the text anchors and metadata the patchers validate."""
    apps = steam / "steamapps"
    game = apps / "common/Transport Fever 3"
    base = game / "base"
    base.mkdir(parents=True)
    (apps / f"appmanifest_{maps.APP_ID}.acf").write_text(
        f'"appid" "{maps.APP_ID}"\n"installdir" "{game.name}"\n',
        encoding="utf-8",
    )
    profile = steam / "userdata/1" / maps.APP_ID / "local/settings.lua"
    profile.parent.mkdir(parents=True)
    profile.write_bytes(b"return {\r\n experimentalMapFeatures = false,\r\n}")
    params = [
        dict(key=key, values=list("abcde"), uiType="Slider", tooltip="")
        for key in maps.DENSITIES
    ]
    for key, values in [
        ("map.size", ["Example"]),
        ("map.format", [f"1:{i}" for i in range(1, 6)]),
    ]:
        params.append(
            dict(
                key=key,
                values=values,
                uiType="ComboBox",
                tooltip="",
                tags=["experimentalMapFeatures"],
            )
        )

    (base / "mod.json").write_text(json.dumps({"params": params}), "utf-8")
    menu = "local function getNumTiles()\nif size == 0 then\n"
    for i in range(5):
        menu += f"if format == {i} then return api.type.Vec2i.new(8, 8) end\n"
    menu += """end
end
local createMap
local settingsCiv :
settings = settingsCiv,
local sChildren = {}
table.insert(sChildren, content_card.ContentCard{
if initialMap and not table_util.deepEquals(
mapPreviewReadyForInputRef:set(nil)
onReady = function(newMap : GameMap,
mapState:set(newMap)
showTownAndIndustryCount = true,
elseif not isMapEditor then
\t\tlocal makeSaveId
"""
    util = """YearParams = {1900, 1910}
yearScriptParam.defaultIndex = 1
new_game_react_util.prepareState = function(
return activeModParams
if not table_util.deepEquals(copy, activeModsParamsState:old()) then
new_game_react_util.searchBuildAndAddScriptParamComp(
\t\tsettings,
\t\tactiveModsParamsState,
\t\t"map.format",
"""
    sliders = "local comp = script_param_util.buildScriptParamCompSimple({"
    archive(
        base / "content/gui.zip",
        {
            maps.MENU: menu,
            maps.MENU_UTIL: util,
            maps.SLIDERS: sliders,
        },
    )
    scales = (
        "level2TownFrequencyFactor = { 0.2, 0.3, 0.4, 0.65, 1.0}\n"
        "level2IndustryDensityFactor = { 2/3, 5/6, 1.0, 6/5, 3/2 }"
    )
    archive(base / "content/base.zip", {maps.SCALES: scales})
    availability = "availability = {yearFrom = 1900, yearTo = 1920}"
    for key, cargoes in years.VEHICLES.items():
        name = key.split("/")[1]
        carrier = "TRAM" if key.startswith("tram/") else "ROAD"
        entries = {}
        for i, cargo in enumerate(cargoes):
            suffix = "_cargo" if i else ""
            entries[f"{name}/{name}{suffix}.mdl"] = (
                f'carrier = "{carrier}",cargoClassesIncluded = {{"{cargo}"}}, '
                + availability
            )
        archive(base / f"content/vehicle/{key}.zip", entries)

    for coach in years.PRIVATE_COACHES:
        model = 'car = {spawnWeight = 1,}, "horse_grp", ' + availability
        archive(
            base / f"content/vehicle/car/{coach}.zip",
            {
                f"{coach}/{coach}.mdl": model,
            },
        )

    return game, profile


def self_test():
    """Apply, check and undo both patches in a disposable folder."""
    print("Testing temporary files only. No TF3 installation is required.")
    with tempfile.TemporaryDirectory(prefix="EGK test ") as folder:
        steam = Path(folder).resolve() / "Demo Steam"
        game, profile = fixture(steam)
        base = game / "base"
        original = maps.file_hashes(base, set(maps.FILES) | set(years.FILES))
        paths = ["--steam-dir", str(steam)]
        maps.main(paths + ["--apply", "--low-density"])
        years.main(paths + ["--apply"])
        params = json.loads((base / "mod.json").read_text("utf-8"))["params"]
        sizes = next(p["values"] for p in params if p["key"] == "map.size")
        if "XXL" not in sizes or b"= true" not in profile.read_bytes():
            raise ValueError("The demo map or profile was not updated.")
        # Simulate a Steam update replacing only the menu archive.
        gui = game / maps.BACKUP / years.GUI
        (base / years.GUI).write_bytes(gui.read_bytes() + b"update")
        original[years.GUI] = maps.digest(base / years.GUI)
        maps.main(paths + ["--repatch", "--low-density"])
        years.main(paths + ["--check"])
        maps.main(paths + ["--check", "--low-density"])
        years.main(paths + ["--restore"])
        maps.main(paths + ["--restore"])
        if maps.file_hashes(base, original) != original:
            raise ValueError("Demo files changed after restoration.")
        if any((game / tool.BACKUP).exists() for tool in (maps, years)):
            raise ValueError("Demo backups were not cleaned up.")

    print("Self-test passed. Both patches restored the demo files exactly.")

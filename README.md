# Transport Fever 3 External Game Kit (EGK)

EGK is a growing collection of standalone Python scripts for the Steam edition of Transport Fever 3. Use either tool on its own or combine them to start a large, sparsely populated map in 1850.

Verified on copies of **Transport Fever 3 build 40464** for Linux 64-bit (Steam Build ID `27439096`). Both patches passed file checks, repatching and restoration after a partial Steam update. In-game behavior and a real Windows installation remain unverified.

| Script | What it adds |
| --- | --- |
| [Additional map sizes](#additional-map-sizes) | Custom dimensions, automatic aspect ratios and optional town and industry limits |
| [Restore the 1850 start year](#restore-the-1850-start-year) | Five earlier starting decades, seven purchasable models and three private coaches |

> [!IMPORTANT]
> EGK modifies files in your Steam installation. Close the game before applying or restoring patches. Keep the backup folders. If Steam has already updated a patched game, see [Repatch after a Steam update](#repatch-after-a-steam-update).

## Windows launcher (test build)

Download **TF3-EGK.exe** from the [Windows prerelease on GitHub](https://github.com/flyrobot27/tf3-egk/releases). The standalone Windows x64 executable includes Python, both patches and the default map sizes. It is unsigned. The source ZIP does not contain the executable.

**Testing without TF3?** Open the launcher and click **Run self-test**. EGK creates a temporary Steam library with synthetic files, applies both patches, verifies their backups and checks that restoration recovers the original bytes. It leaves your Steam profile and real game files alone. This checks the launcher and packaging. A Windows TF3 installation is still needed to confirm game compatibility.

1. Close TF3. Confirm the detected game folder or browse to the folder containing `base`. Use **Steam options** to specify the Steam client or numeric userdata folder if needed.
2. Choose your patches and click **Check**. Review the log before clicking **Apply**. To keep your existing `settings.lua` untouched, clear **Enable experimental maps**.
3. Click **Launch via Steam** to play. Launching never applies patches automatically.

After a Steam update, select all previously installed patches and click **Repatch**. Use **Restore** to remove patches. The launcher restores the year patch first. Map sizes and density controls share a backup and restore together. The experimental map preference persists after restoration.

To customize the presets, put a copy of [map_sizes.csv](map_sizes.csv) beside the executable. Delete that copy to return to the bundled presets on the next installation.

<details>
<summary>Build the launcher locally on Windows</summary>

With 64-bit Python 3.12 and Tk installed, run these commands in PowerShell from the source folder.

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install pyinstaller==6.22.3
.\.venv\Scripts\python.exe -m unittest -v test_launcher
.\.venv\Scripts\python.exe -m PyInstaller --noconfirm --clean --onefile --windowed --name TF3-EGK --add-data "map_sizes.csv:." launcher.py
```

Open `dist\TF3-EGK.exe` and run the self-test. The [Windows workflow](.github/workflows/windows.yml) builds the same executable and tests it on a Windows runner. Only beta tags such as `v0.4-beta.2` publish a prerelease with the executable and its SHA-256 checksum.

</details>

## TL;DR

### Command line

**Larger maps, lower density controls and an 1850 start** — Close TF3 and open a terminal in the EGK folder. With Python 3.9 or newer and neither patch installed, paste this command to apply both in order.

```sh
python3 additional_map_size.py --apply --low-density && python3 restore_1850_start_year.py --apply
```

Launch TF3 through Steam and open **New Game**. Choose **XXL**, set town and industry density to **Minimal**, then select **1850**. The scripts unlock these choices and leave the selections to you.

**For a smaller setup**, choose one of these commands instead.

| What you want | Command |
| --- | --- |
| Larger maps only | `python3 additional_map_size.py --apply` |
| Larger maps with lower density options and starting caps | `python3 additional_map_size.py --apply --low-density` |
| Density options and caps with stock map sizes | `python3 additional_map_size.py --apply --density-only` |
| Earlier start years and horse-drawn vehicles only | `python3 restore_1850_start_year.py --apply` |

Larger maps enable experimental map features by default. If you already enabled them and want EGK to leave `settings.lua` untouched, add `--disable-experimental-map-features` to the map command.

**After a Steam update** with the combined setup above, run this single command. It includes the installed 1850 patch.

```sh
python3 additional_map_size.py --repatch --low-density
```

**To undo both patches**, close TF3 and restore them in reverse order. The experimental map preference stays enabled.

```sh
python3 restore_1850_start_year.py --restore && python3 additional_map_size.py --restore
```

## Getting started

Download the repository and open a terminal in the folder containing the scripts. You need **Python 3.9 or newer** and write access to the game directory. Both scripts use only the Python standard library. On Windows, you can replace `python3` with `py -3`.

Run these checks to confirm that the scripts find the game and recognize its files. Neither command changes the installation.

```sh
python3 additional_map_size.py --check --low-density
python3 restore_1850_start_year.py --check
```

If discovery fails, append `--game-dir "/path/to/Transport Fever 3"` to the command. Choose the folder containing `base`. Alternatively, use `--steam-dir` to specify the Steam client folder containing `steamapps`.

### Using both scripts

Both scripts change the New Game menu. **Apply map sizes first and restore the start year first.** If you already installed the year patch on its own, restore it before adding map sizes.

```sh
python3 additional_map_size.py --apply --low-density
python3 restore_1850_start_year.py --apply
```

Launch the game normally through Steam. Open New Game and check the selected size and year.

[![New Game settings showing an XXL tropical map in 1:1 format, both density sliders set to Minimal, and a start year of 1860](docs/images/new-game-settings.png)](docs/images/new-game-settings.png)

*With both scripts enabled and starting caps left blank, this preview shows 11 towns and 9 industries. Select the screenshot to view it at full resolution.*

To remove both patches, close the game and run these commands in order.

```sh
python3 restore_1850_start_year.py --restore
python3 additional_map_size.py --restore
```

## Additional map sizes

[additional_map_size.py](additional_map_size.py) reads [map_sizes.csv](map_sizes.csv) from the same directory. **By default, `--apply` enables experimental map features** so the new sizes appear in New Game. Close TF3 before applying the patch.

```sh
python3 additional_map_size.py --check
python3 additional_map_size.py --apply
```

### Experimental map features

If you manage `settings.lua` yourself, use `--disable-experimental-map-features` to skip reading or modifying the file. This leaves the current setting intact. Custom map sizes still install, and you can add `--low-density` independently.

```sh
python3 additional_map_size.py --apply --disable-experimental-map-features
```

Make sure `experimentalMapFeatures` is already `true` for custom sizes to appear in New Game.

If the map patch is already installed, run this command on its own. It also works with the 1850 patch installed.

```sh
python3 additional_map_size.py --enable-experimental-map-features
```

Both the standalone flag and the default installation set `experimentalMapFeatures = true` in `Steam/userdata/<account>/3493540/local/settings.lua`. EGK prints the selected path and saves a backup beside the file before changing it. If the setting is already enabled, EGK leaves the file alone. Use `--steam-user <numeric-folder>` to select a specific Steam profile.

`--check` previews the setting change without writing to your profile. The preference stays enabled after `--restore`. To turn it off, close TF3 and set `experimentalMapFeatures = false` in the same file.

### Custom presets

The CSV specifies the display name and the side length of a square in kilometres. EGK includes these presets.

```csv
name,dimension_km
XXL,32.768
XXXL,40.960
Maximus,44.544
```

Append rows to preserve existing menu indices. The script rounds dimensions to a 256 m grid and reports skipped entries, including duplicate names or sizes that match built-in or earlier presets. Run `--check` to see the actual dimensions and area of each generated format.

The script calculates rectangular alternatives up to 1:5 while keeping the area close to the square preset. It limits each side to 65 km and enforces a community-reported ceiling of 2,000 km². On the grid, the longest side is 64.768 km. The Maximus 1:2 option measures 31.488 × 63.488 km.

> [!WARNING]
> Large maps can exhaust memory or fail to load even within these limits. Try XXL before moving to XXXL or Maximus. Normal Steam launches have no memory cap imposed by EGK.

### Optional density controls

Use `--apply --low-density` for custom map sizes and density controls together. For **density controls only**, run the following command.

```sh
python3 additional_map_size.py --apply --density-only
```

This skips `map_sizes.csv` and leaves both the stock map sizes and your existing experimental map setting unchanged.

Under **New Game → Civilization**, Very sparse and Minimal use half and one quarter of the Sparse density respectively. Set starting town and industry caps independently. Leave a cap blank or enter `0` for unlimited. Press Enter or leave the field to refresh.

Low caps can leave production chains incomplete. Industry Target Density controls subsequent spawning.

### Changing settings and testing

Run `python3 additional_map_size.py --restore` before changing the CSV or installation flags, then check and apply again. If both tools are installed, follow the [combined restore order](#using-both-scripts).

On Linux, `--sandbox` launches an isolated session with separate saves and no mod.io integration. Use it with the map patch uninstalled. Run `python3 additional_map_size.py --help` for the Steam user and memory options.

## Restore the 1850 start year

[restore_1850_start_year.py](restore_1850_start_year.py) extends the New Game slider from **1850 to 2020** in ten-year steps. The default for a fresh configuration stays at 1900. Existing slider indices shift by five positions, so confirm the year before starting.

```sh
python3 restore_1850_start_year.py --check
python3 restore_1850_start_year.py --apply
```

### Upgrading an existing 1850 installation

Earlier EGK versions left private traffic without a vehicle before 1900. When a resident needed a car, the simulation could crash in `SimPersonSystem::GetRandomModelIdCar` with `!fileNames.empty()`. The updated script makes three horse-drawn coaches available to residents from 1850.

Close TF3 and use the **updated** script for both commands. Leave the map-size patch installed if you applied it first.

```sh
python3 restore_1850_start_year.py --restore && python3 restore_1850_start_year.py --apply
```

### Vehicle availability

The script moves the following models’ availability dates to 1850 and preserves their original retirement dates.

| Service | Vehicles | Original introduction years |
| --- | --- | --- |
| Private traffic | Horse-drawn coaches `coach_01`, `coach_02`, `coach_03` | 1900 |
| Road passengers | Droshky, American Post Coach | 1892, 1896 |
| General freight | Small Horse Cart, Medium Horse Cart | 1885, 1893 |
| Liquid freight | Barrel Horse Cart | 1907 |
| Tram passengers and freight | Double Horse Tram, Double Horse Cargo Tram | 1890, 1890 |

Private coaches are used by residents and do not appear in the purchase menu. The patch changes the menu and vehicle definitions. Infrastructure and industry dates stay unchanged. The file checks verify the models’ availability dates. In-game purchasing still needs confirmation.

To remove only this patch, run `python3 restore_1850_start_year.py --restore`. Any map-size patch installed first remains in place.

## Repatch after a Steam update

Wait for Steam to finish updating, close TF3 and keep the existing EGK backups. Download the complete EGK source folder, including `repatch.py` and both scripts, or use **Repatch** in the Windows launcher. For a fresh installation without backups, use **Apply**.

| Installed setup | Command |
| --- | --- |
| Larger maps | `python3 additional_map_size.py --repatch` |
| Larger maps with density controls and caps | `python3 additional_map_size.py --repatch --low-density` |
| Density controls with stock sizes | `python3 additional_map_size.py --repatch --density-only` |
| 1850 alone | `python3 restore_1850_start_year.py --repatch` |

Any map command above automatically reapplies 1850 if its backup exists. The two patches share the game menu, so run the map command once. Repeat your desired map options and use the same CSV. Omitting `--low-density` selects larger maps alone. Add `--disable-experimental-map-features` to skip editing the Steam profile.

EGK checks the old backups, removes known patch layers on temporary copies, then rebuilds the selected patches. Files that Steam replaced become the new restore targets. EGK checks file structure but cannot distinguish a Steam update from a compatible third-party edit. Only use this mode after a known update. Allow several GB of free space in the game folder.

If validation fails, keep the backups and check the reported error. Avoid copying an old menu archive over a newer build.

## Backups and recovery

Each tool stores its backups in the game installation folder. The map tool uses `.additional-map-size-backup` and the year tool uses `.restore-1850-backup`.

If a script reports an unexpected file change, keep the backups and check whether Steam or another tool modified the game. Restoration stops when a file matches neither its original nor its patched checksum. A successful file check cannot guarantee compatibility with a new game build.

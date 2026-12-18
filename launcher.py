"""Windows front end for the standalone Transport Fever 3 EGK scripts."""

import contextlib
import io
import os
import queue
import sys
import threading
import tkinter as tk
import traceback
from argparse import Namespace
from dataclasses import dataclass
from pathlib import Path
from tkinter import filedialog, messagebox, ttk
from tkinter.scrolledtext import ScrolledText

import additional_map_size as maps
import restore_1850_start_year as years
from launcher_checks import self_test


def presets_file():
    """Prefer the user's optional CSV alongside the Windows executable."""
    if getattr(sys, "frozen", False):
        external = Path(sys.executable).with_name("map_sizes.csv")
        if external.is_file():
            return external
    return maps.CSV


@dataclass(frozen=True)
class Selection:
    """Capture all widget values before starting the worker thread."""

    game: Path
    sizes: bool
    density: bool
    experimental: bool
    early: bool
    account: str = ""
    steam: str = ""

    def run(self, action):
        """Run the selected patches in layer order."""
        if not (self.sizes or self.density or self.early):
            raise ValueError("Select at least one patch.")
        if not (self.game / "base/mod.json").is_file():
            raise ValueError("Select the TF3 folder containing base/mod.json.")

        paths = ["--game-dir", str(self.game)]
        if self.steam:
            paths += ["--steam-dir", self.steam]
        have_maps = (self.game / maps.BACKUP).exists()
        have_year = (self.game / years.BACKUP).exists()
        use_maps = self.sizes or self.density

        if action == "restore":
            if use_maps and have_maps and have_year and not self.early:
                raise ValueError("Restore the 1850 patch first.")
            if not (use_maps and have_maps or self.early and have_year):
                raise ValueError("No backup found for the selected patches.")
            if self.early and have_year:
                years.main(paths + ["--restore"])
            if use_maps and have_maps:
                maps.main(paths + ["--restore"])
            return

        if action not in ("check", "apply", "repatch"):
            raise ValueError("Unknown action.")
        if action == "apply":
            if use_maps and have_year:
                raise ValueError(
                    "Restore the 1850 patch before changing maps."
                )
            if (use_maps and have_maps) or (self.early and have_year):
                raise ValueError(
                    "A selected patch already has a backup. Restore it "
                    "before reapplying or deselect it."
                )

        options = paths.copy()
        if self.sizes:
            if self.density:
                options.append("--low-density")
            if not self.experimental:
                options.append("--disable-experimental-map-features")
            elif self.account:
                options += ["--steam-user", self.account]
            print(f"Presets: {presets_file()}")
        elif self.density:
            options.append("--density-only")

        if action == "repatch":
            if (use_maps, self.early) != (have_maps, have_year):
                raise ValueError(
                    "Select all installed patches for Repatch. Use Apply "
                    "for new patches."
                )
            if use_maps:
                maps.main(options + ["--repatch"], presets=presets_file())
            else:
                years.main(paths + ["--repatch"])
            return

        # Check both sets of files before writing either patch.
        if use_maps:
            maps.main(options + ["--check"], presets=presets_file())
        if self.early:
            years.main(paths + ["--check"])
        if action == "apply":
            if use_maps:
                maps.main(options + ["--apply"], presets=presets_file())
            if self.early:
                years.main(paths + ["--apply"])


class Launcher:
    """Keep archive checks off the Windows UI thread."""

    def __init__(self, root):
        """Create the installation form, status bar and operation log."""
        self.root = root
        root.title("Transport Fever 3  •  External Game Kit")
        root.protocol("WM_DELETE_WINDOW", self.close)
        self.busy = False
        self.results = queue.Queue()
        self.game = tk.StringVar()
        self.steam = tk.StringVar()
        self.account = tk.StringVar()
        self.status = tk.StringVar(value="Ready")
        self.sizes = tk.BooleanVar(value=True)
        self.density = tk.BooleanVar(value=True)
        self.experimental = tk.BooleanVar(value=True)
        self.early = tk.BooleanVar(value=True)
        self.controls = []

        box = ttk.Frame(root, padding=18)
        box.pack(fill="both", expand=True)
        ttk.Label(
            box, text="External Game Kit", font=("Segoe UI", 17, "bold")
        ).pack(anchor="w")
        ttk.Label(
            box, text="Transport Fever 3    /    Steam for Windows"
        ).pack(anchor="w", pady=(0, 12))
        self.folder_row(box, "Game folder", self.game)
        self.advanced = ttk.Frame(box)
        self.folder_row(self.advanced, "Steam folder", self.steam)
        row = ttk.Frame(self.advanced)
        row.pack(fill="x")
        ttk.Label(row, text="Steam user", width=14).pack(side="left")
        entry = ttk.Entry(row, textvariable=self.account, width=18)
        entry.pack(side="left")
        self.controls.append(entry)
        ttk.Label(row, text="Optional numeric userdata folder name").pack(
            side="left", padx=8
        )
        self.toggle = self.button(
            box, "Steam options…", self.toggle_options, side=None
        )
        self.toggle.pack(anchor="w", pady=(4, 8))

        patches = ttk.LabelFrame(box, text="Patches", padding=10)
        patches.pack(fill="x")
        for variable, label in [
            (self.sizes, "Additional map sizes from map_sizes.csv"),
            (self.experimental, "Enable experimental maps in settings.lua"),
            (
                self.density,
                "Lower densities and starting town / industry caps",
            ),
            (self.early, "1850 starts, starter vehicles and private coaches"),
        ]:
            widget = ttk.Checkbutton(
                patches, text=label, variable=variable, command=self.refresh
            )
            widget.pack(
                anchor="w",
                padx=24 if variable is self.experimental else 0,
                pady=2,
            )
            if variable is self.experimental:
                self.preference = widget
            self.controls.append(widget)

        actions = ttk.Frame(box)
        actions.pack(fill="x", pady=12)
        for label, action in [
            ("Check", "check"),
            ("Apply", "apply"),
            ("Repatch", "repatch"),
            ("Restore", "restore"),
        ]:
            self.button(actions, label, lambda a=action: self.start(a))
        self.button(actions, "Launch via Steam", self.launch, "right")

        self.log = ScrolledText(
            box,
            wrap="word",
            width=74,
            height=9,
            state="disabled",
            font=("Consolas", 10),
            relief="solid",
            borderwidth=1,
            background="#162435",
            foreground="#ebf3fa",
            padx=10,
            pady=8,
        )
        self.log.pack(fill="both", expand=True)
        footer = ttk.Frame(box)
        footer.pack(fill="x", pady=(10, 0))
        self.button(
            footer, "Run self-test", lambda: self.start("test"), "right"
        )
        ttk.Label(footer, textvariable=self.status).pack(side="left")
        self.progress = ttk.Progressbar(
            footer, mode="indeterminate", length=90
        )
        root.update_idletasks()
        root.minsize(root.winfo_reqwidth(), root.winfo_reqheight() - 85)

    def button(self, parent, label, command, side="left"):
        """Register buttons so no second job can run during an update."""
        button = ttk.Button(parent, text=label, command=command)
        if side:
            button.pack(side=side, padx=(0, 5))
        self.controls.append(button)
        return button

    def folder_row(self, parent, label, variable):
        """Accept a manually chosen library or installation path."""
        row = ttk.Frame(parent)
        row.pack(fill="x", pady=3)
        ttk.Label(row, text=label, width=14).pack(side="left")
        entry = ttk.Entry(row, textvariable=variable)
        entry.pack(side="left", expand=True, fill="x", padx=(0, 6))
        self.controls.append(entry)

        def browse():
            path = filedialog.askdirectory(title=label, mustexist=True)
            if path:
                variable.set(path)

        self.button(row, "Browse…", browse)

    def toggle_options(self):
        """Show optional Steam path and profile overrides."""
        if self.advanced.winfo_manager():
            self.advanced.pack_forget()
        else:
            self.advanced.pack(fill="x", before=self.toggle)

    def refresh(self):
        """Leave the experimental preference alone for density-only use."""
        self.preference.configure(
            state="normal" if self.sizes.get() else "disabled"
        )

    def show(self, text):
        """Show the latest operation's output, including script warnings."""
        self.log.configure(state="normal")
        self.log.delete("1.0", "end")
        self.log.insert("1.0", text)
        self.log.see("end")
        self.log.configure(state="disabled")

    def detect(self):
        """Start normally even on PCs where TF3 is not installed."""
        try:
            with contextlib.redirect_stdout(io.StringIO()):
                base, client = maps.discover(
                    Namespace(game_dir=None, steam_dir=None)
                )
            self.game.set(str(base.parent))
            if client:
                self.steam.set(str(client))
            self.show(
                "Steam installation detected. Close TF3 before making "
                "changes.\nCheck validates files without installing patches."
            )
        except (OSError, ValueError) as exc:
            self.show(
                f"{exc}\n\nBrowse to your game folder, or run the self-test "
                "without installing Transport Fever 3."
            )

    def start(self, action):
        """Confirm installation changes and start a single background job."""
        if self.busy:
            return
        selection = Selection(
            Path(self.game.get().strip()),
            self.sizes.get(),
            self.density.get(),
            self.experimental.get(),
            self.early.get(),
            self.account.get().strip(),
            self.steam.get().strip(),
        )
        if action != "test" and not self.game.get().strip():
            messagebox.showinfo("Select TF3", "Choose a game folder first.")
            return
        if action in ("apply", "restore", "repatch"):
            notice = "Close TF3 first. EGK verifies backups before restoring."
            if action == "repatch":
                notice += (
                    "\nOnly continue after Steam has finished updating. "
                    "Changed files become the new restore baseline."
                )
            if action == "restore":
                notice += (
                    "\nMap sizes and density restore together. The Steam "
                    "profile preference stays unchanged."
                )
            elif selection.sizes and selection.experimental:
                notice += (
                    "\nThis also enables experimental maps in settings.lua."
                )
            if not messagebox.askokcancel(
                action.title() + " selected patches?",
                f"{selection.game}\n\n{notice}",
            ):
                return

        self.busy = True
        for widget in self.controls:
            widget.configure(state="disabled")
        self.progress.pack(side="left", padx=10)
        self.progress.start()
        self.status.set("Working…")
        self.show("Please wait while EGK processes the selected files.")
        threading.Thread(target=self.worker, args=(action, selection)).start()
        self.root.after(100, self.poll)

    def worker(self, action, selection):
        """Collect console output from both scripts for the windowed build."""
        stream = io.StringIO()
        with (
            contextlib.redirect_stdout(stream),
            contextlib.redirect_stderr(stream),
        ):
            try:
                if action == "test":
                    self_test()
                else:
                    selection.run(action)
                result = {
                    "test": "Self-test passed",
                    "check": "Check passed",
                    "apply": "Applied",
                    "restore": "Restored",
                    "repatch": "Repatched",
                }[action]
            except (Exception, SystemExit) as exc:
                result = "Operation stopped"
                print(f"\n{exc}")
                if not isinstance(exc, (OSError, ValueError, SystemExit)):
                    traceback.print_exc()
        self.results.put((result, stream.getvalue()))

    def poll(self):
        """Publish the worker result only on the Tk main thread."""
        try:
            status, text = self.results.get_nowait()
        except queue.Empty:
            self.root.after(100, self.poll)
            return

        self.busy = False
        self.progress.stop()
        self.progress.pack_forget()
        self.status.set(status)
        self.show(text)
        for widget in self.controls:
            widget.configure(state="normal")
        self.refresh()

    def launch(self):
        """Start normally via Steam without applying any changes."""
        try:
            os.startfile(f"steam://rungameid/{maps.APP_ID}")
        except OSError as exc:
            messagebox.showerror("Could not start Steam", str(exc))

    def close(self):
        """Prevent closing the window during a patch operation."""
        if not self.busy:
            self.root.destroy()
        else:
            self.status.set("Wait for this operation to finish.")


def main():
    """Run the interface or smoke-test the packaged application in CI."""
    root = tk.Tk()
    if sys.argv[1:] == ["--self-test"]:
        root.withdraw()
        app = Launcher(root)
        app.start("test")

        def finish():
            if app.busy:
                root.after(100, finish)
            else:
                root.destroy()

        root.after(100, finish)
        root.mainloop()
        return int(app.status.get() != "Self-test passed")

    app = Launcher(root)
    app.detect()
    root.mainloop()
    return 0


if __name__ == "__main__":
    sys.exit(main())

"""Desktop front end for the converter — a small Tkinter window.

Deliberately stdlib only: Tkinter ships with Python, so the PyInstaller bundle
stays simple and there is no native extension to go missing inside the ``.app``.
That rules out true drag-and-drop (which needs ``tkinterdnd2``), so maps are
added with a file picker, from the command line, or by opening a map *with*
the app — macOS delivers those through the ``::tk::mac::OpenDocument`` event,
which is wired up below.

Run with ``python -m unreal2unity.gui`` or, once bundled, by opening the app.
"""

from __future__ import annotations

import os
import queue
import subprocess
import sys
import threading
import traceback

try:
    import tkinter as tk
    from tkinter import filedialog, messagebox, ttk
except ImportError as exc:                                   # pragma: no cover
    raise SystemExit(
        "unreal2unity's GUI needs Tkinter, which is missing from this Python.\n"
        "On macOS, install Python from python.org or `brew install python-tk`."
    ) from exc

from . import __version__, convert, convert_file
from .t3d import MapFormatError

MAP_FILETYPES = [
    ("Unreal maps", "*.unr *.unl *.t3d"),
    ("Unreal packages", "*.unr *.unl"),
    ("Unreal text exports", "*.t3d"),
    ("All files", "*.*"),
]


class ConverterApp:
    def __init__(self, root: tk.Tk):
        self.root = root
        self.map_path: str | None = None
        self.out_dir: str | None = None
        self.last_output: str | None = None
        self.messages: queue.Queue = queue.Queue()
        self.running = False

        root.title("Unreal → Unity Map Converter")
        root.minsize(620, 460)
        self._build()
        root.after(100, self._drain)

    # ---- layout ---------------------------------------------------------
    def _build(self) -> None:
        pad = {"padx": 12, "pady": 6}
        frame = ttk.Frame(self.root)
        frame.pack(fill="both", expand=True)
        frame.columnconfigure(1, weight=1)

        row = 0
        ttk.Label(frame, text="Map", width=10).grid(row=row, column=0, sticky="w", **pad)
        self.map_label = ttk.Label(frame, text="No map chosen", foreground="#777")
        self.map_label.grid(row=row, column=1, sticky="we", **pad)
        ttk.Button(frame, text="Add map…", command=self.choose_map).grid(
            row=row, column=2, sticky="e", **pad)

        row += 1
        ttk.Label(frame, text="Output", width=10).grid(row=row, column=0, sticky="w", **pad)
        self.out_label = ttk.Label(frame, text="(next to the map)", foreground="#777")
        self.out_label.grid(row=row, column=1, sticky="we", **pad)
        ttk.Button(frame, text="Choose…", command=self.choose_out).grid(
            row=row, column=2, sticky="e", **pad)

        row += 1
        options = ttk.LabelFrame(frame, text="Options")
        options.grid(row=row, column=0, columnspan=3, sticky="we", padx=12, pady=8)
        options.columnconfigure(3, weight=1)

        ttk.Label(options, text="Scale (Unreal units per metre)").grid(
            row=0, column=0, sticky="w", padx=8, pady=6)
        self.scale_var = tk.StringVar(value=str(convert.DEFAULT_UU_PER_METRE))
        ttk.Entry(options, textvariable=self.scale_var, width=8).grid(
            row=0, column=1, sticky="w", pady=6)
        ttk.Label(options, text="lower = bigger level", foreground="#777").grid(
            row=0, column=2, sticky="w", padx=8)

        self.textures_var = tk.BooleanVar(value=True)
        ttk.Checkbutton(options, text="Extract textures and materials",
                        variable=self.textures_var).grid(
            row=1, column=0, columnspan=2, sticky="w", padx=8, pady=2)

        self.package_var = tk.BooleanVar(value=True)
        ttk.Checkbutton(options, text="Write a .unitypackage",
                        variable=self.package_var).grid(
            row=2, column=0, columnspan=2, sticky="w", padx=8, pady=2)

        ttk.Label(options, text="Extra textures folder").grid(
            row=3, column=0, sticky="w", padx=8, pady=6)
        self.texdir_var = tk.StringVar(value="")
        ttk.Entry(options, textvariable=self.texdir_var).grid(
            row=3, column=1, columnspan=2, sticky="we", pady=6)
        ttk.Button(options, text="…", width=3, command=self.choose_texdir).grid(
            row=3, column=3, sticky="w", padx=(4, 8))

        row += 1
        buttons = ttk.Frame(frame)
        buttons.grid(row=row, column=0, columnspan=3, sticky="we", padx=12)
        self.convert_button = ttk.Button(buttons, text="Convert",
                                         command=self.start, state="disabled")
        self.convert_button.pack(side="left")
        self.reveal_button = ttk.Button(buttons, text="Show output",
                                        command=self.reveal, state="disabled")
        self.reveal_button.pack(side="left", padx=8)
        self.progress = ttk.Progressbar(buttons, mode="indeterminate", length=160)
        self.progress.pack(side="right")

        row += 1
        frame.rowconfigure(row, weight=1)
        log_frame = ttk.Frame(frame)
        log_frame.grid(row=row, column=0, columnspan=3, sticky="nsew", padx=12, pady=10)
        log_frame.rowconfigure(0, weight=1)
        log_frame.columnconfigure(0, weight=1)
        self.log = tk.Text(log_frame, height=12, wrap="word", state="disabled",
                           font=("Menlo", 11))
        self.log.grid(row=0, column=0, sticky="nsew")
        bar = ttk.Scrollbar(log_frame, command=self.log.yview)
        bar.grid(row=0, column=1, sticky="ns")
        self.log.configure(yscrollcommand=bar.set)

        self._say(f"unreal2unity {__version__}")
        self._say("Choose a UT99 .unr package or a .t3d export, then Convert.")

    # ---- helpers --------------------------------------------------------
    def _say(self, text: str) -> None:
        self.log.configure(state="normal")
        self.log.insert("end", text + "\n")
        self.log.see("end")
        self.log.configure(state="disabled")

    def _drain(self) -> None:
        """Pump messages from the worker thread onto the Tk main loop."""
        try:
            while True:
                kind, payload = self.messages.get_nowait()
                if kind == "log":
                    self._say(payload)
                elif kind == "done":
                    self._finish(payload)
        except queue.Empty:
            pass
        self.root.after(100, self._drain)

    def set_map(self, path: str) -> None:
        if not path:
            return
        self.map_path = path
        self.map_label.configure(text=os.path.basename(path), foreground="")
        self.convert_button.configure(state="normal")
        self._say(f"Map: {path}")

    # ---- actions --------------------------------------------------------
    def choose_map(self) -> None:
        path = filedialog.askopenfilename(title="Choose an Unreal map",
                                          filetypes=MAP_FILETYPES)
        self.set_map(path)

    def choose_out(self) -> None:
        path = filedialog.askdirectory(title="Choose an output folder")
        if path:
            self.out_dir = path
            self.out_label.configure(text=path, foreground="")

    def choose_texdir(self) -> None:
        path = filedialog.askdirectory(title="Folder containing .utx texture packages")
        if path:
            self.texdir_var.set(path)

    def reveal(self) -> None:
        if not self.last_output:
            return
        if sys.platform == "darwin":
            subprocess.run(["open", self.last_output], check=False)
        elif os.name == "nt":                                # pragma: no cover
            os.startfile(self.last_output)                   # noqa: S606
        else:                                                # pragma: no cover
            subprocess.run(["xdg-open", self.last_output], check=False)

    def start(self) -> None:
        if self.running or not self.map_path:
            return
        try:
            scale = float(self.scale_var.get())
            if scale <= 0:
                raise ValueError
        except ValueError:
            messagebox.showerror("Unreal → Unity",
                                 "Scale must be a positive number, e.g. 43.33.")
            return

        out_dir = self.out_dir or os.path.join(
            os.path.dirname(self.map_path),
            os.path.splitext(os.path.basename(self.map_path))[0] + "_unity")

        self.running = True
        self.convert_button.configure(state="disabled")
        self.reveal_button.configure(state="disabled")
        self.progress.start(12)
        self._say("")
        self._say(f"Converting → {out_dir}")

        texture_dirs = [self.texdir_var.get()] if self.texdir_var.get() else []
        thread = threading.Thread(
            target=self._work,
            args=(self.map_path, out_dir, scale, self.textures_var.get(),
                  texture_dirs, self.package_var.get()),
            daemon=True)
        thread.start()

    def _work(self, map_path, out_dir, scale, with_textures, texture_dirs, package):
        try:
            scene = convert_file(map_path, out_dir, uu_per_metre=scale,
                                 with_textures=with_textures,
                                 texture_dirs=texture_dirs,
                                 unity_package=package)
            self.messages.put(("done", (out_dir, scene, None)))
        except MapFormatError as exc:
            self.messages.put(("done", (out_dir, None, str(exc))))
        except Exception:                                    # pragma: no cover
            self.messages.put(("done", (out_dir, None, traceback.format_exc())))

    def _finish(self, payload) -> None:
        out_dir, scene, error = payload
        self.running = False
        self.progress.stop()
        self.convert_button.configure(state="normal")

        if error is not None:
            self._say("")
            self._say("Conversion failed:")
            for line in error.strip().splitlines():
                self._say("  " + line)
            messagebox.showerror("Unreal → Unity", error.strip().splitlines()[-1])
            return

        counts = scene["meta"]["counts"]
        title = scene["meta"].get("title") or "(untitled)"
        self._say(f"Converted {title!r}")
        for label, key in (("brushes", "brushes"), ("lights", "lights"),
                           ("player starts", "player_starts"),
                           ("teleporters", "teleporters"), ("pickups", "pickups"),
                           ("sky brushes", "sky_brushes"), ("textures", "textures")):
            if counts.get(key):
                self._say(f"    {label:<15}{counts[key]}")

        missing = scene["meta"].get("textures_missing") or {}
        if missing:
            total = sum(len(v) for v in missing.values())
            self._say(f"    {total} texture(s) not found: "
                      + ", ".join(f"{k} ({len(v)})" for k, v in list(missing.items())[:4]))

        package = scene.get("unity_package")
        if package:
            self._say("")
            self._say(f"Unity package: {package}")
            self._say("  In Unity: double-click it, Import, then")
            self._say("  Tools → Unreal2Unity → Import scene.json…")
        self.last_output = out_dir
        self.reveal_button.configure(state="normal")


def main(argv=None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    root = tk.Tk()
    app = ConverterApp(root)

    # macOS: opening a map with the app, or dropping one on its Dock icon.
    def _open_document(*paths):                              # pragma: no cover
        for path in paths:
            app.set_map(path)
            break
    try:                                                     # pragma: no cover
        root.createcommand("::tk::mac::OpenDocument", _open_document)
    except tk.TclError:
        pass

    for arg in argv:
        if os.path.isfile(arg):
            app.set_map(arg)
            break

    root.mainloop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

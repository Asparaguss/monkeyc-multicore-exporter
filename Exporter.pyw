"""Small Windows front end for the adjacent export.py. No settings are saved."""
import os
from pathlib import Path
import queue
import re
import runpy
import subprocess
import sys
import threading
import tkinter as tk
from tkinter import filedialog, ttk
from tkinter.scrolledtext import ScrolledText

TOOL = Path(__file__).resolve().with_name("export.py")


driver = runpy.run_path(str(TOOL))


def command(values, plan, sdk=None):
    files = [Path(s.strip()) for s in values["Project"].split(";") if s.strip()]
    if not files or not all(p.is_file() for p in files):
        raise ValueError("Choose your project's monkey.jungle file.")
    python = Path(sys.executable).with_name("python.exe")
    if not python.is_file():
        python = Path(sys.executable)
    args = [str(python), "-I", "-X", "utf8", "-u", str(TOOL)]
    if sdk:
        args.extend(["--sdk", str(sdk)])
    for p in files:
        args.extend(["-f", str(p.resolve())])
    if values["JDK folder"]:
        args.extend(["--java-home", str(Path(values["JDK folder"]).resolve())])
    for key, flag in [("Workers", "-j"), ("Type check", "-l"), ("Optimize", "-O")]:
        value = values[key].strip()
        if value and value != "Auto":
            if key == "Workers" and (not value.isdecimal() or int(value) < 1):
                raise ValueError("Use Auto or a positive worker count.")
            args.extend([flag, value])
    if plan:
        args.append("--plan")
    else:
        key, out = Path(values["Signing key"]), Path(values["Save as"])
        if not key.is_file():
            raise ValueError("Choose your private DER signing key.")
        if out.suffix != ".iq" or not out.parent.is_dir() or out.exists():
            raise ValueError("Choose a new .iq file in an existing folder.")
        args.extend(["-y", str(key.resolve()), "-o", str(out.absolute())])
    return args, files[0].resolve().parent


class Exporter:
    def __init__(self, root):
        self.root = root
        root.title("MonkeyC Multicore Exporter")
        root.columnconfigure(0, weight=1)
        root.rowconfigure(0, weight=1)
        root.protocol("WM_DELETE_WINDOW", self.close)
        self.events = queue.Queue()
        self.busy = False
        self.fields, self.controls = {}, []
        frame = ttk.Frame(root, padding=14)
        frame.grid(sticky="nsew")
        frame.columnconfigure(1, weight=1)
        ttk.Label(frame, text="Connect IQ  /  Export app", font=("Segoe UI", 13, "bold")).grid(
            row=0, column=0, columnspan=3, sticky="w", pady=(0, 8))
        self.help_window = None
        self.help_button = ttk.Button(frame, text="Help", width=9, command=self.show_help)
        self.help_button.grid(row=0, column=2, sticky="e", pady=(0, 8))
        root.bind("<F1>", self.show_help)
        ttk.Label(frame, text="Garmin SDK").grid(row=1, column=0, sticky="w")
        self.sdk_choice = tk.StringVar()
        self.sdk_paths = {}
        self.sdk_box = ttk.Combobox(frame, textvariable=self.sdk_choice, state="readonly",
                                    postcommand=self.refresh_sdks)
        self.sdk_box.grid(row=1, column=1, sticky="ew", padx=8, pady=3)
        self.sdk_box.bind("<<ComboboxSelected>>", self.update_sdk_note)
        browse = ttk.Button(frame, text="Browse...", command=self.browse_sdk)
        browse.grid(row=1, column=2)
        self.controls.extend([self.sdk_box, browse])
        self.sdk_note = ttk.Label(frame, foreground="#856322", font=("Segoe UI", 9))
        self.sdk_note.grid(row=2, column=1, sticky="w", padx=8)
        self.refresh_sdks()
        for i, label in enumerate(["Project", "Signing key", "Save as", "JDK folder"], 3):
            ttk.Label(frame, text=label).grid(row=i, column=0, sticky="w")
            v = self.fields[label] = tk.StringVar()
            entry = ttk.Entry(frame, textvariable=v, width=44)
            entry.grid(row=i, column=1, padx=8, pady=3, sticky="ew")
            button = ttk.Button(frame, text="Browse...", command=lambda k=label: self.choose(k))
            button.grid(row=i, column=2)
            self.controls.extend([entry, button])
        opts = ttk.Frame(frame)
        opts.grid(row=7, column=0, columnspan=3, pady=8, sticky="w")
        for label, choices in [("Workers", ("Auto", 1, 2, 4, 6, 8)),
                               ("Type check", ("Auto", 0, 1, 2, 3)),
                               ("Optimize", ("Auto", "0", "1", "2", "3", "3z"))]:
            ttk.Label(opts, text=label).pack(side="left")
            v = self.fields[label] = tk.StringVar(value="Auto")
            box = ttk.Combobox(opts, textvariable=v, values=choices, width=6)
            box.pack(side="left", padx=(5, 10))
            self.controls.append(box)
        actions = ttk.Frame(frame)
        actions.grid(row=8, column=0, columnspan=3, sticky="ew")
        for title, plan in [("Check setup & plan", True), ("Export .iq", False)]:
            button = ttk.Button(actions, text=title, command=lambda p=plan: self.start(p))
            button.pack(side="left", padx=(0, 6))
            self.controls.append(button)
        self.folder = ttk.Button(actions, text="Open folder", state="disabled",
                                 command=lambda: os.startfile(self.output.parent))
        self.folder.pack(side="right")
        self.status = tk.StringVar(value="Choose monkey.jungle. Leave JDK blank to use PATH.")
        ttk.Label(frame, textvariable=self.status, wraplength=460).grid(
            row=9, column=0, columnspan=3, sticky="w", pady=(10, 4))
        self.bar = ttk.Progressbar(frame)
        self.bar.grid(row=10, column=0, columnspan=3, sticky="ew")
        self.log = ScrolledText(frame, width=58, height=6, wrap="word", state="disabled")
        self.log.grid(row=11, column=0, columnspan=3, sticky="nsew", pady=(8, 0))
        frame.rowconfigure(11, weight=1)

    def refresh_sdks(self):
        selected = self.sdk_paths.get(self.sdk_choice.get())
        active = driver["active_sdk"]()
        paths = driver["installed_sdks"]()
        if selected and selected not in paths:
            paths.append(selected)
        label = driver["sdk_label"]
        auto = "Automatic  -  " + (label(active) + " (active)" if active else "no active SDK")
        self.sdk_paths = {auto: None}
        for path in paths:
            title = label(path)
            if sum(label(p) == title for p in paths) > 1:
                title += "  -  " + str(path)
            self.sdk_paths[title] = path
        self.sdk_box.configure(values=list(self.sdk_paths))
        self.sdk_choice.set(next(k for k, p in self.sdk_paths.items() if p == selected))
        self.update_sdk_note()

    def update_sdk_note(self, event=None):
        path = self.sdk_paths.get(self.sdk_choice.get()) or driver["active_sdk"]()
        note = ""
        if not path or not (path / "bin/monkeybrains.jar").is_file():
            note = "Choose an installed SDK or browse to its folder."
        elif driver["sdk_version"](path) > driver["TESTED"]:
            note = "Newer SDK · compatibility untested"
        self.sdk_note.configure(text=note)
        if note:
            self.sdk_note.grid()
        else:
            self.sdk_note.grid_remove()

    def browse_sdk(self):
        folder = filedialog.askdirectory(title="Choose the Garmin SDK folder containing bin")
        if not folder:
            return
        path = Path(folder)
        if not (path / "bin/monkeybrains.jar").is_file():
            self.status.set("Choose the SDK folder containing bin\\monkeybrains.jar.")
            return
        self.sdk_paths[str(path)] = path
        self.sdk_choice.set(str(path))
        self.refresh_sdks()

    def show_help(self, event=None):
        if self.help_window is not None and self.help_window.winfo_exists():
            self.help_window.lift()
            self.help_window.focus_set()
            return
        win = self.help_window = tk.Toplevel(self.root)
        win.title("Exporter help")
        win.transient(self.root)
        win.columnconfigure(0, weight=1)
        win.rowconfigure(0, weight=1)
        win.bind("<Escape>", lambda event: win.destroy())
        text = ScrolledText(win, width=59, height=22, wrap="word", padx=16, pady=10,
                            font=("Segoe UI", 10), relief="flat", background="white")
        text.grid(row=0, column=0, sticky="nsew")
        text.tag_configure("heading", font=("Segoe UI", 11, "bold"), foreground="#15536b",
                           spacing1=7, spacing3=2)

        def section(title, body):
            text.insert("end", title + "\n", "heading")
            text.insert("end", body + "\n")

        section("Garmin SDK", "Specifies the Connect IQ SDK used for compilation. "
                "Automatic uses the active SDK configured in SDK Manager.")
        section("Project", "Specifies the project's monkey.jungle file. "
                "Multiple files are separated by semicolons.")
        section("Signing key", "Specifies the private PKCS#8 (.der) key used to sign the application. "
                "Required for signed exports.")
        section("Save as", "Specifies the output path of the .iq package. "
                "Existing files are never overwritten.")
        section("JDK folder", "Specifies the Java Development Kit installation directory. "
                "Defaults to the JDK available on PATH.")
        section("Workers", "Sets the maximum number of concurrent compiler processes. "
                "Auto determines the limit based on available CPU resources, memory and compilation targets.")
        section("Type check", "Sets the compiler's type-checking level (-l, 0\u20133). "
                "Auto uses the project or SDK default.")
        section("Optimize", "Sets the compiler's optimization level (-O). "
                "Auto uses the project or SDK default.")
        section("Check setup & plan", "Validates the build environment and determines compilation "
                "targets without signing or exporting.")
        section("Export .iq", "Compiles, packages, signs and verifies the application.")
        section("Active SDK folder", str(driver["active_sdk"]() or "No active SDK"))
        text.configure(state="disabled")
        ttk.Button(win, text="Close", command=win.destroy).grid(row=1, column=0, sticky="e",
                                                              padx=12, pady=9)
        win.focus_set()

    def choose(self, label):
        if label == "Project":
            path = filedialog.askopenfilename(filetypes=[("Jungle project", "*.jungle")])
        elif label == "Signing key":
            path = filedialog.askopenfilename(filetypes=[("DER key", "*.der"), ("All files", "*")])
        elif label == "JDK folder":
            path = filedialog.askdirectory()
        else:
            path = filedialog.asksaveasfilename(defaultextension=".iq", filetypes=[("Connect IQ", "*.iq")])
        if path:
            self.fields[label].set(path)

    def start(self, plan):
        if self.busy:
            return
        values = {k: v.get().strip() for k, v in self.fields.items()}
        try:
            self.refresh_sdks()
            args, cwd = command(values, plan, self.sdk_paths[self.sdk_choice.get()])
        except (ValueError, OSError) as exc:
            self.status.set(str(exc))
            return
        self.plan, self.busy = plan, True
        self.output = Path(values["Save as"]).absolute()
        for w in self.controls + [self.folder]:
            w.state(["disabled"])
        self.log.configure(state="normal")
        self.log.delete("1.0", "end")
        self.log.configure(state="disabled")
        self.status.set("Checking SDK and project...")
        self.bar.configure(mode="indeterminate", value=0)
        self.bar.start()
        threading.Thread(target=self.worker, args=(args, cwd), daemon=True).start()
        self.root.after(70, self.poll)

    def worker(self, args, cwd):
        try:
            with subprocess.Popen(args, cwd=cwd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                  text=True, encoding="utf-8", errors="replace",
                                  creationflags=subprocess.CREATE_NO_WINDOW) as child:
                for line in child.stdout:
                    self.events.put(line)
                result = child.wait()
        except OSError as exc:
            self.events.put(str(exc) + "\n")
            result = 1
        self.events.put(result)

    def poll(self):
        for _ in range(100):
            try:
                line = self.events.get_nowait()
            except queue.Empty:
                break
            if isinstance(line, int):
                self.busy = False
                for w in self.controls:
                    w.state(["!disabled"])
                self.bar.stop()
                ok = line == 0 and (self.plan or self.output.is_file())
                self.bar.configure(mode="determinate", value=100 if ok else 0)
                if ok and not self.plan:
                    self.folder.state(["!disabled"])
                self.status.set(("Plan ready. See worker count below." if self.plan else "Signed package verified.")
                                if ok else "Stopped. Check the log below.")
                return
            self.log.configure(state="normal")
            self.log.insert("end", line)
            self.log.see("end")
            self.log.configure(state="disabled")
            match = re.match(r"\[(\d+)/(\d+)\]", line)
            if match:
                done, total = map(int, match.groups())
                self.bar.stop()
                self.bar.configure(mode="determinate", value=100 * done / total)
                self.status.set(f"Built {done} of {total} parts" if done < total else "Packaging and verifying...")
        self.root.after(70, self.poll)

    def close(self):
        if self.busy:
            self.status.set("Please wait for the current operation to finish before closing.")
        else:
            self.root.destroy()


if __name__ == "__main__":
    window = tk.Tk()
    app = Exporter(window)
    if "--choose-jdk" in sys.argv:
        app.status.set("JDK unavailable on PATH. Browse to your JDK folder before planning.")
    window.mainloop()

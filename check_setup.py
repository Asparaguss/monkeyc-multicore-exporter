"""Local setup checks for Start Exporter.cmd. No downloads or key access."""
import os
from pathlib import Path
import runpy
import shutil
import subprocess
import sys
import tkinter as tk

ROOT = Path(__file__).resolve().parent


def check():
    for name in ("Exporter.pyw", "export.py", "CompilerWorker.java", "MergeIq.java"):
        if not (ROOT / name).is_file():
            raise ValueError(f"Missing {name}. Extract the entire ZIP into one folder.")
    window = tk.Tk()
    window.withdraw()
    window.destroy()
    print(f"Python {sys.version.split()[0]} and Tk {tk.TkVersion} OK")

    base = Path(os.environ["APPDATA"]) / "Garmin/ConnectIQ"
    driver = runpy.run_path(str(ROOT / "export.py"))
    try:
        sdk = driver["select_sdk"]()
        if not (sdk / "bin/default.jungle").is_file():
            raise ValueError("Initialize this SDK by building an app once with Garmin's tools.")
        print(driver["describe_sdk"](sdk))
    except (ValueError, RuntimeError, OSError) as exc:
        if "--check" in sys.argv:
            raise ValueError(str(exc)) from exc
        print("Choose an SDK in the GUI.", exc)
    if not any((base / "Devices").glob("*/compiler.json")):
        raise ValueError("Install your target devices in Garmin SDK Manager.")
    print("Device definitions found.")

    java = shutil.which("java.exe")
    if java:
        home = Path(java).resolve().parent
        try:
            for exe in ("java.exe", "javac.exe"):
                subprocess.run([home / exe, "-version"], check=True, capture_output=True, timeout=10)
            print("JDK OK")
            return True
        except (OSError, subprocess.SubprocessError):
            pass
    print("No working JDK on PATH. Select a JDK folder containing bin\\java.exe and bin\\javac.exe in the GUI.")
    return False


if __name__ == "__main__":
    try:
        jdk = check()
        if "--check" in sys.argv:
            sys.exit(0 if jdk else 1)
        gui = Path(sys.executable).with_name("pythonw.exe")
        subprocess.Popen([gui if gui.is_file() else sys.executable, "-I", "-B", ROOT / "Exporter.pyw",
                          *([] if jdk else ["--choose-jdk"])],
                         cwd=ROOT, creationflags=subprocess.CREATE_NO_WINDOW)
    except (OSError, ValueError, KeyError, tk.TclError) as exc:
        sys.exit(f"Setup failed. {exc}")

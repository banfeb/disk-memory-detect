"""Build a standalone Windows desktop application using the current environment."""
import os
from pathlib import Path
import sys

from PyInstaller.__main__ import run


def main():
    if sys.platform != "win32":
        raise SystemExit("Build DMD.exe on Windows.")
    root = Path(__file__).resolve().parents[1]
    work = root / "build" / "windows"
    work.mkdir(parents=True, exist_ok=True)
    run([
        "--onefile", "--windowed", "--noupx", "--noconfirm",
        "--name", "DMD", "--paths", str(root),
        "--icon", str(root / "assets" / "dmd.png"),
        "--exclude-module", "PIL",  # Only used for icon conversion at build time.
        "--specpath", str(work), "--workpath", str(work / "work"),
        "--distpath", str(work / "dist"),
        str(root / "dmd" / "desktop.py"),
    ])
    target = root / "DMD.exe"
    # Only replace the previous build after PyInstaller finished successfully.
    os.replace(work / "dist" / "DMD.exe", target)
    print(target)


if __name__ == "__main__":
    main()

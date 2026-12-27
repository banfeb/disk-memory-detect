"""Windowed entry point. Keep history next to the portable executable."""
from pathlib import Path
import sys

from dmd.ui.app import launch


def main():
    if getattr(sys, "frozen", False):
        home = Path(sys.executable).resolve().parent
    else:
        home = Path(__file__).resolve().parents[1]
    # Dropping a folder onto the executable only preselects it.
    root = sys.argv[1] if len(sys.argv) == 2 and not sys.argv[1].startswith("-") else None
    launch(root=root, history_dir=str(home / "history"))


if __name__ == "__main__":
    main()

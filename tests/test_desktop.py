import sys
from pathlib import Path
import unittest
from unittest.mock import patch

try:
    import tkinter
except ImportError:
    raise unittest.SkipTest("tkinter unavailable")

from dmd import desktop


class DesktopLauncherTests(unittest.TestCase):
    @patch.object(desktop, "launch")
    def test_double_click_uses_executable_history(self, launch):
        folder = Path.cwd() / "portable folder"
        exe = str(folder / "DMD.exe")
        with patch.object(sys, "frozen", True, create=True), \
                patch.object(sys, "executable", exe), patch.object(sys, "argv", [exe]):
            desktop.main()
        launch.assert_called_once_with(root=None, history_dir=str(folder / "history"))

    @patch.object(desktop, "launch")
    def test_folder_drop_preselects_the_target(self, launch):
        target = str(Path.cwd() / "示例 目录")
        with patch.object(sys, "argv", ["desktop.py", target]):
            desktop.main()
        launch.assert_called_once_with(root=target,
                                       history_dir=str(Path(desktop.__file__).resolve().parents[1] / "history"))

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from app.automation.safety import path_allowed


class PathBoundaryTests(unittest.TestCase):
    def setUp(self):
        # macOS places TemporaryDirectory under /private/var, a reserved root.
        patcher = patch("app.automation.safety._BLOCKED_PATH_PREFIXES", [])
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_sibling_with_home_prefix_is_not_allowed(self):
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory) / "home"
            home.mkdir()
            sibling = Path(directory) / "home-other"
            sibling.mkdir()
            with patch("app.automation.safety.os.path.expanduser", return_value=str(home)):
                self.assertFalse(path_allowed(str(sibling / "file.txt")))

    def test_path_under_home_is_allowed(self):
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory) / "home"
            home.mkdir()
            with patch("app.automation.safety.os.path.expanduser", return_value=str(home)):
                self.assertTrue(path_allowed(str(home / "file.txt")))

    def test_symlink_outside_home_is_not_allowed(self):
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory) / "home"
            home.mkdir()
            outside = Path(directory) / "outside"
            outside.mkdir()
            (home / "link").symlink_to(outside, target_is_directory=True)
            with patch("app.automation.safety.os.path.expanduser", return_value=str(home)):
                self.assertFalse(path_allowed(str(home / "link" / "file.txt")))


if __name__ == "__main__":
    unittest.main()

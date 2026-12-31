"""Verify drive selection using synthetic volume metadata."""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import drive


class DriveTests(unittest.TestCase):
    def setUp(self):
        local = Path(__file__).resolve().parent / ".local"
        local.mkdir(exist_ok=True)
        tmp = tempfile.TemporaryDirectory(dir=local)
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.disk = self.root / "Test Volume"
        self.disk.mkdir()
        self.info = dict(Internal=False, MountPoint=str(self.disk), VolumeUUID="TEST")
        mock = patch.object(drive, "disk_info", return_value=self.info)
        self.metadata = mock.start()
        self.addCleanup(mock.stop)

    def test_wrong_drive_never_creates_caches(self):
        for change in [dict(Internal=True), dict(MountPoint="/"), dict(VolumeUUID="OTHER")]:
            self.metadata.return_value = dict(self.info, **change)
            with self.assertRaises(OSError):
                drive.prepare_drive(self.disk, ["npm"], "TEST")
            self.assertFalse((self.disk / "Caches").exists())

    def test_volume_changes_before_completion(self):
        self.metadata.side_effect = [self.info, dict(self.info, VolumeUUID="OTHER")]
        with self.assertRaises(OSError):
            drive.prepare_drive(self.disk, ["npm"], "TEST")

    def test_symlink_in_external_tree(self):
        (self.disk / "Caches").symlink_to(self.root)
        with self.assertRaises(OSError):
            drive.prepare_drive(self.disk, ["npm"])
        self.assertFalse((self.root / "npm").exists())

    def test_selected_directories(self):
        result = drive.prepare_drive(self.disk, ["Xcode", "pip"], "test")
        self.assertEqual(result, "TEST")
        for path in ("Xcode/DerivedData", "pip"):
            self.assertEqual(list((self.disk / "Caches" / path).iterdir()), [])


if __name__ == "__main__":
    unittest.main()

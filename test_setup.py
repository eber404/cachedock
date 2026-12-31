"""Exercise setup with a temporary home, a simulated volume and an isolated service."""
import os
import plistlib
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import setup


class SetupTests(unittest.TestCase):
    def setUp(self):
        local = setup.ROOT / ".local"
        local.mkdir(exist_ok=True)
        temp = tempfile.TemporaryDirectory(dir=local)
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        self.app = setup.Installation(root / "Test User", root)
        self.drive = root / "External Disk"
        self.drive.mkdir()
        for name in ["route.swift", self.app.agent.name, "cachedock.zsh"]:
            (root / name).symlink_to(setup.ROOT / name)
        for mock in [patch("drive.disk_info", return_value={"VolumeUUID": "TEST", "Internal": False,
                                                      "MountPoint": str(self.drive)}),
                     patch.object(self.app, "stop"), patch.object(self.app, "start")]:
            mock.start()
            self.addCleanup(mock.stop)

    def test_previous_plist(self):
        app = self.app
        app.agent.parent.mkdir(parents=True)
        config = plistlib.loads((app.root / app.agent.name).read_bytes())
        config["ProgramArguments"][:0] = [str(app.binary), str(app.base), str(self.drive), "TEST"]
        app.local.mkdir()
        app.plist.write_bytes(plistlib.dumps(config))
        app.agent.symlink_to(app.plist)
        self.assertEqual(app.settings(), (self.drive, list(setup.PATHS)))

    def test_selection(self):
        with patch("builtins.input", return_value="1, 3 6"):
            self.assertEqual(setup.choose_caches([]), ["npm", "go-build", "Xcode"])

    def test_install_change_and_remove(self):
        app = self.app
        npm = app.home / ".npm"
        npm.mkdir(parents=True)
        (npm / "before").write_text("original")
        xcode = app.home / setup.PATHS["Xcode"]
        xcode.mkdir(parents=True)
        (xcode / "build").touch()
        app.install(self.drive, ["npm", "pip"])
        self.assertEqual(app.settings(), (self.drive, ["npm", "pip"]))
        self.assertFalse(app.shell.exists())
        self.assertEqual(npm.resolve(), app.fallback("npm"))
        self.assertFalse((self.drive / "Caches/Xcode").exists())
        self.assertTrue((xcode / "build").is_file())
        app.shell.parent.mkdir(parents=True)
        app.install(self.drive, ["npm", "Xcode"])
        self.assertTrue(app.shell.is_symlink())
        self.assertTrue(xcode.is_symlink())
        self.assertFalse(os.path.lexists(app.home / setup.PATHS["pip"]))
        self.assertEqual(plistlib.loads(app.agent.read_bytes())["ProgramArguments"][4:], ["npm", "Xcode"])
        self.drive.rename(self.drive.with_name("Disconnected"))
        app.uninstall()
        self.assertTrue((xcode / "build").is_file())
        self.assertEqual((npm / "before").read_text(), "original")
        for path in (app.agent, app.current, app.shell, app.binary, app.plist):
            self.assertFalse(os.path.lexists(path))
        app.uninstall()
        self.assertFalse(app.base.exists())

    def test_start_failure_restores_symlink(self):
        app = self.app
        npm = app.home / ".npm"
        npm.parent.mkdir(parents=True)
        npm.symlink_to("custom-cache")
        app.start.side_effect = OSError("Simulated launch failure")
        with self.assertRaises(OSError):
            app.install(self.drive, ["npm"])
        self.assertEqual(os.readlink(npm), "custom-cache")
        self.assertFalse(os.path.lexists(app.agent))

    def test_existing_fallbacks_survive_rollback_and_removal(self):
        app = self.app
        keys = ["npm", "Xcode"]
        for key in keys:
            path = app.home / setup.PATHS[key]
            path.mkdir(parents=True)
            (path / "original").touch()
            fallback = app.fallback(key)
            fallback.mkdir(parents=True)
            (fallback / "before").touch()

        def fail_start():
            (app.fallback("Xcode") / "during-launch").touch()
            raise OSError("Launch failed")

        app.start.side_effect = fail_start
        with self.assertRaises(OSError):
            app.install(self.drive, keys)
        for key in keys:
            self.assertTrue((app.fallback(key) / "before").exists())
        self.assertEqual(len(list((app.base / "SSD").glob("*/during-launch"))), 1)
        app.start.side_effect = None
        app.install(self.drive, keys)
        for key in keys:
            self.assertFalse((app.fallback(key) / "before").exists())
            (app.fallback(key) / "offline").touch()
        app.uninstall()
        for key in keys:
            self.assertTrue((app.fallback(key) / "before").exists())
            self.assertTrue((app.home / setup.PATHS[key] / "original").exists())
        self.assertEqual(len(list((app.base / "SSD").glob("*/offline"))), 2)

    def test_failed_switch_between_checkouts(self):
        app = self.app
        app.shell.parent.mkdir(parents=True)
        app.install(self.drive, ["npm"])
        (app.fallback("npm") / "offline").touch()
        other = app.root / "new"
        other.mkdir()
        for name in ["route.swift", app.agent.name, "cachedock.zsh"]:
            (other / name).symlink_to(setup.ROOT / name)
        new = setup.Installation(app.home, other)
        with patch.object(new, "stop"), patch.object(new, "start", side_effect=[OSError(), None]):
            with self.assertRaises(OSError):
                new.install(self.drive, ["pip"])
            self.assertEqual(new.start.call_count, 2)
        self.assertEqual(os.readlink(app.agent), str(app.plist))
        self.assertEqual(os.readlink(app.shell), str(app.root / "cachedock.zsh"))
        self.assertTrue((app.home / ".npm").is_symlink())
        self.assertTrue((app.fallback("npm") / "offline").exists())
        for path in (new.plist, new.binary, app.home / setup.PATHS["pip"]):
            self.assertFalse(os.path.lexists(path))

    def test_reconfigure_rolls_back_detach_and_shell_failures(self):
        app = self.app
        for key in ["npm", "pip"]:
            (app.home / setup.PATHS[key]).mkdir(parents=True)
        app.install(self.drive, ["npm", "pip"])
        app.shell.parent.mkdir(parents=True)
        config = app.plist.read_bytes()
        point = setup.point
        detach = app.detach

        def fail_shell(path, target):
            if path == app.shell:
                raise OSError("Shell failed")
            point(path, target)

        def fail_detach(key, changes):
            detach(key, changes)
            if key == "pip":
                raise OSError("Detach failed")

        for failure in (patch.object(app, "detach", fail_detach), patch.object(setup, "point", fail_shell)):
            with failure, self.assertRaises(OSError):
                app.install(self.drive, ["zig"])
            self.assertEqual(app.plist.read_bytes(), config)
            self.assertFalse(os.path.lexists(app.home / setup.PATHS["zig"]))
            for key in ["npm", "pip"]:
                self.assertTrue((app.home / setup.PATHS[key]).is_symlink())
                self.assertTrue((app.originals / key).is_dir())

    def test_moved_checkout_with_missing_cache_parent(self):
        app = self.app
        pip = app.home / setup.PATHS["pip"]
        pip.mkdir(parents=True)
        (pip / "before").touch()
        app.shell.parent.mkdir(parents=True)
        app.install(self.drive, ["pip"])
        pip.unlink()
        pip.parent.rmdir()
        moved = app.root / "moved"
        moved.mkdir()
        app.local.rename(moved / ".local")
        new = setup.Installation(app.home, moved)
        self.assertEqual(new.settings(), (self.drive, ["pip"]))
        with patch.object(new, "stop"), patch.object(new, "start"):
            new.uninstall()
        self.assertTrue((pip / "before").exists())
        for path in (new.binary, new.plist, new.agent, new.current, new.shell):
            self.assertFalse(os.path.lexists(path))

    def test_pending_restore_keeps_settings_and_foreign_paths(self):
        app = self.app
        npm = app.home / ".npm"
        npm.mkdir(parents=True)
        app.shell.parent.mkdir(parents=True)
        app.install(self.drive, ["npm"])
        for path in (npm, app.shell, app.agent, app.current):
            original = os.readlink(path)
            path.unlink()
            path.symlink_to("foreign")
            with self.assertRaises(OSError):
                app.uninstall()
            self.assertEqual(os.readlink(path), "foreign")
            path.unlink()
            path.symlink_to(original)
        npm.unlink()
        npm.mkdir()
        with self.assertRaises(OSError):
            app.install(self.drive, ["pip"])
        self.assertEqual(app.settings(), (self.drive, ["npm"]))
        self.assertTrue((app.originals / "npm").is_dir())
        npm.rmdir()
        app.uninstall()
        self.assertTrue(npm.is_dir())

    def test_backup_collision_and_substitution(self):
        app = self.app
        app.originals.mkdir(parents=True)
        backup = app.originals / "npm"
        backup.mkdir()
        inode = backup.stat().st_ino
        with self.assertRaises(OSError):
            app.install(self.drive, ["npm"])
        self.assertEqual(backup.stat().st_ino, inode)
        backup.rename(app.home / ".npm")
        app.install(self.drive, ["npm"])
        backup.rename(app.originals / "saved")
        backup.mkdir()
        with self.assertRaises(OSError):
            app.uninstall()
        self.assertTrue(backup.is_dir())
        self.assertTrue(app.agent.exists())

    def test_foreign_plist(self):
        app = self.app
        app.install(self.drive, ["npm"])
        config = plistlib.loads(app.plist.read_bytes())
        config["ProgramArguments"][0] = "foreign"
        app.plist.write_bytes(plistlib.dumps(config))
        with self.assertRaises(OSError):
            app.uninstall()
        self.assertTrue(app.agent.exists())

    def test_redirected_fallback(self):
        app = self.app
        external = app.root / "unrelated"
        external.mkdir()
        fallback = app.fallback("npm")
        fallback.parent.mkdir(parents=True)
        fallback.symlink_to(external)
        with self.assertRaises(OSError):
            app.install(self.drive, ["npm"])
        self.assertTrue(fallback.is_symlink())
        self.assertEqual(list(external.iterdir()), [])

    def test_concurrent_setup(self):
        app = self.app
        other = setup.Installation(app.home, app.root)
        with app.locked():
            with self.assertRaises(OSError):
                other.uninstall()
            with self.assertRaises(OSError):
                app.install(self.drive, ["pip"])
        app.stop.assert_not_called()

    def test_update_rejects_changed_drive(self):
        app = self.app
        app.install(self.drive, ["npm"])
        other = app.root / "other"
        other.mkdir()
        info = {"VolumeUUID": "CHANGED", "MountPoint": str(other), "Internal": False}
        with patch("drive.disk_info", return_value=info), self.assertRaises(OSError):
            app.install(other, None, update=True)
        self.assertEqual(app.settings(), (self.drive, ["npm"]))

    def test_xcode_reconfiguration_resets_external_target(self):
        app = self.app
        app.install(self.drive, ["Xcode"])
        path = app.home / setup.PATHS["Xcode"]
        setup.point(path, self.drive / "Caches/Xcode/DerivedData")
        other = app.root / "other"
        other.mkdir()
        info = {"VolumeUUID": "OTHER", "MountPoint": str(other), "Internal": False}
        with patch("drive.disk_info", return_value=info):
            app.install(other, ["Xcode"])
        self.assertEqual(os.readlink(path), str(app.fallback("Xcode")))

    def test_regular_file(self):
        npm = self.app.home / ".npm"
        npm.parent.mkdir(parents=True)
        npm.write_text("original")
        with self.assertRaises(OSError):
            self.app.install(self.drive, ["npm"])
        self.assertEqual(npm.read_text(), "original")


if __name__ == "__main__":
    unittest.main()

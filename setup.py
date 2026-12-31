"""Interactive setup and removal for the per-user CacheDock LaunchAgent."""
import fcntl
import os
import plistlib
import subprocess
import sys
import tempfile
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass
from pathlib import Path
from uuid import uuid4
from xml.parsers.expat import ExpatError

from drive import disk_info, prepare_drive

ROOT = Path(__file__).resolve().parent
LABEL = "local.cachedock"
DOMAIN = f"gui/{os.getuid()}"
PATHS = {
    "npm": ".npm",
    "pip": "Library/Caches/pip",
    "go-build": "Library/Caches/go-build",
    "homebrew": "Library/Caches/Homebrew",
    "zig": ".cache/zig",
    "Xcode": "Library/Developer/Xcode/DerivedData",
}
TITLES = ["npm / npx", "pip", "Go", "Homebrew", "Zig", "Xcode DerivedData"]


def choose_drive():
    drives = []
    for path in sorted(Path("/Volumes").iterdir()):
        if path.is_symlink():
            continue
        try:
            info = disk_info(path)
        except subprocess.CalledProcessError:
            continue
        if info.get("Internal") is False and info.get("MountPoint") == str(path):
            drives.append(path)
    if not drives:
        raise OSError("No external volume found. Connect a drive and run ./install.sh again.")
    print("External drives")
    for number, drive in enumerate(drives, 1):
        print(f"  {number}. {drive}")
    while True:
        answer = input("Drive number [1]: ").strip() or "1"
        if answer in map(str, range(1, len(drives) + 1)):
            return drives[int(answer) - 1]


def choose_caches(previous):
    print("Development caches")
    for index, title in enumerate(TITLES, 1):
        print(f"  {index}. {title}")
    default = ",".join(str(i) for i, key in enumerate(PATHS, 1) if key in previous)
    while True:
        answer = input(f"Cache numbers, separated by commas, or all [{default}]: ").strip()
        if answer.lower() == "all":
            return list(PATHS)
        numbers = (answer or default).replace(",", " ").split()
        if numbers and set(numbers) <= set(map(str, range(1, len(PATHS) + 1))):
            return [key for i, key in enumerate(PATHS, 1) if str(i) in numbers]


def link_target(path):
    return os.readlink(path) if path.is_symlink() else None


def point(path, target):
    if link_target(path) == str(target):
        return
    if path.exists() and not path.is_symlink():
        raise OSError("Preserved an existing file.")
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=path.parent) as tmp:
        link = Path(tmp) / "link"
        link.symlink_to(target)
        link.replace(path)


@dataclass
class Settings:
    volume: Path
    uuid: str
    names: list
    root: Path
    backups: dict


def directory(path):
    if path.resolve() != path:
        raise OSError("Preserved a redirected CacheDock directory.")


class Changes(ExitStack):
    """Undo file operations in reverse order until the service starts."""

    def move(self, source, destination):
        destination.parent.mkdir(parents=True, exist_ok=True)
        source.rename(destination)
        self.callback(destination.rename, source)

    def link(self, path, target):
        old = link_target(path)
        if target is None:
            if old is None:
                return
            path.unlink()
        else:
            point(path, target)
        if old is None:
            self.callback(path.unlink, missing_ok=True)
        else:
            self.callback(point, path, old)


class Installation:
    def __init__(self, home, root):
        self.home = home
        self.root = root
        self.base = home / "Library/Application Support/CacheDock"
        self.local = root / ".local"
        self.agent = home / "Library/LaunchAgents" / (LABEL + ".plist")
        self.plist = self.local / self.agent.name
        self.binary = self.local / "cachedock"
        self.shell = home / ".oh-my-zsh/custom/cachedock.zsh"
        self.current = self.base / "current"
        self.originals = self.base / "Originals"

    @contextmanager
    def locked(self):
        directory(self.base)
        created = not self.base.exists()
        self.base.mkdir(parents=True, exist_ok=True)
        fd = os.open(self.base, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                raise OSError("Another CacheDock setup is running.") from None
            if not os.path.samestat(os.fstat(fd), self.base.stat()):
                raise OSError("The CacheDock directory changed during setup.")
            yield
            if created and self.base.exists() and not any(self.base.iterdir()):
                self.base.rmdir()
        finally:
            os.close(fd)

    def read_settings(self):
        directory(self.local)
        directory(self.agent.parent)
        if not self.agent.is_symlink():
            if self.agent.exists():
                raise OSError("Preserved an existing LaunchAgent.")
            return None
        target = Path(os.readlink(self.agent))
        source = target if self.agent.exists() else self.plist
        if (not target.is_absolute() or target.name != self.plist.name or
                target.parent.name != ".local" or source.is_symlink()):
            raise OSError("Preserved an unrelated LaunchAgent link.")
        directory(source.parent)
        try:
            if not source.is_file() or source.stat().st_uid != os.getuid():
                raise ValueError
            config = plistlib.loads(source.read_bytes())
            args = config["ProgramArguments"]
            if (config["Label"] != LABEL or not isinstance(args, list) or len(args) < 4
                    or not all(isinstance(arg, str) and arg for arg in args)
                    or args[:2] != [str(target.parent / "cachedock"), str(self.base)]
                    or not Path(args[2]).is_absolute()):
                raise ValueError
            # The original plutil deployment left template strings after the UUID.
            names = args[4:]
            if names == ["EXECUTABLE", "CACHE_BASE", "VOLUME_PATH", "VOLUME_UUID"]:
                names = []
            if not set(names) <= PATHS.keys() or len(names) != len(set(names)):
                raise ValueError
            return Settings(Path(args[2]), args[3], names or list(PATHS),
                            target.parent.parent, config.get("CacheDockOriginals"))
        except (KeyError, ValueError, TypeError, ExpatError, plistlib.InvalidFileException, OSError):
            raise OSError("Could not verify the CacheDock configuration.") from None

    def settings(self):
        state = self.read_settings()
        return (state.volume, state.names) if state else (None, [])

    def check_paths(self, state):
        for path in (self.base, self.originals, self.base / "SSD", self.base / "retired"):
            directory(path)
        links = {self.current: [], self.shell: []}
        if state:
            links[self.current] = [self.base / "SSD", state.volume / "Caches"]
            links[self.shell] = [state.root / "cachedock.zsh"]
            for key in state.names:
                path = self.home / PATHS[key]
                links[path] = ([self.fallback(key), state.volume / "Caches/Xcode/DerivedData"]
                               if key == "Xcode" else [self.current / key])
                directory(self.fallback(key))
                saved = self.originals / (key + ".fallback")
                if saved.is_symlink() or (saved.exists() and
                        (state.backups is None or not saved.is_dir())):
                    raise OSError("Preserved an unrelated fallback backup.")
            if state.backups is not None and state.backups != self.backup_ids(state.names):
                raise OSError("CacheDock originals have changed. Preserved pending backups.")
        for path, targets in links.items():
            if os.path.lexists(path) and link_target(path) not in map(str, targets):
                raise OSError("Preserved an unrelated path. CacheDock originals remain saved.")
        for path in (self.binary, self.plist):
            if path.is_symlink() or (path.exists() and (not state or not path.is_file()
                    or (self.agent.exists() and state.root != self.root))):
                raise OSError("Preserved an existing checkout file.")

    def backup_ids(self, names):
        # Track the original inode, including a symlink itself, across renames.
        result = {}
        for key in names:
            for name in (key, key + ".fallback"):
                path = self.originals / name
                if os.path.lexists(path):
                    result[name] = str(path.lstat().st_ino)
        return result

    def fallback(self, key):
        if key == "Xcode":
            return (self.home / PATHS[key]).with_name(".DerivedData-SSD")
        return self.base / "SSD" / key

    def keep_local_files(self, key, move):
        remaining = self.base / "SSD" / f"{key}-{uuid4().hex}"
        remaining.parent.mkdir(parents=True, exist_ok=True)
        move(self.fallback(key), remaining)
        print(f"Local cache files remain in CacheDock/SSD/{remaining.name}.")

    def undo_fallback(self, key):
        fallback = self.fallback(key)
        if any(fallback.iterdir()):
            self.keep_local_files(key, Path.rename)
        else:
            fallback.rmdir()

    def attach(self, key, changes):
        path = self.home / PATHS[key]
        fallback = self.fallback(key)
        directory(fallback)
        if self.backup_ids([key]):
            raise OSError(f"Preserved existing originals for {key}.")
        if os.path.lexists(path):
            if not path.is_symlink() and not path.is_dir():
                raise OSError(f"Preserved an existing file for {key}.")
            changes.move(path, self.originals / key)
        if fallback.exists():
            if not fallback.is_dir():
                raise OSError(f"Preserved an existing file for {key}.")
            changes.move(fallback, self.originals / (key + ".fallback"))
        fallback.mkdir(parents=True)
        changes.callback(self.undo_fallback, key)
        changes.link(path, fallback if key == "Xcode" else self.current / key)

    def detach(self, key, changes):
        path = self.home / PATHS[key]
        backup = self.originals / key
        fallback = self.fallback(key)
        saved = self.originals / (key + ".fallback")
        changes.link(path, None)
        if os.path.lexists(backup):
            changes.move(backup, path)
        if fallback.is_dir():
            if not any(fallback.iterdir()):
                fallback.rmdir()
                changes.callback(fallback.mkdir)
            elif not os.path.lexists(path):
                changes.move(fallback, path)
            elif saved.exists():
                self.keep_local_files(key, changes.move)
            else:
                print(f"Local cache files remain in the {key} fallback directory.")
        if saved.exists():
            changes.move(saved, fallback)

    def stop(self):
        job = f"{DOMAIN}/{LABEL}"
        status = subprocess.run(["launchctl", "print", job], capture_output=True)
        if status.returncode == 0:
            subprocess.run(["launchctl", "bootout", job], check=True, capture_output=True)

    def start(self):
        subprocess.run(["launchctl", "bootstrap", DOMAIN, self.agent], check=True, capture_output=True)

    def install(self, volume, names, update=False):
        with self.locked():
            state = self.read_settings()
            if update:
                if not state:
                    raise OSError("Run ./install.sh to set up CacheDock.")
                names = state.names
                volume = volume or state.volume
            self.check_paths(state)
            expected = state.uuid if state and (update or state.volume == volume) else None
            uuid = prepare_drive(volume, names, expected)
            self.local.mkdir(exist_ok=True)
            config = plistlib.loads((self.root / self.agent.name).read_bytes())
            config["ProgramArguments"] = [str(self.binary), str(self.base), str(volume), uuid, *names]
            previous = state.names if state else []
            with tempfile.TemporaryDirectory(dir=self.local) as temp, Changes() as changes:
                stage = Path(temp)
                subprocess.run(["swiftc", self.root / "route.swift", "-o", stage / "cachedock"],
                               check=True, capture_output=True)
                self.stop()
                if state and self.agent.exists():
                    changes.callback(self.start)
                changes.link(self.current, self.base / "SSD")
                for key in previous:
                    if key not in names:
                        self.detach(key, changes)
                for key in names:
                    if key not in previous:
                        self.attach(key, changes)
                    else:
                        fallback = self.fallback(key)
                        if not fallback.exists():
                            fallback.mkdir(parents=True)
                            changes.callback(self.undo_fallback, key)
                        if key == "Xcode":
                            changes.link(self.home / PATHS[key], fallback)
                config["CacheDockOriginals"] = self.backup_ids(names)
                (stage / self.agent.name).write_bytes(plistlib.dumps(config))
                for path in (self.binary, self.plist):
                    if path.exists():
                        changes.move(path, stage / (path.name + ".old"))
                    changes.move(stage / path.name, path)
                changes.link(self.agent, self.plist)
                if self.shell.parent.is_dir():
                    changes.link(self.shell, self.root / "cachedock.zsh")
                self.start()
                changes.pop_all()
        print(f"CacheDock started for {', '.join(names)}.")
        print(f"Check status with launchctl print gui/$(id -u)/{LABEL}")

    def uninstall(self):
        with self.locked():
            state = self.read_settings()
            if not state:
                print("CacheDock is already uninstalled.")
                return
            self.check_paths(state)
            self.local.mkdir(exist_ok=True)
            with tempfile.TemporaryDirectory(dir=self.local) as temp, Changes() as changes:
                self.stop()
                if self.agent.exists():
                    changes.callback(self.start)
                for key in state.names:
                    self.detach(key, changes)
                for path in (self.agent, self.current, self.shell):
                    changes.link(path, None)
                for path in (self.binary, self.plist):
                    if path.exists():
                        changes.move(path, Path(temp) / path.name)
                changes.pop_all()
            for path in [self.originals, self.base / "retired", self.base / "SSD", self.local, self.base]:
                if path.is_dir() and not path.is_symlink() and not any(path.iterdir()):
                    path.rmdir()
        print("CacheDock removed. Original paths restored. External caches remain on the drive.")


def main():
    app = Installation(Path.home(), ROOT)
    action = sys.argv[1]
    if action == "uninstall":
        app.uninstall()
        return
    if action == "install":
        print("CacheDock setup")
        _, previous = app.settings()
        volume = choose_drive()
        app.install(volume, choose_caches(previous or list(PATHS)))
    else:
        volume = Path(sys.argv[2]) if len(sys.argv) > 2 else None
        app.install(volume, None, update=True)


if __name__ == "__main__":
    try:
        main()
    except (OSError, subprocess.CalledProcessError, KeyError, EOFError) as error:
        message = str(error) if isinstance(error, OSError) and not error.filename else "Operation failed."
        sys.exit(f"CacheDock setup: {message}")

"""Identify the selected macOS volume and prepare cache directories."""
import os
import plistlib
import subprocess
import uuid as uuidlib
from pathlib import Path


def disk_info(path):
    result = subprocess.run(["diskutil", "info", "-plist", path], capture_output=True)
    if result.returncode:
        raise subprocess.CalledProcessError(result.returncode, "diskutil info")
    return plistlib.loads(result.stdout)


def volume_uuid(volume, expected_uuid=None):
    info = disk_info(volume)
    uuid = info.get("VolumeUUID")
    if (not uuid or info.get("Internal") is not False or volume.is_symlink()
            or info.get("MountPoint") != str(volume)):
        raise OSError("The selected external volume is not mounted at the configured path.")
    if expected_uuid and uuid.upper() != expected_uuid.upper():
        raise OSError("The mounted drive differs from the configured drive.")
    return uuid


def prepare_drive(volume, names, expected_uuid=None):
    volume = Path(volume)
    uuid = volume_uuid(volume, expected_uuid)
    # Pin each parent while creating descendants, even during a mount change.
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    disk = os.open(volume, flags)
    try:
        device = os.fstat(disk).st_dev
        for name in names:
            parts = ["Caches", name] + (["DerivedData"] if name == "Xcode" else [])
            parent = os.dup(disk)
            try:
                for part in parts:
                    try:
                        os.mkdir(part, dir_fd=parent)
                    except FileExistsError:
                        pass
                    child = os.open(part, flags, dir_fd=parent)
                    os.close(parent)
                    parent = child
                    if os.fstat(parent).st_dev != device:
                        raise OSError("A cache directory belongs to another device.")
                probe = ".cachedock-" + uuidlib.uuid4().hex
                fd = os.open(probe, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600, dir_fd=parent)
                try:
                    os.unlink(probe, dir_fd=parent)
                finally:
                    os.close(fd)
            finally:
                os.close(parent)
        if volume.stat().st_dev != device:
            raise OSError("The drive changed during setup.")
        return volume_uuid(volume, uuid)
    finally:
        os.close(disk)

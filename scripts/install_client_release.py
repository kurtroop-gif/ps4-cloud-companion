"""Receive a release archive on the VPS and atomically exchange its directory."""

import ctypes
import fcntl
import hashlib
import json
import os
import shutil
import sys
import tarfile
from pathlib import Path

ROOT = Path("/opt/ps4-cloud-companion")
STORAGE = ROOT / "storage"
LIVE = STORAGE / "releases"
STAGED = STORAGE / ".releases-staged"
PRX = "cloud_companion.prx"
PKG = "PS4_Cloud_Companion_Installer.pkg"
MANIFEST = "manifest.json"
LIMITS = {PRX: 4 * 1024**2, PKG: 128 * 1024**2, MANIFEST: 4096}


def receive(uid, gid):
    STAGED.mkdir(mode=0o755)
    os.chown(STAGED, uid, gid)
    digests = {}
    with tarfile.open(fileobj=sys.stdin.buffer, mode="r|") as archive:
        for member in archive:
            name = member.name
            if name not in LIMITS or name in digests or not member.isfile() or not 0 < member.size <= LIMITS[name]:
                raise ValueError("Unexpected release archive member")
            digest = hashlib.sha256()
            with archive.extractfile(member) as src, (STAGED / name).open("xb") as dest:
                while chunk := src.read(65536):
                    digest.update(chunk)
                    dest.write(chunk)
                dest.flush()
                os.fsync(dest.fileno())
                os.fchmod(dest.fileno(), 0o644)
            digests[name] = digest.hexdigest()
    if digests.keys() != LIMITS.keys():
        raise ValueError("Incomplete release archive")
    manifest = json.loads((STAGED / MANIFEST).read_bytes())
    if (manifest["prx_size"] != (STAGED / PRX).stat().st_size
            or manifest["prx_sha256"] != digests[PRX] or manifest["pkg_sha256"] != digests[PKG]):
        raise ValueError("Release archive digest mismatch")
    return manifest["version"]


def sync_directory(path):
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def activate(version):
    sync_directory(STAGED)
    if not LIVE.exists():
        STAGED.rename(LIVE)
    else:
        if not LIVE.is_dir() or LIVE.is_symlink():
            raise ValueError("Expected a regular releases directory")
        manifest = LIVE / MANIFEST
        if manifest.is_file():
            current = json.loads(manifest.read_bytes())["version"]
            if tuple(map(int, current.split("."))) > tuple(map(int, version.split("."))):
                raise ValueError("A newer release is active")
        at_fdcwd = -100
        rename_exchange = 2
        libc = ctypes.CDLL(None, use_errno=True)
        if libc.renameat2(at_fdcwd, os.fsencode(STAGED), at_fdcwd, os.fsencode(LIVE), rename_exchange):
            error = ctypes.get_errno()
            raise OSError(error, os.strerror(error))
    sync_directory(STORAGE)


def main():
    info = STORAGE.stat()
    # Lock the existing directory inode without creating a persistent lock file.
    fd = os.open(STORAGE, os.O_RDONLY | os.O_DIRECTORY)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        if STAGED.exists():
            shutil.rmtree(STAGED)
        try:
            activate(receive(info.st_uid, info.st_gid))
            (ROOT / "deploy" / "artifacts" / PKG).unlink(missing_ok=True)
        finally:
            if STAGED.exists():
                shutil.rmtree(STAGED)
            sync_directory(STORAGE)
    finally:
        os.close(fd)


if __name__ == "__main__":
    main()

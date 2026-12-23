"""Resolve operator-owned state outside source and version control."""
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent


def instance_location(raw):
    path = Path(raw)
    try:
        resolved = path.resolve() if path.is_absolute() else None
    except RuntimeError:  # Path.resolve raised for symlink loops before Python 3.13.
        resolved = None
    if path != resolved or path.is_symlink():
        raise ValueError("instance must be an absolute directory without symlinks")
    if (path == ROOT.parent or ROOT.parent in path.parents or path in ROOT.parent.parents
            or any((p / ".git").exists() for p in (path, *path.parents))):
        raise ValueError("instance must be separate from the source checkout")
    return path


def instance_path(raw):
    path = instance_location(raw)
    if not path.is_dir():
        raise ValueError("instance must be an existing directory")
    info = path.stat()
    if info.st_uid != os.getuid() or info.st_mode & 0o077:
        raise ValueError("instance directory must be owned by the caller and private (0700)")
    return path


def private_directory(path):
    if path.is_symlink() or not path.is_dir():
        raise ValueError(f"create a private {path.name} directory before use")
    info = path.stat()
    if info.st_uid != os.getuid() or info.st_mode & 0o077:
        raise ValueError(f"{path.name} must be owned by the caller and private (0700)")

"""Back up or verify an isolated Vaultwarden data directory with local Restic."""
import argparse
from contextlib import closing
import json
import os
from pathlib import Path
import re
import shutil
import sqlite3
import stat
import subprocess
import sys
import tempfile

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
from instance_paths import instance_path, private_directory


def validate_data(data):
    if data.is_symlink() or any(p.is_symlink() for p in data.rglob("*")):
        raise ValueError("Unexpected symlink in backup")
    if not (data / "rsa_key.pem").stat().st_size:
        raise ValueError("Missing server signing key")
    uri = (data / "db.sqlite3").as_uri() + "?mode=ro&immutable=1"
    with closing(sqlite3.connect(uri, uri=True)) as db:
        if db.execute("PRAGMA integrity_check").fetchall() != [("ok",)]:
            raise ValueError("SQLite integrity check failed")
        if db.execute("PRAGMA foreign_key_check").fetchone():
            raise ValueError("SQLite foreign key check failed")
        for table in ("users", "ciphers", "sends"):
            db.execute(f"SELECT 1 FROM {table} LIMIT 1")
        for cipher, name, size in db.execute("SELECT cipher_uuid, id, file_size FROM attachments"):
            if not all(re.fullmatch(r"[A-Za-z0-9_-]+", part) for part in (cipher, name)):
                raise ValueError("Invalid attachment reference")
            if (data / "attachments" / cipher / name).stat().st_size != size:
                raise ValueError("Incomplete attachment")


def copy_data(source, dest):
    # Online backup incorporates committed WAL pages. A write while collecting
    # associated files invalidates this attempt, so it must not be published.
    if any((source / n).is_symlink() for n in ("db.sqlite3", "db.sqlite3-wal", "db.sqlite3-shm")):
        raise ValueError("Unexpected linked database")
    uri = (source / "db.sqlite3").as_uri() + "?mode=ro"
    with closing(sqlite3.connect(uri, uri=True)) as db:
        version = db.execute("PRAGMA data_version").fetchone()
        with closing(sqlite3.connect(dest / "db.sqlite3")) as target:
            db.backup(target)
            target.execute("PRAGMA journal_mode=DELETE")
        for name in ("attachments", "sends"):
            directory = source / name
            if directory.is_symlink():
                raise ValueError("Unexpected linked vault directory")
            if directory.exists():
                shutil.copytree(directory, dest / name, symlinks=True)
        for name in ("rsa_key.pem", "config.json"):
            if name == "rsa_key.pem" or (source / name).exists():
                shutil.copyfile(source / name, dest / name, follow_symlinks=False)
        if version != db.execute("PRAGMA data_version").fetchone():
            raise RuntimeError("Vault changed during backup, retry required")
    validate_data(dest)


def restore(restic, snapshot, target):
    if snapshot != "latest" and not re.fullmatch("[a-f0-9]{8,64}", snapshot):
        raise ValueError("Use latest or a snapshot ID")
    if target.is_symlink() or any(target.iterdir()):
        raise ValueError("Restore requires an empty directory")
    restic("restore", snapshot, "--tag", "vaultwarden", "--verify", "--target", target)
    validate_data(target / "vaultwarden")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("backup", "verify", "restore"))
    parser.add_argument("--instance", required=True)
    parser.add_argument("--repository", required=True)
    parser.add_argument("--password-file", type=Path, required=True)
    parser.add_argument("--snapshot", default="latest")
    args = parser.parse_args()
    os.umask(0o077)
    if os.getuid() == 0 or os.getgid() == 0:
        raise ValueError("Run as the non-root instance owner")
    instance = instance_path(args.instance)
    repository = instance_path(args.repository)
    key = args.password_file
    info = key.lstat()
    if (not key.is_absolute() or key.resolve() != key or not stat.S_ISREG(info.st_mode)
            or info.st_uid != os.getuid() or info.st_mode & 0o077 or not info.st_size
            or key.is_relative_to(Path(__file__).resolve().parents[1])
            or any((p / ".git").exists() for p in key.parents)):
        raise ValueError("Use an absolute, private, regular password file outside version control")
    source = instance / "vaultwarden"
    if (instance.is_relative_to(repository) or repository.is_relative_to(instance)
            or key.is_relative_to(source) or key.is_relative_to(repository)):
        raise ValueError("Keep the instance, repository and recovery password separate")

    def restic(*options, cwd=None):
        result = subprocess.run(
            ["restic", "--no-cache", "-r", repository, "--password-file", key, *options],
            cwd=cwd, env={"PATH": os.defpath, "HOME": str(instance)}, capture_output=True, text=True,
        )
        if result.returncode:
            raise ValueError(f"Restic {options[0]} failed (exit {result.returncode})")
        return result.stdout

    if args.action == "backup":
        private_directory(source)
        with tempfile.TemporaryDirectory(dir=instance) as folder:
            dest = Path(folder) / "vaultwarden"
            dest.mkdir(mode=0o700)
            copy_data(source, dest)
            output = restic("backup", "--json", "--tag", "vaultwarden", ".", cwd=folder)
            print("Vaultwarden snapshot", json.loads(output.splitlines()[-1])["snapshot_id"])
    elif args.action == "verify":
        with tempfile.TemporaryDirectory(dir=instance) as folder:
            restore(restic, args.snapshot, Path(folder))
        print("Restic restore and SQLite checks passed")
    else:
        dest = Path(tempfile.mkdtemp(prefix="restore-", dir=instance))
        restore(restic, args.snapshot, dest)
        print("Restored to", dest)


if __name__ == "__main__":
    try:
        main()
    except (OSError, sqlite3.Error, ValueError, RuntimeError) as exc:
        sys.exit(f"vault backup: {exc}")

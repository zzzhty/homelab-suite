"""Private, versioned records. A plan never creates state or takes the apply lock."""
from contextlib import contextmanager
import fcntl
import json
import os
import re
import stat
from uuid import uuid4

from effective_plan import check_snapshot, named_volumes

GENERATION = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(?:\.[0-9]{1,9})?(?:Z|[+-][0-9]{2}:[0-9]{2})")

DIRECTORY = ".homelab"
VERSION = 2
LIMIT = 64 * 1024
DIR_FLAGS = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW


def check_owner(info):
    if info.st_uid != os.getuid() or info.st_mode & 0o077:
        raise ValueError("local apply history must be owned by the caller and private")


@contextmanager
def state(instance, *, update=False):
    try:
        root = os.open(instance, DIR_FLAGS)
    except OSError:
        raise ValueError("cannot open the instance for local apply history") from None
    try:
        check_owner(os.fstat(root))
        if update:
            try:
                fcntl.flock(root, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                raise ValueError("another apply is in progress for this instance") from None
        yield root
    finally:
        os.close(root)


@contextmanager
def history_dir(root, *, create=False):
    directory = None
    try:
        if create:
            try:
                os.mkdir(DIRECTORY, 0o700, dir_fd=root)
            except FileExistsError:
                pass
            os.fsync(root)
        try:
            directory = os.open(DIRECTORY, DIR_FLAGS, dir_fd=root)
        except FileNotFoundError:
            if create:
                raise
        if directory is not None:
            check_owner(os.fstat(directory))
        yield directory
    except OSError:
        raise ValueError("cannot access local apply history safely; check instance permissions") from None
    finally:
        if directory is not None:
            os.close(directory)


def has_other_project(root, project):
    with history_dir(root) as directory:
        return directory is not None and any(name.startswith("homelab-") and name.endswith(".json")
                                             and name != project + ".json" for name in os.listdir(directory))


def empty_record():
    return {"version": VERSION, "successful": {}, "volumes": {}, "pending": None, "claim_pending": False}


def unique_object(pairs):
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError("duplicate field")
    return obj


def load(root, project):
    with history_dir(root) as directory:
        return read_record(directory, project)


def read_record(directory, project):
    if directory is None:
        return empty_record()
    try:
        fd = os.open(project + ".json", os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory)
        with os.fdopen(fd, "rb") as f:
            info = os.fstat(f.fileno())
            if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
                raise ValueError("not a private regular file")
            check_owner(info)
            raw = f.read(LIMIT + 1)
    except FileNotFoundError:
        return empty_record()
    except (OSError, ValueError):
        raise ValueError("cannot read local apply history safely; preserve it and check permissions") from None
    try:
        if len(raw) > LIMIT:
            raise ValueError("history too large")
        record = json.loads(raw, object_pairs_hook=unique_object)
        fields = empty_record().keys()
        version = record["version"]
        if type(version) is not int:
            raise ValueError("unsupported schema")
        if (record.keys() != fields or record["version"] != VERSION
                or type(record["claim_pending"]) is not bool):
            raise ValueError("unsupported schema")
        check_snapshot(record["successful"])
        pending = record["pending"]
        if pending is not None:
            check_snapshot(pending)
            if not pending:
                raise ValueError("empty pending selection")
        volumes = record["volumes"]
        if record["claim_pending"] and (pending is None or record["successful"] or volumes):
            raise ValueError("invalid initial claim history")
        successful = named_volumes(record["successful"])
        if (not successful <= volumes.keys() <= successful | named_volumes(pending or {})
                or any(not GENERATION.fullmatch(stamp) for stamp in volumes.values())):
            raise ValueError("invalid volume history")
    except (AttributeError, TypeError, KeyError, ValueError, RecursionError):
        raise ValueError("invalid or unsupported local apply history; preserve it for recovery") from None
    return record


def save(root, project, record):
    with history_dir(root, create=True) as directory:
        replace_record(directory, project, record)


def replace_record(directory, project, record):
    scratch = f".{project}-{uuid4().hex}"
    created = False
    try:
        fd = os.open(scratch, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600, dir_fd=directory)
        created = True
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(record, f, sort_keys=True)
            f.write("\n")
            f.flush()
            os.fsync(f.fileno())
        os.replace(scratch, project + ".json", src_dir_fd=directory, dst_dir_fd=directory)
        created = False
    except OSError:
        raise ValueError("cannot save local apply history; check free space and permissions") from None
    finally:
        if created:
            os.unlink(scratch, dir_fd=directory)
    try:
        os.fsync(directory)
    except OSError:
        raise ValueError("local apply history was replaced, but could not be synced; check instance storage") from None

"""Private selection and per-service resources shared by setup and management."""
import os
import re
import stat

from instance_paths import private_directory

DEFAULT_SERVICES = ("homepage", "copyparty")
SERVICES = (*DEFAULT_SERVICES, "qbittorrent", "libretv", "immich", "smb", "vaultwarden", "gateway")
IMMICH_SERVICES = ("immich", "immich-database", "immich-redis", "immich-machine-learning")
SERVICE_PORTS = {"homepage": 3000, "copyparty": 8200, "qbittorrent": 8080,
                 "libretv": 8899, "immich": 2283, "smb": 1445, "gateway": 8443}
STORAGE = {"files": ("copyparty", "files"),
           "smb_share": ("smb", "smb-share"),
           "downloads": ("qbittorrent", "downloads"),
           "qbittorrent_config": ("qbittorrent", "qbittorrent-config")}
PROJECT = re.compile(r"[a-z0-9][a-z0-9-]{0,31}")
LABEL = re.compile(r"[a-z0-9][a-z0-9_-]{0,47}")
PASSWORD_FILES = {"copyparty": "copyparty-password", "libretv": "libretv-password",
                  "immich": "immich-db-password", "smb": "smb-password",
                  "qbittorrent": "qbittorrent-password"}


def read_private_file(path, limit):
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as f:
        info = os.fstat(f.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
            raise ValueError(f"{path.name} must be a regular file owned by the caller (0600)")
        return f.read(limit + 1)


def read_password(path):
    password = read_private_file(path, 66)
    if not re.fullmatch(rb"[A-Za-z0-9]{24,64}\n?", password):
        raise ValueError(f"{path.name} needs one alphanumeric value, 24–64 characters")
    return password.rstrip(b"\n").decode("ascii")


def private_config(instance):
    try:
        raw = read_private_file(instance / "private.toml", 16384)
    except OSError:
        raise ValueError("cannot open instance private.toml without following symlinks") from None
    return parse_config(raw)


def parse_config(raw):
    try:
        import tomllib
    except ImportError:
        raise ValueError("private configuration requires Python 3.11 or newer") from None
    if len(raw) > 16384:
        raise ValueError("private.toml exceeds 16 KiB")
    try:
        config = tomllib.loads(raw.decode("utf-8"))
    except (ValueError, RecursionError):
        raise ValueError("invalid TOML in private.toml") from None
    if (config.keys() - {"project", "services", "ports", "storage"}
            or not isinstance(config.get("project"), str) or "services" not in config):
        raise ValueError("expected project, services and optional ports or storage tables")
    if not PROJECT.fullmatch(config["project"]):
        raise ValueError("invalid project suffix in private.toml")
    services = config["services"]
    if (not isinstance(services, list) or not services
            or any(name not in SERVICES for name in services)
            or len(set(services)) != len(services)):
        raise ValueError("private.toml requires a nonempty list of unique supported services")
    ports = config.get("ports", {})
    storage = config.get("storage", {})
    if (not isinstance(ports, dict) or ports.keys() - SERVICE_PORTS.keys()
            or any(type(port) is not int or not 1024 <= port <= 65535 for port in ports.values())):
        raise ValueError("ports must map supported services to integers from 1024 to 65535")
    effective = SERVICE_PORTS | ports
    listeners = [effective[name] for name in services if name in effective]
    if len(listeners) != len(set(listeners)):
        raise ValueError("selected services have conflicting loopback ports")
    if (not isinstance(storage, dict) or storage.keys() - STORAGE.keys()
            or any(not isinstance(v, str) or not LABEL.fullmatch(v)
                   for v in storage.values())):
        raise ValueError("storage requires supported roles and simple lowercase directory names")
    if "gateway" in ports and not {"gateway", "vaultwarden"} <= set(services):
        raise ValueError("select gateway and vaultwarden together for a custom HTTPS port")
    if ports.keys() - set(services) or any(STORAGE[k][0] not in services for k in storage):
        raise ValueError("configure only selected services")
    return config["project"], tuple(services), effective, storage


def storage_dir(instance, role, storage):
    if role in storage:
        return instance / "storage" / role / storage[role]
    return instance / STORAGE[role][1]


def storage_paths(instance, selected, storage):
    paths = {}
    for role, (service, _) in STORAGE.items():
        if service not in selected:
            continue
        path = storage_dir(instance, role, storage)
        if role in storage:
            # Each role has its own namespace. A share cannot point at credentials or app config.
            private_directory(path.parent.parent)
            private_directory(path.parent)
        private_directory(path)
        paths["HOMELAB_" + role.upper() + "_DIR"] = str(path)
    return paths


def validate_inputs(instance, selected):
    if "vaultwarden" in selected:
        private_directory(instance / "vaultwarden")
    if "gateway" in selected:
        private_directory(instance / "tls")
        for name in ("server.crt", "server.key"):
            info = (instance / "tls" / name).lstat()
            if (not stat.S_ISREG(info.st_mode) or not info.st_size or info.st_uid != os.getuid()
                    or (name == "server.key" and info.st_mode & 0o077)):
                raise ValueError(f"provide a regular, owned {name} and keep the key private")
    for service in ("copyparty", "smb"):
        if service in selected:
            read_password(instance / PASSWORD_FILES[service])
    return {
        setting: read_password(instance / PASSWORD_FILES[service])
        for service, setting in (
            ("libretv", "HOMELAB_LIBRETV_PASSWORD"),
            ("immich", "HOMELAB_IMMICH_DB_PASSWORD"),
        )
        if service in selected
    }

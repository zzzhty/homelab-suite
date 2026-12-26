"""The non-secret projection of the Compose model used by plan and apply."""
import json
from pathlib import Path
import re
import subprocess
import sys

from instance_config import IMMICH_SERVICES, LABEL, PASSWORD_FILES, SERVICES, STORAGE

ROOT = Path(__file__).resolve().parent
SERVICE_NAMES = frozenset((*SERVICES, *IMMICH_SERVICES))
DATA_ROOTS = {default for _, default in STORAGE.values()} | {"vaultwarden"}
PART = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_.-]*")
VOLUME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,254}")
PORT = re.compile(r"(?:127\.0\.0\.1|\*):([0-9]{1,5}) -> ([0-9]{1,5})/(?:tcp|udp)")
HIDDEN_BINDS = {"copyparty": {"/run/copyparty-password": PASSWORD_FILES["copyparty"]},
                "smb": {"/run/smb-password": PASSWORD_FILES["smb"]},
                "gateway": {f"/etc/caddy/{name}": f"tls/{name}" for name in ("server.crt", "server.key")}}


def named_volumes(snapshot):
    return {mount["source"] for settings in snapshot.values() for mount in settings["mounts"].values()
            if mount["type"] == "volume"}


def bind_label(source, instance, data_dirs):
    # Compose config can re-escape literal dollars as $$.
    for candidate in (source, source.replace("$$", "$")):
        path = Path(candidate)
        if path in data_dirs:
            return path.relative_to(instance).as_posix()
        if path.is_relative_to(ROOT / "components"):
            return f"./{path.relative_to(ROOT)}"
    return None


def safe_bind(source):
    if source in DATA_ROOTS:
        return True
    parts = source.split("/")
    if len(parts) == 3 and parts[0] == "storage":
        return parts[1] in STORAGE and LABEL.fullmatch(parts[2]) is not None
    return len(parts) > 2 and parts[:2] == [".", "components"] and all(PART.fullmatch(p) for p in parts[2:])


def check_snapshot(snapshot):
    if not isinstance(snapshot, dict) or snapshot.keys() - SERVICE_NAMES:
        raise ValueError("invalid service selection")
    for service in snapshot.values():
        if service.keys() != {"ports", "mounts"} or not isinstance(service["ports"], list):
            raise ValueError("invalid service settings")
        for port in service["ports"]:
            match = PORT.fullmatch(port)
            if not match or any(not 1 <= int(value) <= 65535 for value in match.groups()):
                raise ValueError("invalid published port")
        for target, mount in service["mounts"].items():
            if (not target.startswith("/") or not all(PART.fullmatch(p) for p in target[1:].split("/"))
                    or mount.keys() != {"type", "source", "mode"} or mount["mode"] not in ("ro", "rw")):
                raise ValueError("invalid mount")
            if mount["type"] == "bind" and safe_bind(mount["source"]):
                continue
            if mount["type"] != "volume" or not VOLUME.fullmatch(mount["source"]):
                raise ValueError("invalid mount source")


def render(argv, env, instance, targets, storage_dirs):
    try:
        result = subprocess.run([*argv, "config", "--format", "json"], env=env, capture_output=True)
    except OSError:
        raise ValueError("cannot run Docker Compose; check that it is installed") from None
    if result.returncode:
        print("homelab: Docker Compose could not render the configuration; run validate privately for details",
              file=sys.stderr)
        return result.returncode, None, None

    data_dirs = set(map(Path, storage_dirs))
    if "vaultwarden" in targets:
        data_dirs.add(instance / "vaultwarden")
    try:
        model = json.loads(result.stdout)
        snapshot = {}
        for name in targets:
            service = model["services"][name]
            ports = sorted(f"{port.get('host_ip', '*')}:{port['published']} -> {port['target']}/{port['protocol']}"
                           for port in service.get("ports", []) if "published" in port)
            mounts = {}
            for mount in service.get("volumes", []):
                kind, target = mount["type"], mount["target"]
                if kind == "bind":
                    raw = mount["source"]
                    source = bind_label(raw, instance, data_dirs)
                    if source is None:
                        hidden = HIDDEN_BINDS.get(name, {}).get(target)
                        if hidden and instance / hidden in (Path(raw), Path(raw.replace("$$", "$"))):
                            continue
                        raise ValueError("unknown bind source")
                elif kind == "volume" and "source" in mount:
                    source = model["volumes"][mount["source"]]["name"]
                else:
                    raise ValueError("unknown persistent mount type")
                mounts[target] = {"type": kind, "source": source, "mode": "ro" if mount.get("read_only") else "rw"}
            snapshot[name] = {"ports": ports, "mounts": mounts}
        check_snapshot(snapshot)
        keys = {v["name"]: key for key, v in model.get("volumes", {}).items()}
        network_keys = {key for name in targets for key in model["services"][name]["networks"]}
        networks = {model["networks"][key]["name"]: key for key in network_keys}
        if len(networks) != len(network_keys) or any(not VOLUME.fullmatch(name) for name in networks):
            raise ValueError("invalid network name")
        resources = {"images": {name: model["services"][name]["image"] for name in targets},
                     "volumes": {name: keys[name] for name in named_volumes(snapshot)}, "networks": networks,
                     "configured_networks": {v["name"] for v in model["networks"].values()}}
    except (AttributeError, KeyError, TypeError, ValueError, RecursionError):
        raise ValueError("unexpected Docker Compose model; check your Docker Compose version") from None
    return 0, snapshot, resources


def mount_text(target, mount):
    return f"{mount['type'].title()}: {mount['source']} -> {target} ({mount['mode']})"


def compare(snapshot, previous):
    lines = []
    for name, settings in snapshot.items():
        if name not in previous:
            lines.append(f"{name}: no successful local baseline")
            continue
        old = previous[name]
        if old["ports"] != settings["ports"]:
            lines.append(f"{name} published ports changed:")
            lines.append("  Before ports: " + (", ".join(old["ports"]) or "none"))
            lines.append("  After ports: " + (", ".join(settings["ports"]) or "none"))
        for target in sorted(old["mounts"].keys() | settings["mounts"].keys()):
            before = old["mounts"].get(target)
            after = settings["mounts"].get(target)
            if before != after:
                lines.append(f"{name} mount {target} changed:")
                lines.append("  Before: " + (mount_text(target, before) if before else "none"))
                lines.append("  After: " + (mount_text(target, after) if after else "none"))
    return lines or ["No differences for selected services."]


def show(project, snapshot, record):
    print("Project:", project)
    print("Selected:", ", ".join(snapshot))
    for name, service in snapshot.items():
        print(f"{name}:")
        for port in service["ports"]:
            print(f"  Port: {port}")
        for target, mount in service["mounts"].items():
            print("  " + mount_text(target, mount))
    if record["pending"] is not None:
        print("Incomplete apply: an earlier attempt did not record success.")
    if record["successful"]:
        print("Comparison with the last successful local apply (not live engine state):")
        print("\n".join(compare(snapshot, record["successful"])))
    else:
        print("Local baseline: unknown (not an inventory of Docker resources).")
    print("Proposed operation: reconcile selected services; no other service is selected.")
    print("This does not compare live containers, pull images, or change services.")

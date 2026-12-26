"""Read-only Docker evidence for decisions about persistent storage."""
import json
from pathlib import Path
import re

from apply_history import GENERATION
from effective_plan import HIDDEN_BINDS, ROOT, SERVICE_NAMES, VOLUME, mount_text

PROJECT_LABEL = "com.docker.compose.project"
CONTAINER_FORMAT = ('{"id":{{json .Id}},"project":{{json (index .Config.Labels "com.docker.compose.project")}},'
                    '"service":{{json (index .Config.Labels "com.docker.compose.service")}},'
                    '"running":{{json .State.Running}},"image":{{json .Config.Image}},'
                    '"ports":{{json .NetworkSettings.Ports}},'
                    '"oneoff":{{json (index .Config.Labels "com.docker.compose.oneoff")}},"mounts":{{json .Mounts}}}')
VOLUME_FORMAT = ('{"name":{{json .Name}},"driver":{{json .Driver}},"created":{{json .CreatedAt}},'
                 '"project":{{json (index .Labels "com.docker.compose.project")}},'
                 '"key":{{json (index .Labels "com.docker.compose.volume")}},"options":{{json .Options}}}')
NETWORK_FORMAT = ('{"name":{{json .Name}},"project":{{json (index .Labels "com.docker.compose.project")}},'
                  '"key":{{json (index .Labels "com.docker.compose.network")}}}')


def check_requested(snapshot, record):
    if record["pending"] is not None and record["pending"] != snapshot:
        raise ValueError("incomplete apply has a different selection or settings; restore the pending request before retrying")
    for service, settings in snapshot.items():
        previous = record["successful"].get(service)
        if previous is None:
            continue
        old, new = previous["mounts"], settings["mounts"]
        for target in sorted(old.keys() | new.keys()):
            if old.get(target) != new.get(target):
                original = mount_text(target, old[target]) if target in old else "no mount"
                raise ValueError(f"storage change for {service} at {target}; restore the last successful setting ({original})")


def inspection(docker, *args):
    raw = docker(*args)
    try:
        result = json.loads(raw)
    except (ValueError, RecursionError):
        raise ValueError("incomplete Docker inspection; no storage identity can be established") from None
    if not isinstance(result, dict):
        raise ValueError("incomplete Docker inspection; no storage identity can be established")
    return result


def names(output, pattern=VOLUME):
    rows = output.splitlines()
    result = set(rows)
    if len(result) != len(rows) or any(not pattern.fullmatch(row) for row in result):
        raise ValueError("incomplete or ambiguous Docker inventory; verify the original project")
    return result


def check_live_mounts(service, mounts, expected, instance):
    def mismatch(target):
        raise ValueError(f"live storage does not match the requested settings for {service} at {target}; "
                         "verify the original mounts before retrying")

    if mounts is None:
        mounts = []
    if not isinstance(mounts, list):
        raise ValueError("incomplete Docker mount inspection")
    observed = set()
    for mount in mounts:
        if not isinstance(mount, dict) or mount.get("Type") not in ("bind", "volume", "tmpfs"):
            raise ValueError("incomplete or unexpected Docker mount inspection")
        if mount["Type"] == "tmpfs":
            continue
        target = mount.get("Destination")
        if not isinstance(target, str) or target in observed:
            raise ValueError("ambiguous Docker mount inspection")
        observed.add(target)
        hidden = HIDDEN_BINDS.get(service, {}).get(target)
        if hidden:
            if (mount["Type"] != "bind" or mount.get("Source") != str(instance / hidden)
                    or mount.get("RW") is not False):
                raise ValueError(f"unexpected private bind for {service}; verify its original configuration")
            continue
        wanted = expected.get(target)
        if wanted is None:
            raise ValueError(f"unexpected persistent mount for {service}; verify the original mounts before retrying")
        source = wanted["source"]
        if wanted["type"] == "bind":
            source = str(ROOT / source[2:] if source.startswith("./") else instance / source)
        actual = mount.get("Name" if wanted["type"] == "volume" else "Source")
        if (mount["Type"] != wanted["type"] or actual != source
                or mount.get("RW") is not (wanted["mode"] == "rw")):
            mismatch(target)
    for target in sorted(expected.keys() - observed):
        mismatch(target)


def volumes(docker, project, expected, previous, *, required=False):
    found = {}
    for name, key in sorted(expected.items()):
        listed = names(docker("volume", "ls", "--quiet", "--filter", f"name={name}"))
        if name not in listed:
            if required or name in previous:
                raise ValueError(f"persistent volume {name} is missing; recover the original volume before retrying")
            continue
        actual = inspection(docker, "volume", "inspect", "--format", VOLUME_FORMAT, name)
        stamp = actual.get("created")
        if (actual.get("name") != name or actual.get("driver") != "local"
                or "options" not in actual or actual["options"] not in (None, {})
                or actual.get("project") != project or actual.get("key") != key
                or not isinstance(stamp, str) or not GENERATION.fullmatch(stamp)):
            raise ValueError(f"cannot verify identity of persistent volume {name}; preserve it for recovery")
        if name in previous and previous[name] != stamp:
            raise ValueError(f"persistent volume {name} has been replaced; recover the original volume before retrying")
        found[name] = stamp
    return found


def check_networks(docker, project, expected, owned):
    found = set()
    for name, key in sorted(expected.items()):
        # A project label filter would miss a foreign network with this exact name.
        candidates = names(docker("network", "ls", "--format", "{{.Name}}", "--filter", f"name=^{re.escape(name)}$"))
        if not candidates:
            continue
        message = f"cannot verify ownership of network {name}; preserve the original project before retrying"
        if candidates != {name} or not owned:
            raise ValueError(message)
        actual = inspection(docker, "network", "inspect", "--format", NETWORK_FORMAT, name)
        if (actual.get("name"), actual.get("project"), actual.get("key")) != (name, project, key):
            raise ValueError(message)
        found.add(name)
    return found


def preflight(docker, project, instance, snapshot, resources, record, owned):
    claim_pending = record["claim_pending"]
    if not owned and not claim_pending and (record["successful"] or record["pending"] is not None):
        raise ValueError("local history exists but the ownership marker is missing; verify the original Docker engine")
    selected = set(snapshot)
    project_filter = f"label={PROJECT_LABEL}={project}"
    containers = {}
    network_names = volume_names = set()
    if owned and not record["successful"] and record["pending"] is None:
        raise ValueError("ownership marker exists without local apply history; preserve the project for recovery")
    if owned:
        ids = names(docker("container", "ls", "--all", "--quiet", "--no-trunc", "--filter", project_filter),
                    re.compile(r"[0-9a-f]{64}"))
        for ident in sorted(ids):
            row = inspection(docker, "container", "inspect", "--format", CONTAINER_FORMAT, ident)
            service = row.get("service")
            if (row.get("id") != ident or row.get("project") != project or not isinstance(service, str)
                    or service not in SERVICE_NAMES):
                raise ValueError("ambiguous Docker container ownership; preserve the original project")
            if service not in selected:
                if record["pending"] is not None and not record["successful"]:
                    raise ValueError("unexpected container in a partially applied project; verify it before retrying")
                continue
            if row.get("oneoff") not in ("False", "false") or service in containers or "mounts" not in row:
                raise ValueError(f"ambiguous Docker inventory for {service}; verify existing containers before retrying")
            containers[service] = row
            check_live_mounts(service, row["mounts"], snapshot[service]["mounts"], instance)
        if not record["successful"]:
            network_names = names(docker("network", "ls", "--format", "{{.Name}}", "--filter", project_filter))
        if not record["successful"] or resources["volumes"]:
            volume_names = names(docker("volume", "ls", "--quiet", "--filter", project_filter))
    if claim_pending and (containers or network_names or volume_names):
        raise ValueError("unexpected Compose resources before ownership was confirmed; verify the original project")
    if not record["successful"] and (network_names - resources["configured_networks"]
                                      or volume_names - resources["volumes"].keys()):
        raise ValueError("unexpected resources in a partially applied project; verify them before retrying")
    present_networks = check_networks(docker, project, resources["networks"], owned)
    if not record["successful"] and present_networks != network_names & resources["networks"].keys():
        raise ValueError("Docker network inventory changed; verify the original project before retrying")
    present = volumes(docker, project, resources["volumes"], record["volumes"])
    if present.keys() != volume_names & resources["volumes"].keys():
        raise ValueError("Docker volume inventory changed; verify the original storage before retrying")
    for service, settings in snapshot.items():
        for mount in settings["mounts"].values():
            if mount["type"] != "volume":
                continue
            name = mount["source"]
            if service in containers and name not in present:
                raise ValueError(f"Docker inventory is incomplete for {service} volume {name}")
            if (name in present and name not in record["volumes"] and service not in containers
                    and record["pending"] is None):
                raise ValueError(f"persistent volume {name} has no verified baseline or container; preserve it for recovery")
    return present, containers

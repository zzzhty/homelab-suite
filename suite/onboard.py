"""Create private instances without contacting Docker or starting services."""
import argparse
from contextlib import ExitStack
import json
import os
from pathlib import Path
import secrets
import shlex
import subprocess
import sys
import tempfile

from instance_config import (DEFAULT_SERVICES, LABEL, PASSWORD_FILES, PROJECT, SERVICE_PORTS,
                             SERVICES, STORAGE, parse_config, private_config, storage_dir,
                             storage_paths, validate_inputs)
from instance_paths import instance_location, instance_path


def selection(names, *, expand_vault=True):
    if not names or any(name not in SERVICES for name in names) or len(set(names)) != len(names):
        raise ValueError("choose unique service names from the list")
    if expand_vault and tuple(names) == ("vaultwarden",):
        return ("vaultwarden", "gateway")
    if "gateway" in names or "vaultwarden" in names:
        if set(names) != {"vaultwarden", "gateway"}:
            raise ValueError("use a dedicated instance with vaultwarden and gateway together")
    return tuple(names)


def render(project, services, ports, storage):
    lines = ["# Private instance. Keep outside Git. Never add passwords here.",
             f"project = {json.dumps(project)}", f"services = {json.dumps(services)}",
             "", "# Host ports on IPv4 loopback.", "[ports]"]
    for name in services:
        if name in SERVICE_PORTS:
            lines.append(f"{name} = {ports[name]}")
    roles = [role for role, (name, _) in STORAGE.items() if name in services]
    if roles:
        lines += ["", "# Optional folders under storage/<role>/<name>.", "[storage]"]
        for role in roles:
            lines.append(f"{role} = {json.dumps(storage[role])}" if role in storage
                         else f'# {role} = "custom"')
    raw = ("\n".join(lines) + "\n").encode()
    parse_config(raw)
    return raw


def ask(prompt, default, convert):
    while True:
        value = input(f"{prompt} [{default}] > ").strip() or default
        try:
            return convert(value)
        except ValueError as exc:
            print(f"  {exc}")


def valid_name(value):
    if not PROJECT.fullmatch(value):
        raise ValueError("Use 1–32 lowercase letters, digits or hyphens. Start with a letter or digit.")
    return value


def guide():
    project = ask("Project suffix", "demo", valid_name)
    print("Apps: homepage (dashboard), copyparty (files), smb (Samba share),")
    print("      qbittorrent (downloads), libretv (video), immich (photos).")
    print("For a dedicated password vault, choose vaultwarden alone to include its HTTPS gateway.")
    print("All published ports stay on IPv4 loopback.")
    services = ask("Services, separated by spaces or commas", " ".join(DEFAULT_SERVICES),
                   lambda text: selection(text.replace(",", " ").split()))
    ports = {}

    def port(text):
        if not text.isascii() or not text.isdigit() or len(text) > 5 or not 1024 <= int(text) <= 65535:
            raise ValueError("Choose a port from 1024 to 65535.")
        if int(text) in ports.values():
            raise ValueError("Already selected for another service.")
        return int(text)

    for name in services:
        if name in SERVICE_PORTS:
            ports[name] = ask(f"Port for {name}", str(SERVICE_PORTS[name]), port)
    storage = {}

    def folder(value):
        if value != "-" and not LABEL.fullmatch(value):
            raise ValueError("Use a lowercase name (1–48 letters, digits, - or _), starting with a letter or digit.")
        return value

    for role, (service, default) in STORAGE.items():
        if service in services:
            label = ask(f"{role}: use {default}/ (-) or name a folder under storage/{role}", "-", folder)
            if label != "-":
                storage[role] = label
    return render(project, services, ports, storage)


def prepare(stage, services, storage):
    for role, (name, _) in STORAGE.items():
        if name in services:
            storage_dir(stage, role, storage).mkdir(parents=True)
    for name in services:
        if name in PASSWORD_FILES:
            (stage / PASSWORD_FILES[name]).write_text(secrets.token_hex(24) + "\n")
    if "vaultwarden" in services:
        (stage / "vaultwarden").mkdir()
        tls = stage / "tls"
        tls.mkdir()
        result = subprocess.run([
            "openssl", "req", "-x509", "-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:P-256",
            "-nodes", "-days", "1", "-subj", "/CN=localhost", "-addext", "subjectAltName=DNS:localhost",
            "-keyout", tls / "server.key", "-out", tls / "server.crt",
        ], capture_output=True, stdin=subprocess.DEVNULL)
        if result.returncode:
            raise ValueError("OpenSSL failed to generate the temporary localhost certificate")
    storage_paths(stage, services, storage)
    validate_inputs(stage, services)


def create(path, raw, config=None):
    # Prepare inside the destination filesystem, then publish with no-clobber
    # operations. Rollback removes only entries created by this invocation.
    with ExitStack() as undo:
        if not path.exists():
            path.mkdir(mode=0o700)
            undo.callback(path.rmdir)
        instance_path(path)
        expected = {"private.toml"} if raw is None else set()
        if {p.name for p in path.iterdir()} != expected:
            raise ValueError("instance has existing files, refusing to overwrite")
        if raw is None and private_config(path) != config:
            raise ValueError("configuration changed during setup")
        with tempfile.TemporaryDirectory(dir=path) as tmp:
            stage = Path(tmp)
            if config:
                prepare(stage, config[1], config[3])
            if raw is not None:
                (stage / "private.toml").write_bytes(raw)
            for src in sorted(stage.rglob("*"), key=lambda p: p.name == "private.toml"):
                dst = path / src.relative_to(stage)
                if src.is_dir():
                    dst.mkdir(mode=0o700)
                    undo.callback(dst.rmdir)
                else:
                    src.chmod(0o600)
                    os.link(src, dst)
                    undo.callback(dst.unlink)
        undo.pop_all()


def setup(argv):
    parser = argparse.ArgumentParser(prog="homelab " + argv[0], description=__doc__)
    parser.add_argument("--instance", help="absolute destination outside Git, with an existing parent")
    template = argv[0] == "template"
    if template:
        parser.add_argument("--project", default="demo", help="project suffix (default: demo)")
        parser.add_argument("services", nargs="*", help="one or more of " + ", ".join(SERVICES))
        parser.epilog = ("Print TOML to stdout, or write only private.toml with --instance. "
                         "Select vaultwarden alone to include its HTTPS gateway in a dedicated instance.")
    else:
        parser.epilog = "Start from an empty directory or review a directory containing only private.toml."
    args = parser.parse_args(argv[1:])
    if template:
        raw = render(valid_name(args.project), selection(args.services or DEFAULT_SERVICES), SERVICE_PORTS, {})
        if not args.instance:
            sys.stdout.write(raw.decode())
            return 0
    if os.getuid() == 0 or os.getgid() == 0:
        raise ValueError("run as a non-root instance owner")
    os.umask(0o077)
    location = args.instance
    if location is None:
        location = ask("New instance directory outside Git", str(Path.home() / "homelab-instance"), str)
    path = instance_location(Path(location).expanduser())
    if path.name == ".git":
        raise ValueError("choose a directory outside Git")
    if not path.parent.is_dir():
        raise ValueError("create the parent directory first")
    existing = set()
    if path.exists():
        existing = {p.name for p in instance_path(path).iterdir()}
    if existing and (template or existing != {"private.toml"}):
        raise ValueError("instance is not empty, refusing to overwrite existing files")
    cli = shlex.quote(sys.argv[0])
    destination = shlex.quote(str(path))
    if template:
        create(path, raw)
        print("Edit private.toml, then run:")
        print(f"{cli} onboard --instance {destination}")
        return 0
    if existing:
        print("Reviewing existing private.toml. Its contents will be preserved.")
        raw = None
        config = private_config(path)
    else:
        raw = guide()
        config = parse_config(raw)
    project, services, ports, storage = config
    # An existing template is preserved verbatim. Its selection must match the files we prepare.
    selection(services, expand_vault=False)
    print(f"\nNew instance {destination} (homelab-{project})")
    for service in services:
        print(" ", service, f"127.0.0.1:{ports[service]}" if service in ports else "internal only")
        if service in PASSWORD_FILES:
            print("    Generate private file", PASSWORD_FILES[service])
    for role, (name, _) in STORAGE.items():
        if name in services:
            print("   ", role, storage_dir(path, role, storage).relative_to(path))
    if "gateway" in services:
        print("Generate a one-day self-signed localhost test certificate. No trust settings will change.")
    print("Use a new project name. This cannot recover an existing deployment. Docker will not run.")
    if input("Create these files? [y/N] > ").strip().lower() not in ("y", "yes"):
        print("Cancelled. No files created.")
        return 0
    create(path, raw, config)
    if "copyparty" in services:
        print("Copyparty login: operator. Keep copyparty-password private.")
    if "smb" in services:
        print(f"SMB share: //127.0.0.1/share (TCP port {ports['smb']}). Login: homelab. Keep smb-password private.")
    if "immich" in services:
        print("immich-db-password is for the database, not the Immich web account.")
    if "qbittorrent" in services:
        print("The generated qbittorrent-password is a target. Apply does not reset the admin login.")
        print("After deployment, use the temporary admin password from the private qBittorrent logs with:")
        print(f"{cli} credentials --sync --instance {destination} --private-config qbittorrent")
    if "gateway" in services:
        print(f"After deployment, open Vaultwarden at https://localhost:{ports['gateway']}/")
        print("Replace the test certificate before ongoing use. Vault registration stays disabled.")
    print("Instance prepared. Review the configuration and run:")
    print(f"{cli} plan --instance {destination} --private-config")
    return 0

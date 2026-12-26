import fcntl
import hashlib
import json
import os
from pathlib import Path
import shutil
import signal
import subprocess
import tempfile
import time
import unittest

ROOT = Path(__file__).resolve().parents[1]


class StarterCliTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        base = Path(tmp.name).resolve()
        self.instance = base / "instance"
        self.instance.mkdir(mode=0o700)
        (self.instance / "files").mkdir(mode=0o700)
        self.password = self.instance / "copyparty-password"
        self.password.write_text("Z" * 32 + "\n")
        self.password.chmod(0o600)
        self.log = base / "calls"
        self.owner = base / "owner"
        self.inventory = base / "inventory.json"
        fake = base / "docker"
        fake.write_text("""#!/usr/bin/env python3
import json, os, re, sys, time
from pathlib import Path

args = sys.argv[1:]
capture = Path(os.environ['CAPTURE'])
with capture.open('a') as f:
    print(json.dumps(args), file=f)
assert 'COMPOSE_FILE' not in os.environ
assert 'password' not in ' '.join(args)
if 'REAL_DOCKER' in os.environ:
    assert args[0] == 'compose' and (args[-2:] == ['config', '--quiet']
        or args[-3:] == ['config', '--format', 'json'])
    os.execv(os.environ['REAL_DOCKER'], ['docker', *args])

def hold_write(phase):
    if os.environ.get('HOLD_WRITE') != phase:
        return
    capture.with_name('write-started').touch()
    release = capture.with_name('release-write')
    deadline = time.monotonic() + 15
    while not release.exists() and time.monotonic() < deadline:
        time.sleep(0.02)
    capture.with_name('write-finished').touch()
    sys.exit(0 if release.exists() else 124)

owner = capture.with_name('owner')
owner_name = owner.with_suffix('.name')
fixture = capture.with_name('inventory.json')
inventory = json.loads(fixture.read_text()) if fixture.exists() else {}
volumes = inventory.get('volumes', {})
rows = {kind: inventory.get(kind + 's', {}) for kind in ('volume', 'container', 'network')}
if args[:2] == ['context', 'inspect']:
    print(os.environ.get('TEST_ENDPOINT', 'unix:///var/run/docker.sock'))
    sys.exit(0)
if args[0] == 'exec':
    assert args[1:4] == ['-i', 'c' * 64, 'smbclient']
    assert 'Z' * 32 not in str(args) and 'Z' * 32 not in str(os.environ)
    assert 'Z' * 32 in sys.stdin.read()
    if inventory.get('edit_during_check'):
        (Path(os.environ['HOMELAB_INSTANCE_DIR']) / 'smb-password').write_text('N' * 32)
    if inventory.get('smb_rejected'):
        print('session setup failed: NT_STATUS_LOGON_FAILURE')
        sys.exit(1)
    print('Current directory is the test share')
    sys.exit(0)
if args[0] != 'compose':
    kind, action = args[:2]
    if action == 'ls':
        if os.environ.get('LIST_RC'):
            sys.exit(int(os.environ['LIST_RC']))
        if kind == os.environ.get('UNTRACKED_KIND'):
            print('untracked-resource')
        elif args[-1].startswith('name='):
            name = args[-1][5:]
            if kind == 'network':
                for candidate, item in rows[kind].items():
                    if re.search(name, candidate):
                        for _ in range(item.get('copies', 1)):
                            print(candidate)
            elif name in rows[kind] or (kind == 'volume' and owner.exists() and owner_name.read_text() == name):
                print(name)
        elif args[-1].startswith('label=io.homelab-suite.instance-v1='):
            if owner.exists() and owner.read_text() == args[-1].rsplit('=', 1)[1]:
                print(owner_name.read_text())
        else:
            project = args[-1].split('=', 2)[2]
            for name, item in rows[kind].items():
                if item.get('project') == project:
                    print(name)
    elif (kind, action) == ('volume', 'create'):
        name = args[-1]
        project = name.removesuffix('-instance-owner')
        state = Path(os.environ['HOMELAB_INSTANCE_DIR']) / '.homelab' / (project + '.json')
        assert json.loads(state.read_text())['pending'] is not None
        if os.environ.get('CLAIM_RC'):
            sys.exit(int(os.environ['CLAIM_RC']))
        if not owner.exists():
            owner.write_text(os.environ.get('RACE_OWNER', args[3].split('=', 1)[1]))
            owner_name.write_text(name)
        hold_write('claim')
    elif action == 'inspect':
        if kind == 'volume' and owner.exists() and args[-1] == owner_name.read_text():
            print(owner.read_text())
        else:
            item = rows[kind][args[-1]]
            print(json.dumps(dict(item, name=args[-1]) if kind == 'network' else item))
    else:
        sys.exit(64)
    sys.exit(0)

up = 'up' in args
for service, key, value in (('libretv', 'LIBRETV_PASSWORD', 'L'), ('immich', 'IMMICH_DB_PASSWORD', 'I')):
    assert os.environ.get('HOMELAB_' + key) == (value * 32 if up and service in args else None)
if args[-3:] == ['config', '--format', 'json'] and os.environ['CONFIG_RC'] == '0':
    base = capture.parent
    env = dict(os.environ, DOCKER_HOST=f'unix://{base}/missing.sock', DOCKER_CONFIG=str(base / 'docker-config'))
    env.pop('DOCKER_CONTEXT', None)
    os.execve(os.environ['TEST_DOCKER_BIN'], ['docker', *args], env)
if up and 'immich' in args and not os.environ.get('SKIP_CREATE_VOLUMES'):
    project = args[args.index('-p') + 1]
    for role in ('media', 'database', 'redis', 'model-cache'):
        key = 'immich-' + role
        name = project + '_' + key
        volumes.setdefault(name, dict(name=name, driver='local', created='2026-01-01T00:00:00Z',
                                      project=project, key=key, options={}))
    fixture.write_text(json.dumps(dict(inventory, volumes=volumes)))
if up:
    hold_write('up')
if up and 'smb' in args and not os.environ.get('UP_RC') and inventory.get("smb_rejected"):
    if not os.environ.get("KEEP_MISMATCH"):
        inventory["smb_rejected"] = False
        fixture.write_text(json.dumps(inventory))
if up and os.environ.get('UP_RC'):
    print(os.environ['HOMELAB_INSTANCE_DIR'], 'raw-up-sentinel', file=sys.stderr)
sys.exit(int(os.environ['CONFIG_RC']) if 'config' in args else int(os.environ.get('UP_RC', '0')))
""")
        fake.chmod(0o700)
        docker = shutil.which("docker")
        self.assertIsNotNone(docker, "Docker Compose is required")
        self.env = dict(os.environ, PATH=f"{base}{os.pathsep}{os.environ['PATH']}", TEST_DOCKER_BIN=docker,
                        CAPTURE=str(self.log), COMPOSE_FILE="unexpected", CONFIG_RC="0")

    def run_cli(self, action, *services, instance=None, private=False, project="trial", offline=False):
        self.log.unlink(missing_ok=True)
        env = self.env
        if offline:
            docker = shutil.which("docker")
            self.assertIsNotNone(docker, "Docker Compose is required for offline model checks")
            env = dict(env, REAL_DOCKER=docker, DOCKER_CONFIG=str(self.instance.parent / "docker-config"),
                       DOCKER_HOST=f"unix://{self.instance.parent / 'missing.sock'}")
            env.pop("DOCKER_CONTEXT", None)
        result = subprocess.run(
            [str(ROOT / "homelab"), action, "--instance", str(instance or self.instance),
             *(["--private-config"] if private else ["--project", project]), *services],
            env=env, text=True, capture_output=True,
        )
        calls = [json.loads(line) for line in self.log.read_text().splitlines()] if self.log.exists() else []
        return result, calls

    def assert_read_only(self, calls):
        self.assertTrue(all((call[0] in ("volume", "container", "network") and call[1] in ("ls", "inspect"))
                            or (call[0] == "compose" and call[-3:] == ["config", "--format", "json"])
                            for call in calls), calls)

    def seed_owner(self):
        self.owner.write_text(hashlib.sha256(os.fsencode(self.instance)).hexdigest())
        self.owner.with_suffix(".name").write_text("homelab-trial-instance-owner")

    @staticmethod
    def container(service, target, source, *, rw=False):
        ident = {"homepage": "a", "copyparty": "b"}[service] * 64
        return {"id": ident, "project": "homelab-trial", "service": service, "oneoff": "False",
                "mounts": [{"Type": "bind", "Destination": target, "Source": str(source), "RW": rw}]}

    def live_containers(self, *rows, **resources):
        self.inventory.write_text(json.dumps(dict(resources, containers={row["id"]: row for row in rows})))

    def test_credentials_only_target_configured_logins_with_private_inputs(self):
        config = self.instance / "private.toml"
        config.touch(mode=0o600)
        config.write_text('project="trial"\nservices=["copyparty","libretv","immich"]\n')
        for args, reason in ((("--sync",), "libretv-password"),
                             (("smb",), "not selected"),
                             (("immich",), "application login")):
            with self.subTest(args=args):
                result, calls = self.run_cli("credentials", *args, private=True)
                self.assertEqual(result.returncode, 2)
                self.assertIn(reason, result.stderr)
                self.assertNotIn(str(self.instance), result.stderr)
                self.assertFalse(calls)
        for service in ("vaultwarden", "gateway", "immich", "homepage"):
            result, calls = self.run_cli("credentials", "--sync", service)
            self.assertEqual(result.returncode, 2)
            self.assertFalse(calls)
        result, calls = self.run_cli("apply", "--sync")
        self.assertNotEqual(result.returncode, 0)
        self.assertFalse(calls)

    def test_credentials_never_claim_a_project_or_clear_pending_apply(self):
        for option in ("--check", "--sync"):
            result, calls = self.run_cli("credentials", option, "copyparty")
            self.assertEqual(result.returncode, 2, result.stderr)
            self.assertIn("successful apply", result.stderr)
            self.assert_read_only(calls)
            self.assertFalse(self.owner.exists())
            self.assertFalse((self.instance / ".homelab").exists())
        self.env["UP_RC"] = "5"
        self.assertNotEqual(self.run_cli("apply", "copyparty")[0].returncode, 0)
        result, calls = self.run_cli("credentials", "--sync", "copyparty")
        self.assertEqual(result.returncode, 2)
        self.assertIn("incomplete apply", result.stderr)
        self.assert_read_only(calls)
        history = json.loads((self.instance / ".homelab/homelab-trial.json").read_text())
        self.assertIn("copyparty", history["pending"])

    def smb_deployment(self):
        self.password.rename(self.instance / "smb-password")
        (self.instance / "smb-share").mkdir(mode=0o700)
        result, _ = self.run_cli("apply", "smb")
        self.assertEqual(result.returncode, 0, result.stderr)
        image = next(line.split()[1] for line in (ROOT / "compose.yaml").read_text().splitlines()
                     if "image: ghcr.io/servercontainers/samba:" in line)
        return dict(id="c" * 64, service="smb", project="homelab-trial", oneoff="False", running=True,
                    image=image, ports={"445/tcp": [{"HostIp": "127.0.0.1", "HostPort": "1445"}]},
                    mounts=[dict(Type="bind", Source=str(path), Destination=target, RW=rw)
                            for path, target, rw in ((ROOT / "components/smb", "/etc/samba", False),
                                                     (self.instance / "smb-password", "/run/smb-password", False),
                                                     (self.instance / "smb-share", "/shares", True))])

    def test_credentials_refuse_foreign_or_stopped_container_before_login(self):
        live = self.smb_deployment()
        for change in ({"running": False}, {"image": "foreign"}, {"mounts": live["mounts"][::2]},
                       {"ports": {"445/tcp": [{"HostIp": "0.0.0.0", "HostPort": "1445"}]}},
                       {"ports": {"445/tcp": [{"HostIp": "127.0.0.1", "HostPort": "19000"}]}}):
            self.live_containers(live | change)
            result, calls = self.run_cli("credentials", "--sync", "smb")
            self.assertEqual(result.returncode, 2, result.stderr)
            self.assertFalse(any(c[0] == "exec" or "up" in c for c in calls))
        self.live_containers(live)
        self.env["TEST_ENDPOINT"] = "ssh://remote"
        result, calls = self.run_cli("credentials", "--sync", "smb")
        self.assertEqual(result.returncode, 2)
        self.assertFalse(any(c[0] in ("exec", "container", "volume", "network") for c in calls))

    def test_credentials_report_login_drift_without_writes_or_password_output(self):
        live = self.smb_deployment()
        for rejected, option in ((False, ()), (True, ("--check",)), (False, ("--sync",))):
            self.live_containers(live, smb_rejected=rejected)
            result, calls = self.run_cli("credentials", *option, "smb")
            self.assertEqual(result.returncode, int(rejected), result.stderr)
            self.assertIn("smb: " + ("mismatch" if rejected else "matched"), result.stdout)
            self.assertNotIn("Z" * 32, result.stdout + result.stderr + str(calls))
            self.assertFalse(any("up" in c or "create" in c for c in calls))

    def test_credentials_sync_only_recreates_mismatched_service_then_verifies(self):
        live = self.smb_deployment()
        self.live_containers(live, smb_rejected=True)
        result, calls = self.run_cli("credentials", "--sync", "smb")
        self.assertEqual(result.returncode, 0, result.stderr)
        up, = [c for c in calls if "up" in c]
        self.assertIn("--force-recreate", up)
        self.assertIn("--no-deps", up)
        self.assertEqual(up[-1], "smb")
        self.assertIn("smb: matched", result.stdout)
        history = (self.instance / ".homelab/homelab-trial.json").read_text()
        self.assertIsNone(json.loads(history)["pending"])
        self.assertNotIn("Z" * 32, result.stdout + result.stderr + history + str(calls))

    def test_credential_change_while_checking_cancels_sync(self):
        self.live_containers(self.smb_deployment(), smb_rejected=True, edit_during_check=True)
        result, calls = self.run_cli("credentials", "--sync", "smb")
        self.assertEqual(result.returncode, 2)
        self.assertIn("changed", result.stderr)
        self.assertFalse(any("up" in c for c in calls))
        self.assertNotIn("N" * 32, result.stdout + result.stderr)

    def test_post_sync_mismatch_preserves_pending_and_can_be_recovered(self):
        live = self.smb_deployment()
        self.live_containers(live, smb_rejected=True)
        self.env["KEEP_MISMATCH"] = "1"
        result, _ = self.run_cli("credentials", "--sync", "smb")
        self.assertEqual(result.returncode, 2, result.stderr)
        self.assertIn("after", result.stderr)
        history = json.loads((self.instance / ".homelab/homelab-trial.json").read_text())
        self.assertIn("smb", history["pending"])
        self.assertIn("smb", history["successful"])
        del self.env["KEEP_MISMATCH"]
        self.assertEqual(self.run_cli("apply", "smb")[0].returncode, 0)
        self.assertEqual(self.run_cli("credentials", "--check", "smb")[0].returncode, 0)

    def test_sync_failures_are_not_reported_as_password_drift(self):
        live = self.smb_deployment()
        self.live_containers(live, smb_rejected=True)
        self.env["UP_RC"] = "1"
        result, _ = self.run_cli("credentials", "--sync", "smb")
        self.assertEqual(result.returncode, 2, result.stderr)
        self.assertIn("incomplete apply", result.stderr)
        for hidden in ("raw-up-sentinel", "Z" * 32, str(self.instance)):
            self.assertNotIn(hidden, result.stderr + result.stdout)
        history = json.loads((self.instance / ".homelab/homelab-trial.json").read_text())
        self.assertIn("smb", history["pending"])

    def test_private_selection_uses_existing_ownership_and_recovery_paths(self):
        config = self.instance / "private.toml"
        config.write_text('project = "isolated"\nservices = ["homepage"]\n')
        config.chmod(0o600)
        self.password.unlink()
        result, calls = self.run_cli("apply", private=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("homelab-isolated", calls[-1])
        self.assertEqual(calls[-1][7:], ["up", "-d", "--no-deps", "homepage"])
        self.assertTrue(self.owner.exists())
        config.write_text("invalid")
        (self.instance / ".homelab/homelab-isolated.json").write_text("corrupt local history")
        result, calls = self.run_cli("stop", "homepage", "--project", "isolated", private=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertFalse(calls)
        result, calls = self.run_cli("stop", "homepage", project="isolated")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(calls[-1][7:], ["stop", "homepage"])

    def test_private_config_rejects_invalid_or_exposed_input_before_docker(self):
        config = self.instance / "private.toml"
        valid = 'project = "trial"\nservices = ["homepage"]\n'
        for body in (valid + 'password = "private-sentinel"', 'project = "private-sentinel',
                     valid.replace("trial", "bad/path"), valid.replace('"homepage"', ""),
                     valid.replace("homepage", "unknown"), valid.replace('"homepage"', '"homepage","homepage"'),
                     valid + "#" * 16384):
            config.write_text(body)
            config.chmod(0o600)
            result, calls = self.run_cli("apply", private=True)
            self.assertNotEqual(result.returncode, 0)
            self.assertNotIn("private-sentinel", result.stdout + result.stderr)
            self.assertFalse(calls)
        config.write_text(valid)
        config.chmod(0o644)
        result, calls = self.run_cli("apply", private=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertFalse(calls)
        config.chmod(0o600)
        result, calls = self.run_cli("apply", "libretv", private=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertFalse(calls)
        config.rename(self.instance / "other")
        config.symlink_to("other")
        result, calls = self.run_cli("apply", private=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertFalse(calls)

    def test_private_overrides_fail_before_docker(self):
        config = self.instance / "private.toml"
        base = 'project="trial"\nservices=["homepage","copyparty"]\n'
        for body in ('ports.homepage=8200', 'ports.homepage=true', 'ports.homepage=65536',
                     'ports.gateway=9443', 'ports.vaultwarden=8443', 'ports.libretv=8899',
                     'ports.homepage="0.0.0.0:3000"', 'storage.files="../tls"',
                     'storage.files="/etc"', 'storage.downloads="test"', 'storage.files="missing"'):
            with self.subTest(body=body):
                config.write_text(base + body)
                config.chmod(0o600)
                result, calls = self.run_cli("apply", private=True)
                self.assertNotEqual(result.returncode, 0)
                self.assertFalse(calls)
        (self.instance / "storage").symlink_to(self.instance)
        (self.instance / "files/missing").mkdir(mode=0o700)
        result, calls = self.run_cli("apply", private=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertFalse(calls)

    def test_private_compose_model_uses_only_selected_loopback_endpoints(self):
        self.env.update(HOMELAB_FILES_DIR="/untrusted", HOMELAB_HOMEPAGE_PORT="1",
                        HOMELAB_SMB_SHARE_DIR="/untrusted", HOMELAB_SMB_PORT="2")
        fake = self.instance.parent / "docker"
        fake.write_text("""#!/usr/bin/env python3
import os, sys
assert sys.argv[1] == "compose" and sys.argv[-2:] == ["config", "--quiet"]
os.execv(os.environ["REAL_DOCKER"], ["docker", *sys.argv[1:-1], "--format", "json"])
""")
        config = self.instance / "private.toml"
        ports = dict(homepage=13000, copyparty=18200, qbittorrent=18080,
                     libretv=18899, immich=12283, gateway=18443, smb=14450)
        config.write_text('project="trial"\nservices=' + json.dumps([*ports, "vaultwarden"]) +
                          '\n[ports]\n' + ''.join(f'{k}={v}\n' for k,v in ports.items()) +
                          '[storage]\nfiles="shared"\nsmb_share="shared"\ndownloads="media"\nqbittorrent_config="settings"\n')
        config.chmod(0o600)
        for name in ("storage", "storage/files", "storage/files/shared", "storage/smb_share",
                     "storage/smb_share/shared", "storage/downloads",
                     "storage/downloads/media", "storage/qbittorrent_config",
                     "storage/qbittorrent_config/settings", "tls", "vaultwarden"):
            (self.instance / name).mkdir(mode=0o700)
        for name in ("immich-db-password", "libretv-password", "smb-password", "tls/server.crt", "tls/server.key"):
            file = self.instance / name
            file.write_text("S" * 32)
            file.chmod(0o600)
        result, _ = self.run_cli("validate", private=True, offline=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertNotIn("S" * 32, result.stdout + result.stderr)
        apps = json.loads(result.stdout)["services"]
        self.assertEqual({k for k, v in apps.items() if v.get("ports")}, set(ports))
        for name, port in ports.items():
            binding, = apps[name]["ports"]
            self.assertEqual((binding["host_ip"], binding["published"]), ("127.0.0.1", str(port)))
        home = apps["homepage"]["environment"]
        self.assertEqual(home["HOMEPAGE_ALLOWED_HOSTS"], "127.0.0.1:13000")
        self.assertEqual(home["HOMEPAGE_VAR_COPYPARTY_URL"], "http://127.0.0.1:18200/")
        self.assertEqual(apps["vaultwarden"]["environment"]["DOMAIN"], "https://localhost:18443")
        qb = apps["qbittorrent"]
        self.assertEqual(qb["ports"][0]["target"], ports["qbittorrent"])
        self.assertEqual(qb["environment"]["WEBUI_PORT"], str(ports["qbittorrent"]))
        smb = apps["smb"]
        self.assertEqual(set(smb["networks"]), {"smb"})
        self.assertEqual([v["target"] for v in smb["volumes"] if not v.get("read_only")], ["/shares"])
        password, = [v for v in smb["volumes"] if v["target"] == "/run/smb-password"]
        self.assertTrue(password["read_only"])
        self.assertFalse(password["bind"]["create_host_path"])
        self.assertEqual(password["source"], str(self.instance / "smb-password"))
        for service, target, folder in (("copyparty", "/w", "files/shared"),
                                        ("smb", "/shares", "smb_share/shared"),
                                        ("qbittorrent", "/downloads", "downloads/media"),
                                        ("qbittorrent", "/config", "qbittorrent_config/settings")):
            mount, = [v for v in apps[service]["volumes"] if v["target"] == target]
            self.assertEqual(mount["source"], str(self.instance / "storage" / folder))
            self.assertFalse(mount["bind"]["create_host_path"])

    def test_private_plan_shows_storage_changes_and_restores_default(self):
        for name in ("storage", "storage/files", "storage/files/alpha", "storage/files/beta"):
            (self.instance / name).mkdir(mode=0o700)
        config = self.instance / "private.toml"
        config.touch(mode=0o600)
        for override, source in (("alpha", "storage/files/alpha"),
                                 ("beta", "storage/files/beta"), (None, "files")):
            with self.subTest(override=override):
                config.write_text('project="trial"\nservices=["copyparty"]\nports.copyparty=18200\n' +
                                  (f'storage.files="{override}"\n' if override else ""))
                before = {path: path.stat().st_mtime_ns for path in self.instance.rglob("*")}
                result, calls = self.run_cli("plan", private=True, offline=True)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertIn("Project: homelab-trial\n", result.stdout)
                self.assertIn("Selected: copyparty\n", result.stdout)
                self.assertIn(f"  Bind: {source} -> /w (rw)\n", result.stdout)
                self.assertIn("  Port: 127.0.0.1:18200 -> 3923/tcp\n", result.stdout)
                self.assertEqual(len(calls), 1)
                output = result.stdout + result.stderr
                for hidden in ("homepage:", "Z" * 32, str(self.instance), "/run/copyparty-password",
                               "XDG_CONFIG_HOME", "environment"):
                    self.assertNotIn(hidden, output)
                self.assertEqual({path: path.stat().st_mtime_ns for path in self.instance.rglob("*")}, before)

    def test_explicit_plan_ignores_private_config_and_unselected_services(self):
        for name in ("qbittorrent-config", "downloads"):
            (self.instance / name).mkdir(mode=0o700)
        config = self.instance / "private.toml"
        config.write_text('project="other"\nservices=["qbittorrent","libretv"]\nports.qbittorrent=18080\n')
        config.chmod(0o600)
        result, _ = self.run_cli("plan", "qbittorrent", offline=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("Project: homelab-trial\n", result.stdout)
        self.assertIn("Selected: qbittorrent\n", result.stdout)
        self.assertIn("  Port: 127.0.0.1:8080 -> 8080/tcp\n", result.stdout)
        self.assertIn("  Bind: qbittorrent-config -> /config (rw)\n", result.stdout)
        self.assertIn("  Bind: downloads -> /downloads (rw)\n", result.stdout)
        # Compose renders the default services and the other member of the optional profile.
        for service in ("homepage", "copyparty", "libretv"):
            self.assertNotIn(f"\n{service}:\n", result.stdout)

    def test_plan_shows_bind_when_instance_path_contains_dollars(self):
        instance = self.instance.rename(self.instance.with_name("instance$literal$$pair"))
        config = instance / "private.toml"
        config.touch(mode=0o600)
        config.write_text('project="trial"\nservices=["copyparty"]\n')
        for private, services in ((False, ("copyparty",)), (True, ())):
            with self.subTest(private=private):
                result, _ = self.run_cli("plan", *services, instance=instance, private=private, offline=True)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertIn("  Bind: files -> /w (rw)\n", result.stdout)
                output = result.stdout + result.stderr
                self.assertNotIn(instance.name, output)
                self.assertNotIn("/run/copyparty-password", output)

    def test_plan_argument_errors_hide_supplied_values(self):
        supplied = str(self.instance / "private.toml")
        for case, args in (
            ("flag takes no value", ["plan", "--instance", str(self.instance), f"--private-config={supplied}"]),
            ("unknown option", ["--instance", str(self.instance), "--project", "trial", "plan", f"--unknown={supplied}"]),
        ):
            with self.subTest(case=case):
                result = subprocess.run([str(ROOT / "homelab"), *args], env=self.env,
                                        text=True, capture_output=True)
                self.assertEqual(result.returncode, 2)
                self.assertIn("usage:", result.stderr)
                self.assertFalse(supplied in result.stdout + result.stderr, "argument error echoed a private path")
                self.assertFalse(self.log.exists())

    def test_plan_hides_instance_path_when_required_input_is_missing(self):
        self.password.unlink()
        result, calls = self.run_cli("plan", "copyparty")
        self.assertNotEqual(result.returncode, 0)
        self.assertFalse(calls)
        self.assertFalse(result.stdout)
        self.assertNotIn(str(self.instance), result.stderr)

    def test_plan_rejects_a_symlink_loop_without_disclosing_the_path(self):
        loop = self.instance.parent / "loop"
        loop.symlink_to(loop.name)
        result, calls = self.run_cli("plan", "homepage", instance=loop)
        self.assertNotEqual(result.returncode, 0)
        self.assertFalse(calls)
        self.assertIn("without symlinks", result.stderr)
        self.assertNotIn(str(loop), result.stdout + result.stderr)

    def test_plan_hides_raw_compose_output_on_render_failure(self):
        fake = self.instance.parent / "docker"
        fake.write_text("""#!/usr/bin/env python3
import os, sys
print(os.environ['HOMELAB_INSTANCE_DIR'], 'raw-model-sentinel')
print(os.environ['HOMELAB_INSTANCE_DIR'], 'raw-diagnostic-sentinel', file=sys.stderr)
sys.exit(int(os.environ['CONFIG_RC']))
""")
        for rc, expected in (("23", 23), ("0", 1)):
            with self.subTest(compose_returncode=rc):
                self.env["CONFIG_RC"] = rc
                result, _ = self.run_cli("plan", "copyparty")
                self.assertEqual(result.returncode, expected)
                self.assertFalse(result.stdout)
                self.assertIn("Docker Compose", result.stderr)
                for hidden in (str(self.instance), "raw-model-sentinel", "raw-diagnostic-sentinel"):
                    self.assertNotIn(hidden, result.stderr)

    def test_local_history_reports_diffs_and_retains_success_after_failed_apply(self):
        result, _ = self.run_cli("plan", "copyparty", offline=True)
        self.assertIn("Local baseline: unknown", result.stdout)
        result, _ = self.run_cli("apply", "copyparty")
        self.assertEqual(result.returncode, 0, result.stderr)
        result, _ = self.run_cli("plan", "copyparty", offline=True)
        self.assertIn("No differences for selected services", result.stdout)

        config = self.instance / "private.toml"
        config.write_text('project="trial"\nservices=["copyparty"]\nports.copyparty=18200\n')
        config.chmod(0o600)
        self.env["UP_RC"] = "7"
        result, _ = self.run_cli("apply", private=True)
        self.assertEqual(result.returncode, 7, result.stderr)
        self.assertNotIn("raw-up-sentinel", result.stdout + result.stderr)
        self.assertNotIn(str(self.instance), result.stdout + result.stderr)
        result, _ = self.run_cli("plan", private=True, offline=True)
        self.assertIn("Incomplete apply", result.stdout)
        self.assertIn("Before ports: 127.0.0.1:8200", result.stdout)
        self.assertIn("After ports: 127.0.0.1:18200", result.stdout)
        self.assertNotIn(str(self.instance), result.stdout + result.stderr)

    def test_subset_preserves_other_services_and_history_is_private(self):
        for services in ((), ("homepage",)):
            result, _ = self.run_cli("apply", *services)
            self.assertEqual(result.returncode, 0, result.stderr)
        directory = self.instance / ".homelab"
        history = directory / "homelab-trial.json"
        self.assertEqual(directory.stat().st_mode & 0o777, 0o700)
        self.assertEqual(history.stat().st_mode & 0o777, 0o600)
        record = json.loads(history.read_text())
        self.assertEqual(set(record["successful"]), {"homepage", "copyparty"})
        self.assertNotIn(str(self.instance), history.read_text())
        self.assertNotIn("Z" * 32, history.read_text())
        result, _ = self.run_cli("plan", offline=True)
        self.assertIn("No differences for selected services", result.stdout)

    def test_apply_rejects_invalid_or_unsafe_history_before_engine_calls(self):
        directory = self.instance / ".homelab"
        directory.mkdir(mode=0o700)
        history = directory / "homelab-trial.json"
        history.touch(mode=0o600)
        for invalid in ('bad JSON', '{"version":99,"successful":{},"volumes":{},"pending":null}',
                        json.dumps({"version": 1, "successful": {"homepage": {"ports": ["raw-fixture"], "mounts": {}}},
                                    "volumes": {}, "pending": None})):
            history.write_text(invalid)
            for action in ("plan", "apply"):
                result, calls = self.run_cli(action, "homepage")
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("history", result.stderr)
                self.assertNotIn("raw-fixture", result.stdout + result.stderr)
                self.assertTrue(all(call[0] == "compose" and "config" in call for call in calls))
        history.unlink()
        history.symlink_to(self.password)
        result, calls = self.run_cli("apply", "homepage")
        self.assertNotEqual(result.returncode, 0)
        self.assertTrue(all(call[0] == "compose" and "config" in call for call in calls))
        self.assertTrue(history.is_symlink())

    def test_competing_apply_is_refused_while_plan_can_read(self):
        fd = os.open(self.instance, os.O_RDONLY | os.O_DIRECTORY)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            result, calls = self.run_cli("apply", "homepage", project="other")
            self.assertIn("another apply is in progress", result.stderr)
            self.assertTrue(all(call[0] == "compose" and "config" in call for call in calls))
            result, _ = self.run_cli("plan", "homepage", offline=True)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertFalse((self.instance / ".homelab").exists())
        finally:
            os.close(fd)

    def assert_write_lock_survives_parent_exit(self, phase):
        base = self.instance.parent
        started = base / "write-started"
        release = base / "release-write"
        finished = base / "write-finished"

        def wait_for(path):
            deadline = time.monotonic() + 5
            while not path.exists() and time.monotonic() < deadline:
                time.sleep(0.02)
            self.assertTrue(path.exists(), f"fake Docker did not signal {path.name}")

        command = [str(ROOT / "homelab"), "apply", "--instance", str(self.instance), "--project", "trial", "homepage"]
        with subprocess.Popen(command, env=self.env | {"HOLD_WRITE": phase},
                              stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL) as first:
            try:
                wait_for(started)
                first.terminate()
                self.assertEqual(first.wait(timeout=5), -signal.SIGTERM)
                result, calls = self.run_cli("apply", "homepage")
                self.assertFalse(finished.exists(), "the first Docker write must still be in progress")
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("another apply is in progress", result.stderr)
                self.assert_read_only(calls)
            finally:
                release.touch()
                if first.poll() is None:
                    first.terminate()
                    first.wait(timeout=5)
                if started.exists():
                    wait_for(finished)

        if phase == "up":
            # Even a killed first up had a confirmed claim.
            self.owner.unlink()
        deadline = time.monotonic() + 5
        while True:
            result, calls = self.run_cli("apply", "homepage")
            if "another apply is in progress" not in result.stderr or time.monotonic() >= deadline:
                break
        if phase == "up":
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("ownership marker is missing", result.stderr)
            self.assert_read_only(calls)
            self.seed_owner()
            result, _ = self.run_cli("apply", "homepage")
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_claim_lock_survives_parent_exit(self):
        self.assert_write_lock_survives_parent_exit("claim")

    def test_compose_up_lock_survives_parent_exit(self):
        self.assert_write_lock_survives_parent_exit("up")

    def test_first_apply_refuses_a_selected_network_owned_by_another_project(self):
        network = "homelab-trial_default"
        self.live_containers(networks={network: {"project": "homelab-other", "key": "default"}})
        result, calls = self.run_cli("apply", "homepage")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn(f"cannot verify ownership of network {network}", result.stderr)
        self.assert_read_only(calls)
        self.assertFalse(self.owner.exists())
        self.assertFalse((self.instance / ".homelab").exists())

    def test_apply_checks_selected_network_identity_even_with_a_successful_baseline(self):
        (self.instance / "vaultwarden").mkdir(mode=0o700)
        network = "homelab-trial_vault"
        unrelated = {"homelab-trial_default": {"project": "homelab-other", "key": "default"},
                     network + "-other": {"project": "homelab-other", "key": "vault"}}
        self.live_containers(networks=unrelated)
        result, _ = self.run_cli("apply", "vaultwarden")
        self.assertEqual(result.returncode, 0, result.stderr)
        history = self.instance / ".homelab/homelab-trial.json"
        owned = {"project": "homelab-trial", "key": "vault"}
        unverifiable = f"cannot verify ownership of network {network}"
        for labels, reason in (({**owned, "project": "homelab-other"}, unverifiable),
                               ({**owned, "key": "raw-network-label"}, unverifiable),
                               ({**owned, "copies": 2}, "ambiguous Docker inventory")):
            with self.subTest(labels=labels):
                self.live_containers(networks={**unrelated, network: labels})
                result, calls = self.run_cli("apply", "vaultwarden")
                self.assertNotEqual(result.returncode, 0)
                self.assertIn(reason, result.stderr)
                self.assertNotIn("raw-network-label", result.stdout + result.stderr)
                self.assert_read_only(calls)
                self.assertIsNone(json.loads(history.read_text())["pending"])
        self.live_containers(networks={**unrelated, network: owned})
        result, _ = self.run_cli("apply", "vaultwarden")
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_storage_change_and_default_restore_are_refused_before_writes(self):
        for directory in ("storage", "storage/files", "storage/files/alpha", "storage/files/beta"):
            (self.instance / directory).mkdir(mode=0o700)
        config = self.instance / "private.toml"
        config.touch(mode=0o600)
        base = 'project="trial"\nservices=["copyparty"]\n'
        config.write_text(base + 'storage.files="alpha"\n')
        result, _ = self.run_cli("apply", private=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        config.write_text(base + 'storage.files="beta"\n')
        for private, selected in ((True, ()), (False, ("copyparty",))):
            with self.subTest(private=private):
                result, calls = self.run_cli("apply", *selected, private=private)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("copyparty", result.stderr)
                self.assertIn("/w", result.stderr)
                self.assertIn("storage/files/alpha", result.stderr)
                self.assertFalse(any("up" in call or call[:2] == ["volume", "create"] for call in calls))
        result, _ = self.run_cli("plan", private=True, offline=True)
        self.assertIn("Before: Bind: storage/files/alpha -> /w (rw)", result.stdout)
        self.assertIn("After: Bind: storage/files/beta -> /w (rw)", result.stdout)
        config.write_text(base + 'storage.files="alpha"\nports.copyparty=18200\n')
        result, _ = self.run_cli("apply", private=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("Before ports: 127.0.0.1:8200", result.stdout)
        self.assertIn("After ports: 127.0.0.1:18200", result.stdout)

    def test_owned_project_without_history_refuses_writes(self):
        self.seed_owner()
        for selected in (("copyparty",), ()):
            result, calls = self.run_cli("apply", *selected)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("ownership marker exists without local apply history", result.stderr)
            self.assert_read_only(calls)
            self.assertFalse((self.instance / ".homelab").exists())

    def test_renamed_project_is_blocked_with_history_or_ownership_marker(self):
        result, _ = self.run_cli("apply", "copyparty")
        self.assertEqual(result.returncode, 0, result.stderr)
        config = self.instance / "private.toml"
        config.touch(mode=0o600)
        config.write_text('project="renamed"\nservices=["copyparty"]\n')
        history = self.instance / ".homelab/homelab-trial.json"
        for evidence in ("local history", "already bound"):
            for private, selection in ((True, ()), (False, ("copyparty",))):
                with self.subTest(evidence=evidence, private=private):
                    result, calls = self.run_cli("apply", *selection, project="renamed", private=private)
                    self.assertNotEqual(result.returncode, 0)
                    self.assertIn(evidence, result.stderr)
                    self.assertIn("restore the original project suffix", result.stderr)
                    self.assert_read_only(calls)
                    self.assertFalse(history.with_name("homelab-renamed.json").exists())
            if history.exists():
                history.unlink()

    def test_pending_failure_blocks_changed_request_and_ambiguous_partial_resources(self):
        self.env["UP_RC"] = "7"
        result, _ = self.run_cli("apply")
        self.assertEqual(result.returncode, 7, result.stderr)
        del self.env["UP_RC"]
        result, calls = self.run_cli("apply", "copyparty")
        self.assertIn("restore the pending request", result.stderr)
        self.assert_read_only(calls)

        homepage = self.container("homepage", "/app/config", ROOT / "components/homepage/config")
        self.live_containers(homepage, networks={"other-network": {"project": "homelab-trial"}})
        result, calls = self.run_cli("apply")
        self.assertIn("unexpected resources in a partially applied project", result.stderr)
        self.assert_read_only(calls)
        result, _ = self.run_cli("plan", offline=True)
        self.assertIn("Incomplete apply", result.stdout)
        self.assertIn("Local baseline: unknown", result.stdout)

        self.live_containers(homepage, networks={"homelab-trial_default": {"project": "homelab-trial", "key": "default"}})
        config = self.instance / "private.toml"
        config.touch(mode=0o600)
        config.write_text('project="trial"\nservices=["copyparty","homepage"]\n')
        result, calls = self.run_cli("apply", private=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse(any(call[:2] == ["volume", "create"] for call in calls))
        result, _ = self.run_cli("plan", offline=True)
        self.assertNotIn("Incomplete apply", result.stdout)
        self.assertIn("No differences for selected services", result.stdout)

    def test_unverified_immich_volumes_cannot_publish_or_replace_a_baseline(self):
        secret = self.instance / "immich-db-password"
        secret.touch(mode=0o600)
        secret.write_text("I" * 32)
        self.env["SKIP_CREATE_VOLUMES"] = "1"
        result, _ = self.run_cli("apply", "immich")
        self.assertIn("incomplete apply", result.stderr)
        self.assertIn("persistent volume", result.stderr)
        result, _ = self.run_cli("plan", "immich", offline=True)
        self.assertIn("Incomplete apply", result.stdout)
        self.assertIn("Local baseline: unknown", result.stdout)

        del self.env["SKIP_CREATE_VOLUMES"]
        self.env["UP_RC"] = "7"
        result, _ = self.run_cli("apply", "immich")
        self.assertEqual(result.returncode, 7, result.stderr)
        del self.env["UP_RC"]
        inventory = json.loads(self.inventory.read_text())
        volumes = inventory["volumes"]
        media = "homelab-trial_immich-media"
        original = volumes.pop(media)
        self.inventory.write_text(json.dumps(inventory))
        result, calls = self.run_cli("apply", "immich")
        self.assertNotEqual(result.returncode, 0, "a retry cannot recreate storage observed during a failed apply")
        self.assertIn("is missing", result.stderr)
        self.assert_read_only(calls)
        volumes[media] = original
        self.inventory.write_text(json.dumps(inventory))
        result, _ = self.run_cli("apply", "immich")
        self.assertEqual(result.returncode, 0, result.stderr)
        for modified, reason in (
            (None, "is missing"),
            ({**original, "created": "2026-01-01T00:00:01Z"}, "has been replaced"),
            ({**original, "key": "raw-volume-sentinel"}, "cannot verify identity"),
            ({key: value for key, value in original.items() if key != "options"}, "cannot verify identity"),
        ):
            with self.subTest(reason=reason):
                volumes.pop(media, None)
                if modified is not None:
                    volumes[media] = modified
                self.inventory.write_text(json.dumps(inventory))
                result, calls = self.run_cli("apply", "immich")
                self.assertNotEqual(result.returncode, 0)
                self.assertIn(media, result.stderr)
                self.assertIn(reason, result.stderr)
                self.assertNotIn("raw-volume-sentinel", result.stdout + result.stderr)
                self.assert_read_only(calls)
        volumes[media] = original
        self.inventory.write_text(json.dumps(inventory))
        result, _ = self.run_cli("apply", "immich")
        self.assertEqual(result.returncode, 0, result.stderr)
        result, _ = self.run_cli("plan", "immich", offline=True)
        self.assertNotIn("Incomplete apply", result.stdout)
        self.assertIn("No differences for selected services", result.stdout)

    def test_pending_save_failure_cannot_create_marker_or_start_compose(self):
        history = self.instance / ".homelab"
        history.mkdir(mode=0o500)
        self.addCleanup(history.chmod, 0o700)
        result, calls = self.run_cli("apply", "homepage")
        self.assertIn("cannot save local apply history", result.stderr)
        self.assert_read_only(calls)
        self.assertFalse(self.owner.exists())

    def test_apply_targets_only_selected_service(self):
        self.password.unlink()
        result, calls = self.run_cli("apply", "homepage")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual([call[7:] for call in calls if call[0] == "compose"],
                         [["config", "--format", "json"], ["up", "-d", "--no-deps", "homepage"]])

    def test_failed_validation_stops_apply(self):
        self.env["CONFIG_RC"] = "23"
        result, calls = self.run_cli("apply")
        self.assertEqual(result.returncode, 23)
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0][-3:], ["config", "--format", "json"])

    def test_password_config_injection_is_rejected_before_compose(self):
        self.password.write_text("Z" * 32 + "\n  rw: *\n")
        result, calls = self.run_cli("apply", "copyparty")
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(calls, [])
        self.assertNotIn("Z" * 32, result.stderr)

    def test_password_symlink_and_permissive_mode_are_rejected(self):
        self.password.chmod(0o644)
        self.assertEqual(self.run_cli("validate")[1], [])
        self.assertNotEqual(self.run_cli("validate")[0].returncode, 0)
        valid = self.password.with_suffix(".original")
        self.password.rename(valid)
        valid.chmod(0o600)
        self.password.symlink_to(valid)
        self.assertNotEqual(self.run_cli("validate")[0].returncode, 0)

    def test_status_and_stop_do_not_require_password(self):
        self.assertEqual(self.run_cli("apply")[0].returncode, 0)
        self.password.unlink()
        result, calls = self.run_cli("status")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(calls[-1][-4:], ["ps", "--all", "homepage", "copyparty"])
        result, calls = self.run_cli("stop", "copyparty")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(calls[-1][-2:], ["stop", "copyparty"])

    def test_optional_apps_are_not_started_by_default(self):
        self.env["HOMELAB_LIBRETV_PASSWORD"] = "inherited"
        result, calls = self.run_cli("apply")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(calls[-1][-5:], ["up", "-d", "--no-deps", "homepage", "copyparty"])
        self.assertNotIn("--profile", calls[-1])

    def test_smb_rejects_unsafe_password_and_share_before_docker(self):
        self.env["HOMELAB_SMB_PASSWORD"] = "inherited"
        share = self.instance / "smb-share"
        share.mkdir(mode=0o700)
        password = self.instance / "smb-password"

        def refused():
            result, calls = self.run_cli("apply", "smb")
            self.assertNotEqual(result.returncode, 0)
            self.assertFalse(calls)

        refused()
        password.symlink_to(self.password)
        refused()
        password.unlink()
        self.password.rename(password)
        password.chmod(0o644)
        refused()
        password.chmod(0o600)
        share.rmdir()
        share.symlink_to(self.instance)
        refused()

    def test_smb_is_opt_in_and_preserves_storage_and_recovery(self):
        password = self.password.rename(self.instance / "smb-password")
        (self.instance / "smb-share").mkdir(mode=0o700)
        plan, _ = self.run_cli("plan", "smb", offline=True)
        self.assertEqual(plan.returncode, 0, plan.stderr)
        self.assertIn("Selected: smb\n", plan.stdout)
        self.assertIn("Port: 127.0.0.1:1445 -> 445/tcp", plan.stdout)
        self.assertIn("Bind: smb-share -> /shares (rw)", plan.stdout)
        result, calls = self.run_cli("apply", "smb")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(calls[-1][7:], ["--profile", "smb", "up", "-d", "--no-deps",
                                        "--wait", "--wait-timeout", "180", "smb"])
        history = (self.instance / ".homelab/homelab-trial.json").read_text()
        for hidden in ("smb-password", str(self.instance), password.read_text().strip()):
            self.assertNotIn(hidden, plan.stdout + plan.stderr + result.stdout + result.stderr + history)

        for folder in ("storage", "storage/smb_share", "storage/smb_share/new"):
            (self.instance / folder).mkdir(mode=0o700)
        config = self.instance / "private.toml"
        config.write_text('project="trial"\nservices=["smb"]\nstorage.smb_share="new"\n')
        config.chmod(0o600)
        result, calls = self.run_cli("apply", private=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("storage change for smb at /shares", result.stderr)
        self.assert_read_only(calls)
        password.unlink()
        for action in ("status", "stop"):
            result, calls = self.run_cli(action, "smb")
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(calls[-1][-1], "smb")

    def test_vault_and_gateway_are_separately_selected_and_recoverable(self):
        self.password.unlink()
        for service in ("vaultwarden", "gateway"):
            result, calls = self.run_cli("apply", service)
            self.assertNotEqual(result.returncode, 0)
            self.assertFalse(calls)
        (self.instance / "vaultwarden").mkdir(mode=0o700)
        result, calls = self.run_cli("apply", "vaultwarden")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(calls[-1][7:], ["--profile", "vaultwarden", "up", "-d", "--no-deps", "vaultwarden"])
        tls = self.instance / "tls"
        tls.mkdir(mode=0o700)
        (tls / "server.crt").write_text("fixture")
        key = tls / "server.key"
        key.write_text("private fixture")
        key.chmod(0o644)
        self.assertNotEqual(self.run_cli("apply", "gateway")[0].returncode, 0)
        key.chmod(0o600)
        result, calls = self.run_cli("apply", "gateway")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(calls[-1][7:], ["--profile", "gateway", "up", "-d", "--no-deps", "gateway"])
        self.assertNotIn("private fixture", str(calls) + result.stdout + result.stderr)
        result, _ = self.run_cli("plan", "vaultwarden", "gateway", offline=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("  Bind: vaultwarden -> /data (rw)\n", result.stdout)
        self.assertIn("  Bind: ./components/gateway/Caddyfile -> /etc/caddy/Caddyfile (ro)\n", result.stdout)
        self.assertIn("  Port: 127.0.0.1:8443 -> 8443/tcp\n", result.stdout)
        for hidden in ("server.key", "server.crt", "private fixture", str(self.instance), str(ROOT),
                       "SIGNUPS_ALLOWED", "environment"):
            self.assertNotIn(hidden, result.stdout + result.stderr)
        result, calls = self.run_cli("apply", "vaultwarden", "gateway")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("--wait", calls[-1])
        self.assertEqual(calls[-1][-2:], ["vaultwarden", "gateway"])
        key.unlink()
        key.symlink_to("server.crt")
        self.assertNotEqual(self.run_cli("plan", "gateway")[0].returncode, 0)
        self.assertEqual(self.run_cli("stop", "gateway")[0].returncode, 0)

    def test_private_instance_cannot_be_stored_in_another_checkout(self):
        (self.instance.parent / ".git").touch()
        result, calls = self.run_cli("apply", "homepage")
        self.assertNotEqual(result.returncode, 0)
        self.assertFalse(calls)

    def test_optional_libretv_requires_private_password_and_targets_only_libretv(self):
        self.password.unlink()
        self.env["HOMELAB_LIBRETV_PASSWORD"] = "inherited"
        result, calls = self.run_cli("apply", "libretv")
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(calls, [])

        secret = self.instance / "libretv-password"
        secret.write_text("L" * 32 + "\n")
        secret.chmod(0o600)
        result, calls = self.run_cli("plan", "libretv", offline=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(calls[-1][-5:], ["--profile", "optional", "config", "--format", "json"])
        self.assertNotIn("L" * 32, result.stdout + result.stderr)
        result, calls = self.run_cli("apply", "libretv")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(calls[-1][-6:], ["--profile", "optional", "up", "-d", "--no-deps", "libretv"])

    def test_qbittorrent_requires_private_directories_and_not_copyparty_password(self):
        self.password.unlink()
        result, calls = self.run_cli("apply", "qbittorrent")
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(calls, [])
        (self.instance / "qbittorrent-config").mkdir(mode=0o700)
        (self.instance / "downloads").mkdir(mode=0o700)
        result, calls = self.run_cli("apply", "qbittorrent")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(calls[-1][-6:], ["--profile", "optional", "up", "-d", "--no-deps", "qbittorrent"])

    def test_optional_services_can_stop_without_credentials_or_data(self):
        self.assertEqual(self.run_cli("apply", "homepage")[0].returncode, 0)
        (self.instance / "files").rmdir()
        self.password.unlink()
        result, calls = self.run_cli("stop", "qbittorrent", "libretv")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(calls[-1][-5:], ["--profile", "optional", "stop", "qbittorrent", "libretv"])

    def test_immich_selection_waits_for_declared_dependencies(self):
        self.password.unlink()
        self.env["HOMELAB_IMMICH_DB_PASSWORD"] = "not-an-instance-password"
        result, calls = self.run_cli("apply", "immich")
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(calls, [])
        secret = self.instance / "immich-db-password"
        secret.write_text("I" * 32 + "\n")
        secret.chmod(0o600)
        result, calls = self.run_cli("plan", "immich", offline=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("Selected: immich, immich-database, immich-redis, immich-machine-learning\n", result.stdout)
        for volume, target in (("media", "/data"), ("database", "/var/lib/postgresql/data"),
                               ("redis", "/data"), ("model-cache", "/cache")):
            self.assertIn(f"  Volume: homelab-trial_immich-{volume} -> {target} (rw)\n", result.stdout)
        self.assertEqual(calls[-1][-5:], ["--profile", "immich", "config", "--format", "json"])
        for hidden in ("I" * 32, "DB_PASSWORD", "POSTGRES_PASSWORD"):
            self.assertNotIn(hidden, result.stdout + result.stderr)
        result, calls = self.run_cli("apply", "immich")
        self.assertEqual(result.returncode, 0, result.stderr)
        up, = [call for call in calls if call[0] == "compose" and "up" in call]
        self.assertEqual(up[7:], ["--profile", "immich", "up", "-d", "--wait", "--wait-timeout", "180",
                                  "immich", "immich-database", "immich-redis", "immich-machine-learning"])
        self.assertNotIn("I" * 32, result.stdout + result.stderr)
        secret.unlink()
        for action in ("status", "stop"):
            result, calls = self.run_cli(action, "immich")
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(calls[-1][-4:],
                             ["immich", "immich-database", "immich-redis", "immich-machine-learning"])

    def test_immich_internal_services_are_not_independently_selectable(self):
        for service in ("immich-database", "immich-redis", "immich-machine-learning"):
            result, calls = self.run_cli("apply", service)
            self.assertNotEqual(result.returncode, 0)
            self.assertEqual(calls, [])

    def test_only_original_instance_can_manage_project(self):
        self.assertEqual(self.run_cli("apply", "homepage")[0].returncode, 0)
        same_owner = self.owner.read_text()
        self.assertEqual(self.run_cli("apply", "homepage")[0].returncode, 0)
        self.assertEqual(self.owner.read_text(), same_owner)
        other = self.instance.with_name("other")
        other.mkdir(mode=0o700)
        for action in ("apply", "status", "stop"):
            with self.subTest(action=action):
                result, calls = self.run_cli(action, "homepage", instance=other)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("not bound", result.stderr)
                self.assertEqual([call[7:] for call in calls if call[0] == "compose"],
                                 [["config", "--format", "json"]] if action == "apply" else [])

    def test_failed_first_claim_can_retry_the_same_selection(self):
        self.env["CLAIM_RC"] = "7"
        result, calls = self.run_cli("apply", "homepage")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("ownership check failed (volume create)", result.stderr)
        self.assertFalse(self.owner.exists())
        self.assertFalse(any("up" in call for call in calls))
        del self.env["CLAIM_RC"]

        result, calls = self.run_cli("apply", "copyparty")
        self.assertIn("restore the pending request", result.stderr)
        self.assert_read_only(calls)
        result, _ = self.run_cli("plan", "homepage", offline=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("Incomplete apply", result.stdout)

        config = self.instance / "private.toml"
        config.touch(mode=0o600)
        config.write_text('project="trial"\nservices=["homepage"]\n')
        result, _ = self.run_cli("apply", private=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue(self.owner.exists())

    def test_unfinished_first_claim_does_not_adopt_compose_resources(self):
        self.env["CLAIM_RC"] = "7"
        result, _ = self.run_cli("apply", "homepage")
        self.assertIn("ownership check failed (volume create)", result.stderr)
        del self.env["CLAIM_RC"]
        self.live_containers(networks={"homelab-trial_default": {"project": "homelab-trial", "key": "default"}})
        for marker_exists, reason in ((False, "untracked Compose resources"), (True, "before ownership was confirmed")):
            with self.subTest(marker_exists=marker_exists):
                if marker_exists:
                    self.seed_owner()
                result, calls = self.run_cli("apply", "homepage")
                self.assertNotEqual(result.returncode, 0)
                self.assertIn(reason, result.stderr)
                self.assert_read_only(calls)

    def test_unsupported_history_schema_refuses_writes(self):
        self.env["UP_RC"] = "7"
        self.assertEqual(self.run_cli("apply", "homepage")[0].returncode, 7)
        del self.env["UP_RC"]
        history = self.instance / ".homelab/homelab-trial.json"
        current = json.loads(history.read_text())
        unsupported = {key: current[key] for key in ("successful", "volumes", "pending")} | {"version": 1}
        history.write_text(json.dumps(unsupported))
        original = history.read_bytes()
        result, calls = self.run_cli("apply", "homepage")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("invalid or unsupported local apply history", result.stderr)
        self.assert_read_only(calls)
        self.assertEqual(history.read_bytes(), original)

    def test_untracked_resources_are_not_adopted(self):
        for kind in ("container", "network", "volume"):
            self.env["UNTRACKED_KIND"] = kind
            for action in ("apply", "status", "stop"):
                with self.subTest(kind=kind, action=action):
                    result, calls = self.run_cli(action, "homepage")
                    self.assertNotEqual(result.returncode, 0)
                    self.assertIn("untracked Compose resources", result.stderr)
                    self.assertFalse(self.owner.exists())
                    self.assertEqual([call[7:] for call in calls if call[0] == "compose"],
                                     [["config", "--format", "json"]] if action == "apply" else [])

    def test_empty_status_and_stop_do_not_claim_or_call_compose(self):
        for action in ("status", "stop"):
            with self.subTest(action=action):
                result, calls = self.run_cli(action)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertIn("No deployment found", result.stdout)
                self.assertFalse(self.owner.exists())
                self.assertFalse(any(call[0] == "compose" for call in calls))

    def test_claim_is_read_back_before_applying(self):
        self.env["RACE_OWNER"] = "another-instance"
        result, calls = self.run_cli("apply", "homepage")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("not bound", result.stderr)
        self.assertFalse(any("up" in call for call in calls))

    def test_failed_inventory_is_not_treated_as_empty(self):
        self.env["LIST_RC"] = "1"
        result, calls = self.run_cli("apply", "homepage")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("ownership check failed", result.stderr)
        self.assertFalse(self.owner.exists())
        self.assertFalse(any("up" in call for call in calls))


if __name__ == "__main__":
    unittest.main()

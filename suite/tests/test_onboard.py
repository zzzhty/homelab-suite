"""Setup is offline. No application credentials or containers are needed."""
import os
from pathlib import Path
import stat
import subprocess
import tempfile
import tomllib
import unittest

CLI = Path(__file__).resolve().parents[1] / "homelab"


class SetupTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name).resolve()
        self.instance = self.base / "new instance"
        self.docker = self.base / "docker"
        self.docker.write_text("#!/bin/sh\ntouch \"$HOME/docker-called\"\nexit 1\n")
        self.docker.chmod(0o700)
        self.env = dict(os.environ, HOME=str(self.base), PATH=f"{self.base}:{os.defpath}",
                        DOCKER_HOST="unix:///missing-suite-daemon.sock")

    def cli(self, *args, reply="", ok=True):
        result = subprocess.run([CLI, *args], input=reply, env=self.env,
                                capture_output=True, text=True, timeout=15)
        self.assertEqual(result.returncode == 0, ok, result.stderr)
        self.assertFalse((self.base / "docker-called").exists())
        return result.stdout + result.stderr

    def test_template_stdout_and_edited_file(self):
        rendered = self.cli("template", "--project", "media", "libretv", "immich")
        self.assertEqual(tomllib.loads(rendered)["services"], ["libretv", "immich"])
        self.assertFalse(self.instance.exists())
        self.cli("template", "--instance", self.instance)
        config = self.instance / "private.toml"
        self.assertEqual(list(self.instance.iterdir()), [config])
        self.assertEqual(stat.S_IMODE(config.stat().st_mode), 0o600)
        config.write_text(rendered + "\n# my edits\n")
        self.cli("template", "--instance", self.instance, ok=False)
        result = self.cli("onboard", "--instance", self.instance, reply="y\n")
        self.assertIn("# my edits", config.read_text())
        self.assertFalse((self.instance / "files").exists())
        for name in ("libretv-password", "immich-db-password"):
            password = (self.instance / name).read_text().strip()
            self.assertRegex(password, r"^[a-zA-Z0-9]{24,64}$")
            self.assertNotIn(password, result + config.read_text())
        self.cli("onboard", "--instance", self.instance, reply="y\n", ok=False)

    def test_guide_retries_invalid_choices_and_prepares_private_paths(self):
        result = self.cli("onboard", reply="\nBAD\nhome\nunknown\nhomepage,copyparty,qbittorrent\n"
                          "80\n13000\n13000\n18200\n18080\n../tls\nshared\n\nclient\nyes\n")
        root = self.base / "homelab-instance"
        config = tomllib.loads((root / "private.toml").read_text())
        self.assertEqual(config["project"], "home")
        self.assertEqual(config["ports"]["copyparty"], 18200)
        self.assertIn("plan --instance", result)
        for name in ("storage/files/shared", "downloads", "storage/qbittorrent_config/client"):
            self.assertTrue((root / name).is_dir())
        for item in (root, *root.rglob("*")):
            self.assertEqual(stat.S_IMODE(item.stat().st_mode), 0o700 if item.is_dir() else 0o600)
        self.assertNotIn((root / "copyparty-password").read_text().strip(), result)
        desired = (root / "qbittorrent-password").read_text().strip()
        self.assertRegex(desired, r"^[a-zA-Z0-9]{24,64}$")
        self.assertNotIn(desired, result + (root / "private.toml").read_text())
        self.assertIn("credentials --sync", result)

    def test_cancel_eof_invalid_and_nonempty_destinations(self):
        args = ("--instance", self.instance)
        self.cli("onboard", *args, reply="\n" * 6)
        self.cli("onboard", *args, reply="\n", ok=False)
        self.assertFalse(self.instance.exists())
        self.instance.mkdir(mode=0o700)
        (self.instance / "important").touch()
        self.cli("onboard", *args, reply="y\n", ok=False)
        self.assertEqual(len(list(self.instance.iterdir())), 1)
        (self.base / "link").symlink_to(self.instance)
        (self.base / "repo/.git").mkdir(parents=True)
        for parent in (self.base / "repo", self.base / "link", CLI.parent):
            self.cli("template", "--instance", parent / "unsafe", ok=False)
            self.assertFalse((parent / "unsafe").exists())

    def test_smb_prepares_only_its_share_and_private_login(self):
        template = tomllib.loads(self.cli("template", "smb"))
        self.assertEqual(template["services"], ["smb"])
        self.assertEqual(template["ports"], {"smb": 1445})
        self.cli("template", "smb", "vaultwarden", "gateway", ok=False)
        result = self.cli("onboard", "--instance", self.instance,
                          reply="files\nsmb\n14450\nphotos\ny\n")
        raw = (self.instance / "private.toml").read_text()
        self.assertEqual(tomllib.loads(raw)["ports"], {"smb": 14450})
        share = self.instance / "storage/smb_share/photos"
        self.assertEqual(stat.S_IMODE(share.stat().st_mode), 0o700)
        password = self.instance / "smb-password"
        self.assertEqual(stat.S_IMODE(password.stat().st_mode), 0o600)
        self.assertRegex(password.read_text().strip(), r"^[a-zA-Z0-9]{24,64}$")
        self.assertNotIn(password.read_text().strip(), raw + result)
        self.assertEqual(set(self.instance.glob("*-password")), {password})
        self.assertFalse((self.instance / "files").exists())

    def test_new_vault_includes_https_without_selecting_other_apps(self):
        template = tomllib.loads(self.cli("template", "vaultwarden"))
        self.assertEqual(template["services"], ["vaultwarden", "gateway"])
        self.assertEqual(template["ports"], {"gateway": 8443})
        self.cli("template", "homepage", "vaultwarden", ok=False)
        result = self.cli("onboard", "--instance", self.instance, reply="vault\nvaultwarden\n9443\ny\n")
        self.assertIn("https://localhost:9443", result)
        config = tomllib.loads((self.instance / "private.toml").read_text())
        self.assertEqual(config["services"], ["vaultwarden", "gateway"])
        self.assertEqual(config["ports"], {"gateway": 9443})
        self.assertTrue((self.instance / "tls/server.key").is_file())
        self.assertFalse(list(self.instance.glob("*-password")))

    def test_vault_pair_and_failed_certificate_do_not_leave_partial_instance(self):
        args = ("--instance", self.instance)
        self.cli("template", *args, "gateway", ok=False)
        self.cli("template", *args, "vaultwarden", "gateway")
        config = self.instance / "private.toml"
        pair = config.read_text()
        config.write_text('project="vault"\nservices=["vaultwarden"]\n')
        self.cli("onboard", *args, reply="yes\n", ok=False)
        self.assertEqual(list(self.instance.iterdir()), [config])
        config.write_text(pair)
        broken = self.base / "openssl"
        broken.write_text("#!/bin/sh\nexit 1\n")
        broken.chmod(0o700)
        self.cli("onboard", *args, reply="yes\n", ok=False)
        self.assertEqual([p.name for p in self.instance.iterdir()], ["private.toml"])
        broken.unlink()
        self.cli("onboard", *args, reply="yes\n")
        self.assertTrue((self.instance / "vaultwarden").is_dir())
        self.assertEqual(stat.S_IMODE((self.instance / "tls/server.key").stat().st_mode), 0o600)
        self.assertTrue((self.instance / "tls/server.crt").is_file())

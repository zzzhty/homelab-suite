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

    def test_vault_pair_and_failed_certificate_do_not_leave_partial_instance(self):
        args = ("--instance", self.instance)
        self.cli("template", *args, "gateway", ok=False)
        self.cli("template", *args, "vaultwarden", "gateway")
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

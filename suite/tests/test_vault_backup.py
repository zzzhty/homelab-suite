"""Backup behavior against temporary SQLite state, without root or a live repository."""
from pathlib import Path
import shutil
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

import sys
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import vault_backup as backup


class VaultBackupTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.source = self.root / "live"
        self.dest = self.root / "copy"
        self.dest.mkdir()
        self.attachment = self.source / "attachments" / "item" / "attachment"
        self.attachment.parent.mkdir(parents=True)
        self.attachment.write_bytes(b"file")
        (self.source / "rsa_key.pem").write_text("fixture")
        self.db = sqlite3.connect(self.source / "db.sqlite3")
        self.addCleanup(self.db.close)
        self.db.executescript("""
            PRAGMA journal_mode=WAL;
            PRAGMA wal_autocheckpoint=0;
            CREATE TABLE users (id INTEGER);
            CREATE TABLE ciphers (id INTEGER);
            CREATE TABLE sends (id INTEGER);
            CREATE TABLE attachments (cipher_uuid TEXT, id TEXT, file_size INTEGER);
            INSERT INTO attachments VALUES ('item', 'attachment', 4);
            INSERT INTO ciphers VALUES (1);
        """)

    def test_copy_sees_committed_wal_only_and_rejects_incomplete_restore(self):
        self.db.execute("INSERT INTO ciphers VALUES (2)")
        backup.copy_data(self.source, self.dest)
        copy = sqlite3.connect(self.dest / "db.sqlite3")
        self.addCleanup(copy.close)
        self.assertEqual(copy.execute("SELECT id FROM ciphers").fetchall(), [(1,)])
        (self.dest / "attachments/item/attachment").write_bytes(b"")
        with self.assertRaisesRegex(ValueError, "Incomplete attachment"):
            backup.validate_data(self.dest)

    def test_concurrent_commit_during_file_collection_aborts(self):
        copy = shutil.copyfile

        def concurrent_write(src, dst, **kwargs):
            if Path(src).name == "rsa_key.pem":
                self.db.execute("INSERT INTO ciphers VALUES (2)")
                self.db.commit()
            return copy(src, dst, **kwargs)

        with patch.object(shutil, "copyfile", side_effect=concurrent_write):
            with self.assertRaisesRegex(RuntimeError, "changed during backup"):
                backup.copy_data(self.source, self.dest)

    def test_linked_attachment_and_restore_into_live_directory_are_rejected(self):
        self.attachment.unlink()
        self.attachment.symlink_to(self.source / "rsa_key.pem")
        with self.assertRaisesRegex(ValueError, "symlink"):
            backup.copy_data(self.source, self.dest)
        with patch("subprocess.run") as restic:
            with self.assertRaisesRegex(ValueError, "empty directory"):
                backup.restore(restic, "latest", self.source)
            restic.assert_not_called()

    def test_recovery_credentials_must_not_be_in_source_or_backed_up_data(self):
        import subprocess
        for folder in ("vaultwarden", "checkout"):
            with self.subTest(folder=folder):
                instance = self.root / "instance"
                instance.mkdir(mode=0o700, exist_ok=True)
                location = instance / folder
                location.mkdir(mode=0o700)
                if folder == "checkout":
                    (location / ".git").mkdir()
                key = location / "key"
                key.write_text("isolated fixture")
                key.chmod(0o600)
                repo = self.root / "repository"
                repo.mkdir(mode=0o700, exist_ok=True)
                result = subprocess.run([sys.executable, "-IB", backup.__file__, "backup",
                                         "--instance", instance, "--repository", repo,
                                         "--password-file", key], capture_output=True, text=True)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("password", result.stderr)
                self.assertNotIn("isolated fixture", result.stderr)

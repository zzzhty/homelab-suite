"""Exercise the commit boundary without a Docker daemon."""
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import apply_history as history


class HistoryTests(unittest.TestCase):
    def test_unconfirmed_claim_history_cannot_include_data_evidence(self):
        project = "homelab-trial"
        name = project + "_immich-media"
        mount = {"type": "volume", "source": name, "mode": "rw"}
        snapshot = {"immich": {"ports": [], "mounts": {"/data": mount}}}
        intent = {**history.empty_record(), "claim_pending": True, "pending": snapshot}
        volumes = {name: "2026-01-01T00:00:00Z"}
        with tempfile.TemporaryDirectory() as instance, history.state(instance, update=True) as state:
            for invalid in ({"claim_pending": 1}, {"pending": None},
                            {"successful": snapshot, "volumes": volumes}, {"volumes": volumes}):
                with self.subTest(fields=tuple(invalid)):
                    history.save(state, project, {**intent, **invalid})
                    with self.assertRaisesRegex(ValueError, "invalid or unsupported local apply history"):
                        history.load(state, project)

    def test_successful_replacement_waits_for_the_directory_to_sync(self):
        project = "homelab-trial"
        snapshot = {"homepage": {"ports": ["127.0.0.1:3000 -> 3000/tcp"], "mounts": {}}}
        pending = {**history.empty_record(), "pending": snapshot}
        success = {**history.empty_record(), "successful": snapshot}
        with tempfile.TemporaryDirectory() as instance, history.state(instance, update=True) as state:
            history.save(state, project, pending)
            directory = (Path(instance) / history.DIRECTORY).stat()
            sync = os.fsync

            def fail_published_entry_sync(fd):
                if os.path.samestat(os.fstat(fd), directory):
                    self.assertIsNone(history.load(state, project)["pending"])
                    raise OSError("raw-sync-diagnostic")
                sync(fd)

            with patch.object(history.os, "fsync", side_effect=fail_published_entry_sync):
                with self.assertRaisesRegex(ValueError, "replaced, but could not be synced") as raised:
                    history.save(state, project, success)
            self.assertNotIn("raw-sync-diagnostic", str(raised.exception))

    def test_failed_or_interrupted_replacement_keeps_the_previous_success_and_pending(self):
        project = "homelab-trial"
        before = {"homepage": {"ports": ["127.0.0.1:3000 -> 3000/tcp"], "mounts": {}}}
        after = {"homepage": {"ports": ["127.0.0.1:3300 -> 3000/tcp"], "mounts": {}}}
        pending = {**history.empty_record(), "successful": before, "pending": after}
        success = {**history.empty_record(), "successful": after}
        for failure in (OSError, KeyboardInterrupt):
            with self.subTest(failure=failure), tempfile.TemporaryDirectory() as instance:
                with history.state(instance, update=True) as state:
                    history.save(state, project, pending)
                    with patch.object(history.os, "replace", side_effect=failure):
                        with self.assertRaises(ValueError if failure == OSError else KeyboardInterrupt):
                            history.save(state, project, success)
                    retained = history.load(state, project)
                    self.assertEqual(retained["successful"]["homepage"]["ports"], before["homepage"]["ports"])
                    self.assertIsNotNone(retained["pending"])
                    self.assertEqual(len(list((Path(instance) / history.DIRECTORY).iterdir())), 1)
                with history.state(instance, update=True) as state:
                    history.save(state, project, success)
                    self.assertIsNone(history.load(state, project)["pending"])

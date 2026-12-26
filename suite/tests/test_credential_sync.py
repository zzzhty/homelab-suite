"""Application login contracts. Real clients run against disposable containers in smoke.sh."""
from contextlib import redirect_stdout
import io
import json
from pathlib import Path
import sys
import unittest
from unittest.mock import patch
from urllib.parse import parse_qs

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import credential_sync as sync


class LoginTests(unittest.TestCase):
    def probe(self, name, replies):
        output = io.StringIO()
        with redirect_stdout(output), patch.object(sync, "request", side_effect=replies):
            try:
                return sync.check({name: ("test-container", 18080)}, {name: "Z" * 32}, {})
            finally:
                self.assertNotIn("Z" * 32, output.getvalue())
                self.assertNotIn("private-response", output.getvalue())

    def test_auth_rejection_is_different_from_unavailable_or_blocked(self):
        for name in ("copyparty", "qbittorrent", "libretv"):
            with self.subTest(service=name):
                self.assertEqual(self.probe(name, [(401, "", b""), (200, "", b"")]), [name])
                for status in (302, 403, 429, 503):
                    with self.assertRaisesRegex(ValueError, "could not be verified") as caught:
                        self.probe(name, [(status, "", b"private-response")])
                    self.assertNotIn("private-response", str(caught.exception))
                with self.assertRaisesRegex(ValueError, "could not be verified"):
                    self.probe(name, [TimeoutError("private-response")])

    def test_libretv_needs_verification_and_enabled_auth(self):
        login = (200, "access=private-response; HttpOnly", b'{"success":true}')
        for data in (b'{"verified":true,"passwordRequired":false}',
                     b'{"verified":false,"passwordRequired":true}', b"invalid"):
            with self.assertRaises(ValueError):
                self.probe("libretv", [login, (200, "", data)])
        verified = (200, "", b'{"verified":true,"passwordRequired":true}')
        self.assertFalse(self.probe("libretv", [login, verified]))

    def test_qbittorrent_requires_authenticated_session(self):
        with self.assertRaisesRegex(ValueError, "could not be verified"):
            self.probe("qbittorrent", [(401, "", b"Unauthorized"), (401, "", b"Unauthorized")])
        for status in (200, 204):
            with self.assertRaises(ValueError):
                self.probe("qbittorrent", [(status, "", b"private-response")])
        self.assertFalse(self.probe("qbittorrent", [
            (204, "QBT_SID_8080=private-response; HttpOnly", b""), (204, "", b"")]))

    def test_qbittorrent_only_changes_the_password_with_an_authorized_session(self):
        current = " +&%current!"
        desired = "Q" * 32
        ok = (204, "QBT_SID_8080=private-response; HttpOnly", b"")
        done = (204, "", b"")
        with patch.object(sync, "request", side_effect=[ok, (200, "", b""), done, ok, done]) as send:
            sync.change_qb_password(18080, current, desired)
        login, update, logout, verify, _ = send.call_args_list
        self.assertEqual(parse_qs(login.kwargs["body"])["password"], [current])
        self.assertEqual(update.args[2], "/api/v2/app/setPreferences")
        self.assertEqual(update.kwargs["headers"]["Cookie"], "QBT_SID_8080=private-response")
        self.assertEqual(json.loads(parse_qs(update.kwargs["body"])["json"][0]), {"web_ui_password": desired})
        self.assertEqual(logout.args[2], "/api/v2/auth/logout")
        self.assertEqual(parse_qs(verify.kwargs["body"])["password"], [desired])

    def test_qbittorrent_rejection_never_resets_the_login_and_failed_verification_is_visible(self):
        denied = (401, "", b"private-response")
        with patch.object(sync, "request", side_effect=[denied, (200, "", b"")]) as send:
            with self.assertRaisesRegex(ValueError, "current admin"):
                sync.change_qb_password(18080, "current", "Q" * 32)
        self.assertFalse(any(call.args[2].endswith("setPreferences") for call in send.call_args_list))
        replies = [(204, "SID=private-response", b""), (200, "", b""), (204, "", b""), denied, (200, "", b"")]
        with patch.object(sync, "request", side_effect=replies):
            with self.assertRaisesRegex(ValueError, "--check") as caught:
                sync.change_qb_password(18080, "current", "Q" * 32)
        self.assertNotIn("private-response", str(caught.exception))

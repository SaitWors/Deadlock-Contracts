import base64
import io
import json
import os
import stat
import unittest
import warnings
from contextlib import redirect_stderr, redirect_stdout
from datetime import datetime, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import Mock, patch
from urllib.parse import quote

from relay import session
from relay.steam_friends import SteamSession


NOW = datetime(2026, 11, 30, 12, tzinfo=timezone.utc)
ACCOUNT = "76561198000000444"
OTHER_ACCOUNT = "76561198000000555"
TOKEN_MARKER = "synthetic_signature_for_tests"


def cookie(expires_at, *, account=ACCOUNT, subject=ACCOUNT, audience=None):
    claims = json.dumps({"sub": subject, "aud": ["web"] if audience is None else audience, "exp": expires_at})
    payload = base64.urlsafe_b64encode(claims.encode("ascii")).decode("ascii").rstrip("=")
    return f"{account}||synthetic_header.{payload}.{TOKEN_MARKER}"


class SteamSessionTest(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "steam-login-secure"
        self.steam = SteamSession(ACCOUNT, self.path)

    def test_reports_expiry_boundaries_without_contacting_steam(self):
        with patch.object(self.steam.opener, "open") as request:
            for delta, expected in (
                (timedelta(seconds=-1), "expired"),
                (timedelta(0), "expired"),
                (timedelta(seconds=1), "expiring"),
                (timedelta(hours=24), "expiring"),
                (timedelta(hours=24, seconds=1), "valid"),
            ):
                with self.subTest(expected=expected, delta=delta):
                    expiry = int((NOW + delta).timestamp())
                    candidate = cookie(expiry, audience=["web:community"])
                    self.path.write_text(quote(candidate, safe="") + "\n", encoding="ascii")
                    self.assertEqual(self.steam.credential_status(NOW), {"credential": expected, "expires_at": expiry})
            request.assert_not_called()

    def test_missing_unreadable_and_invalid_files_are_distinct(self):
        self.assertEqual(self.steam.credential_status(NOW), {"credential": "missing"})
        self.path.write_text("", encoding="ascii")
        self.assertEqual(self.steam.credential_status(NOW), {"credential": "missing"})
        with patch("relay.steam_friends.read_limited", side_effect=PermissionError):
            self.assertEqual(self.steam.credential_status(NOW), {"credential": "unavailable"})

        expiry = int((NOW + timedelta(days=2)).timestamp())
        for candidate in (
            "invalid",
            cookie(expiry, account=OTHER_ACCOUNT),
            cookie(expiry, subject=OTHER_ACCOUNT),
            cookie(expiry, audience=["client"]),
            cookie(expiry, audience="web"),
            cookie(True),
            cookie(str(expiry)),
            "x" * 8193,
        ):
            with self.subTest(candidate_type=type(candidate)):
                self.path.write_text(candidate, encoding="ascii")
                self.assertEqual(self.steam.credential_status(NOW), {"credential": "invalid"})

    def test_manual_install_rejects_bad_replacements_without_touching_current_credential(self):
        expiry = int((NOW + timedelta(days=2)).timestamp())
        existing = cookie(expiry)
        self.path.write_text(existing, encoding="ascii")
        for candidate, expected in (
            (cookie(expiry, account=OTHER_ACCOUNT), "invalid"),
            (cookie(int(NOW.timestamp())), "expired"),
        ):
            with self.subTest(expected=expected):
                before = self.path.stat()
                result = session.install_credential(self.path, ACCOUNT, candidate, NOW)
                self.assertEqual(result["credential"], expected)
                self.assertNotIn(TOKEN_MARKER, repr(result))
                self.assertEqual(self.path.read_text(encoding="ascii"), existing)
                self.assertEqual(self.path.stat().st_mtime_ns, before.st_mtime_ns)
                self.assertEqual(list(self.path.parent.iterdir()), [self.path])

    def test_manual_install_replaces_credential_and_returns_only_metadata(self):
        self.path.write_text("replace me", encoding="ascii")
        if os.name == "posix":
            self.path.chmod(0o644)
        expiry = int((NOW + timedelta(days=2)).timestamp())
        candidate = cookie(expiry)
        with patch("os.replace", wraps=os.replace) as replace:
            result = session.install_credential(self.path, ACCOUNT, candidate, NOW)
        replace.assert_called_once()
        source, destination = map(Path, replace.call_args.args)
        self.assertEqual(destination, self.path)
        self.assertEqual(source.parent, self.path.parent)
        self.assertNotEqual(source, destination)
        expected = {"credential": "valid", "expires_at": expiry}
        self.assertEqual(result, expected)
        self.assertEqual(self.steam.credential_status(NOW), expected)
        self.assertIn(TOKEN_MARKER, self.path.read_text(encoding="ascii"))
        self.assertEqual(list(self.path.parent.iterdir()), [self.path])
        if os.name == "posix":
            installed = self.path.stat()
            self.assertEqual(stat.S_IMODE(installed.st_mode), 0o600)
            self.assertEqual(installed.st_uid, os.geteuid())

    def test_failed_atomic_replace_leaves_previous_credential_and_cleans_staging(self):
        expiry = int((NOW + timedelta(days=2)).timestamp())
        existing = cookie(expiry + 1)
        self.path.write_text(existing, encoding="ascii")
        with patch("os.replace", side_effect=OSError("simulated replace failure")):
            with self.assertRaises(OSError):
                session.install_credential(self.path, ACCOUNT, cookie(expiry), NOW)
        self.assertEqual(self.path.read_text(encoding="ascii"), existing)
        self.assertEqual(list(self.path.parent.iterdir()), [self.path])

    def test_check_command_outputs_metadata_only(self):
        expiry = int((datetime.now(timezone.utc) + timedelta(days=2)).timestamp())
        self.path.write_text(cookie(expiry), encoding="ascii")
        output = io.StringIO()
        argv = ["relay.session", "check", "--steam-id64", ACCOUNT, "--credential-file", str(self.path)]
        with patch.object(session.sys, "argv", argv), redirect_stdout(output):
            self.assertEqual(session.main(), 0)
        self.assertEqual(json.loads(output.getvalue()), {"credential": "valid", "expires_at": expiry})

    def test_install_command_refuses_a_prompt_that_cannot_hide_input(self):
        def insecure_prompt(_prompt):
            warnings.warn("simulated terminal exposing input", session.getpass.GetPassWarning)
            return TOKEN_MARKER

        filesystem_path = Mock(spec=Path)
        filesystem_path.parent.lstat.return_value = SimpleNamespace(st_uid=0, st_mode=stat.S_IFDIR | 0o700)
        output = io.StringIO()
        errors = io.StringIO()
        with (
            patch.object(session.sys, "argv", ["relay.session", "install", "--steam-id64", ACCOUNT]),
            patch.object(session.os, "geteuid", return_value=0, create=True),
            patch.object(session, "SYSTEM_CREDENTIAL", filesystem_path),
            patch.object(session, "install_credential") as install,
            patch.object(session.getpass, "getpass", side_effect=insecure_prompt),
            redirect_stdout(output),
            redirect_stderr(errors),
        ):
            self.assertEqual(session.main(), 2)
        install.assert_not_called()
        self.assertEqual(output.getvalue(), "")
        self.assertNotIn(TOKEN_MARKER, errors.getvalue())

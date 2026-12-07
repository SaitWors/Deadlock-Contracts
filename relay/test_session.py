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
from relay.protocol import RequestFailed
from relay.steam_friends import MISSING_COMMUNITY_COOKIE, SteamSession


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
        for candidate, reason in (
            ("invalid", "invalid_format"),
            (cookie(expiry, account=OTHER_ACCOUNT), "account_mismatch"),
            (cookie(expiry, subject=OTHER_ACCOUNT), "account_mismatch"),
            (cookie(expiry, audience=["client"]), "invalid_audience"),
            (cookie(expiry, audience=["web:store"]), "invalid_audience"),
            (cookie(expiry, audience=["web", "web:store"]), "invalid_audience"),
            (cookie(expiry, audience=["web", "derive"]), "invalid_audience"),
            (cookie(expiry, audience="web"), "invalid_format"),
            (cookie(True), "invalid_format"),
            (cookie(str(expiry)), "invalid_format"),
            ("x" * 8193, "invalid_format"),
        ):
            with self.subTest(reason=reason):
                self.path.write_text(candidate, encoding="ascii")
                self.assertEqual(self.steam.credential_status(NOW), {"credential": "invalid", "reason": reason})

    def test_systemd_fallback_is_missing_and_cannot_be_installed(self):
        self.path.write_text(MISSING_COMMUNITY_COOKIE, encoding="ascii")
        with patch.object(self.steam.opener, "open") as request:
            self.assertEqual(self.steam.credential_status(NOW), {"credential": "missing"})
            result = session.install_credential(self.path, ACCOUNT, MISSING_COMMUNITY_COOKIE, NOW)
            self.assertEqual(result, {"credential": "invalid", "reason": "invalid_format"})
            self.assertEqual(self.path.read_text(encoding="ascii"), MISSING_COMMUNITY_COOKIE)
            request.assert_not_called()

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


class CredentialRenewalTest(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "steam-login-secure"
        self.now = int(NOW.timestamp())
        self.existing = cookie(self.now + 3600)
        self.path.write_text(self.existing, encoding="ascii")
        self.enterContext(patch.object(session, "datetime", wraps=datetime)).now.return_value = NOW
        self.enterContext(patch.object(session.time, "time", return_value=self.now))
        self.sleep = self.enterContext(patch.object(session.time, "sleep"))

    def refresh_token(self, expires_at=None, *, subject=ACCOUNT, audiences=("web", "derive")):
        expiry = self.now + 3600 if expires_at is None else expires_at
        return cookie(expiry, subject=subject, audience=audiences).partition("||")[2]

    def test_installs_only_community_cookie_without_accessing_ingest_or_quota_files(self):
        state_files = {
            self.path.with_name("participants.json"): b"participants",
            self.path.with_name("queue.json"): b"queue",
            self.path.with_name("status.json"): b'{"container_status":"running","history":{"used":2,"limit":20}}',
        }
        for path, content in state_files.items():
            path.write_bytes(content)
        state_before = {path: path.stat().st_mtime_ns for path in state_files}

        expiry = self.now + 86401
        candidate = cookie(expiry, audience=["web:community"])
        refresh_token = self.refresh_token()
        provider = Mock(return_value=(".steamcommunity.com", candidate))
        with patch("subprocess.Popen") as process:
            report = session.renew_credential(self.path, ACCOUNT, refresh_token, provider)

        self.assertEqual(report, {"renewal": "installed", "credential": "valid", "expires_at": expiry})
        self.assertEqual(self.path.read_text(encoding="ascii"), candidate)
        self.assertEqual({path: path.read_bytes() for path in state_files}, state_files)
        self.assertEqual({path: path.stat().st_mtime_ns for path in state_files}, state_before)
        process.assert_not_called()
        provider.assert_called_once_with(refresh_token)
        self.sleep.assert_not_called()

    def test_invalid_refresh_token_is_rejected_before_provider(self):
        provider = Mock()
        for token, status, reason in (
            ("malformed", "rejected", "invalid_format"),
            (self.refresh_token(subject=OTHER_ACCOUNT), "rejected", "account_mismatch"),
            (self.refresh_token(audiences=["client", "derive"]), "rejected", "invalid_audience"),
            (self.refresh_token(audiences=["web"]), "rejected", "invalid_audience"),
            (self.refresh_token(self.now), "reauthorization_required", "expired"),
        ):
            with self.subTest(reason=reason):
                self.assertEqual(session.renew_credential(self.path, ACCOUNT, token, provider), {
                    "renewal": status, "reason": reason,
                })
        provider.assert_not_called()
        self.assertEqual(self.path.read_text(encoding="ascii"), self.existing)

    def test_rejects_bad_provider_cookie_without_changing_previous_file(self):
        expiry = self.now + 7200
        for domain, candidate, diagnostic in (
            ("store.steampowered.com", cookie(expiry), ("reason", "invalid_domain")),
            ("", cookie(expiry), ("reason", "invalid_domain")),
            ("steamcommunity.com", cookie(expiry, account=OTHER_ACCOUNT), ("reason", "account_mismatch")),
            ("steamcommunity.com", cookie(expiry, audience=["web:store"]), ("reason", "invalid_audience")),
            ("steamcommunity.com", cookie(self.now), ("credential", "expired")),
        ):
            with self.subTest(diagnostic=diagnostic):
                provider = Mock(return_value=(domain, candidate))
                report = session.renew_credential(self.path, ACCOUNT, self.refresh_token(), provider)
                self.assertEqual(report["renewal"], "rejected")
                self.assertEqual(report[diagnostic[0]], diagnostic[1])
                self.assertEqual(self.path.read_text(encoding="ascii"), self.existing)
                provider.assert_called_once()

    def test_provider_rejection_and_exceptions_do_not_expose_secrets(self):
        output, errors = io.StringIO(), io.StringIO()
        with redirect_stdout(output), redirect_stderr(errors):
            denied = Mock(side_effect=RequestFailed(403))
            rejection = session.renew_credential(self.path, ACCOUNT, self.refresh_token(), denied)
            failure = Mock(side_effect=RuntimeError(TOKEN_MARKER))
            unexpected = session.renew_credential(self.path, ACCOUNT, self.refresh_token(), failure)
        self.assertEqual(rejection, {"renewal": "reauthorization_required", "reason": "refresh_token_rejected"})
        self.assertEqual(unexpected, {"renewal": "provider_failed"})
        self.assertEqual(output.getvalue() + errors.getvalue(), "")
        denied.assert_called_once()
        failure.assert_called_once()
        self.sleep.assert_not_called()
        self.assertEqual(self.path.read_text(encoding="ascii"), self.existing)

    def test_transient_failures_are_bounded_and_respect_retry_after(self):
        provider = Mock(side_effect=[TimeoutError(), RequestFailed(429, 5), RequestFailed(503)])
        report = session.renew_credential(self.path, ACCOUNT, self.refresh_token(), provider)
        self.assertEqual(report, {"renewal": "provider_unavailable"})
        self.assertEqual(provider.call_count, 3)
        self.assertEqual([call.args for call in self.sleep.call_args_list], [(1,), (5,)])
        self.assertEqual(self.path.read_text(encoding="ascii"), self.existing)

    def test_does_not_retry_before_a_long_retry_after(self):
        provider = Mock(side_effect=RequestFailed(429, 60))
        report = session.renew_credential(self.path, ACCOUNT, self.refresh_token(), provider)
        self.assertEqual(report, {"renewal": "provider_unavailable", "retry_after_seconds": 60})
        provider.assert_called_once()
        self.sleep.assert_not_called()
        self.assertEqual(self.path.read_text(encoding="ascii"), self.existing)

    def test_expiry_during_retry_requires_manual_authorization(self):
        token = self.refresh_token(self.now + 1)
        provider = Mock(side_effect=RequestFailed(503))
        with patch.object(session.time, "time", side_effect=[self.now, self.now + 1]):
            report = session.renew_credential(self.path, ACCOUNT, token, provider)
        self.assertEqual(report, {"renewal": "reauthorization_required", "reason": "expired"})
        provider.assert_called_once()
        self.sleep.assert_called_once_with(1)
        self.assertEqual(self.path.read_text(encoding="ascii"), self.existing)

    def test_atomic_install_failure_preserves_previous_cookie(self):
        provider = Mock(return_value=("steamcommunity.com", cookie(self.now + 7200)))
        with patch.object(session.os, "replace", side_effect=OSError(TOKEN_MARKER)):
            report = session.renew_credential(self.path, ACCOUNT, self.refresh_token(), provider)
        self.assertEqual(report, {"renewal": "install_failed"})
        self.assertEqual(self.path.read_text(encoding="ascii"), self.existing)
        self.assertEqual(list(self.path.parent.iterdir()), [self.path])

    def test_cli_does_not_enable_renewal(self):
        output = io.StringIO()
        with (
            patch.object(session.sys, "argv", ["relay.session", "renew", "--steam-id64", ACCOUNT]),
            patch.object(session, "renew_credential") as renew,
            redirect_stderr(output),
            self.assertRaises(SystemExit) as result,
        ):
            session.main()
        self.assertEqual(result.exception.code, 2)
        renew.assert_not_called()

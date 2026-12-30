"""Synthetic-only tests. No Steam, sudo, system service or operator credential required."""
import io
import socket
import time
import unittest
from contextlib import redirect_stderr, redirect_stdout
from types import SimpleNamespace
from unittest.mock import Mock, patch
from urllib.parse import urlencode

from relay import portal
from relay.test_session import ACCOUNT, OTHER_ACCOUNT, TOKEN_MARKER, cookie


class FormTest(unittest.TestCase):
    def setUp(self):
        self.server = SimpleNamespace(used=False, code="123456", nonce="verification",
                                      expires=time.monotonic() + 60, submit=Mock(return_value="ok"))

    def send(self, body=None, *, host=portal.HOST, origin="http://" + portal.HOST,
             path="/", extra="", content_type="application/x-www-form-urlencoded"):
        method = "POST" if body is not None else "GET"
        request = (f"{method} {path} HTTP/1.1\r\nHost: {host}\r\nOrigin: {origin}\r\n"
                   f"Content-Type: {content_type}\r\n{extra}Content-Length: {len(body or '')}\r\n\r\n{body or ''}")
        log = io.StringIO()
        client, conn = socket.socketpair()
        with client, conn, redirect_stderr(log), redirect_stdout(log):
            client.sendall(request.encode())
            client.shutdown(socket.SHUT_WR)
            portal.Form(conn, "", self.server)
            conn.shutdown(socket.SHUT_WR)
            reply = client.recv(65536).decode()
        self.assertNotIn(TOKEN_MARKER, log.getvalue() + reply)
        return reply

    def test_isolated_no_store_once(self):
        for path in ("/", "/en"):
            form = self.send(path=path)
            for item in ("200 OK", "no-store", "Referrer-Policy: same-origin", "frame-ancestors 'none'", "form-action 'self'",
                         "default-src 'none'", 'type="password"', 'value="verification"', "123456"):
                self.assertIn(item, form)
        body = urlencode(dict(nonce="verification", value=TOKEN_MARKER))
        self.assertIn("200 OK", self.send(body, path="/en"))
        self.assertIn("403", self.send(body))
        self.assertIn("403", self.send())
        self.server.submit.assert_called_once_with(TOKEN_MARKER)

    def test_reject_cross_site_rebinding_ambiguous_and_oversized(self):
        body = urlencode(dict(nonce="verification", value=TOKEN_MARKER))
        for kw in (dict(origin="null"), dict(host="other.test"), dict(origin="https://other.test"),
                   dict(extra="Transfer-Encoding: chunked\r\n"), dict(extra="Content-Length: 1\r\n"),
                   dict(extra="Host: example.test\r\n"), dict(content_type="text/plain"), dict(path="/?x=1")):
            self.assertIn("403", self.send(body, **kw))
        for bad in (body + "&nonce=duplicate", body.replace("verification", "wrong"),
                    body + "%0Adata", body + "x" * 8192, "value=alone", "nonce=%FF&value=test"):
            self.assertIn("400", self.send(bad))
        self.server.expires = time.monotonic() - 1
        self.assertIn("403", self.send(body))
        self.server.submit.assert_not_called()


class RotationTest(unittest.TestCase):
    def test_invalid_claims_and_steam_rejection_preserve_current(self):
        now = int(time.time())
        with patch("relay.steam_friends.SteamSession._community_json", side_effect=OSError) as remote, \
             patch.object(portal, "manager_account", return_value=ACCOUNT), patch("builtins.input", return_value="YES"), \
             patch("subprocess.run") as command:
            for candidate in (cookie(now - 1), cookie(now + 600, account=OTHER_ACCOUNT),
                              cookie(now + 600, audience=["web:store"]), cookie(now + 600)):
                self.assertEqual(portal.rotate(ACCOUNT, candidate), "invalid")
            remote.assert_called_once()
            command.assert_not_called()

    def test_terminal_confirmation_and_fixed_target(self):
        with patch.object(portal, "confirm_steam"), patch("builtins.input", return_value="no") as prompt, \
             patch("relay.steam_friends.parse_community_credential", return_value=("", 1800000000)), \
             patch.object(portal, "manager_account", return_value=OTHER_ACCOUNT) as current, \
             patch("subprocess.run") as run, patch.object(portal.signal, "alarm", create=True):
            self.assertEqual(portal.rotate(ACCOUNT, TOKEN_MARKER), "cancelled")
            prompt.return_value = "YES"
            self.assertEqual(portal.rotate(ACCOUNT, TOKEN_MARKER), "cancelled")
            run.assert_not_called()
            current.return_value = ACCOUNT
            run.return_value.returncode = 1
            self.assertEqual(portal.rotate(ACCOUNT, TOKEN_MARKER), "failed")
            run.assert_called_once()
            run.reset_mock()
            run.return_value.returncode = 0
            self.assertEqual(portal.rotate(ACCOUNT, TOKEN_MARKER), "ok")
            install, = run.call_args_list
            self.assertNotIn(TOKEN_MARKER, str(install.args))
            self.assertEqual(install.kwargs["input"], TOKEN_MARKER.encode())
            self.assertIn('"restart", "contract-relay-manager.service"', portal.INSTALL)
            run.return_value.returncode = 3
            self.assertEqual(portal.rotate(ACCOUNT, TOKEN_MARKER), "restart")

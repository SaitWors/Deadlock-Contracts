"""One-shot Steam Community rotation on MCG, behind an operator's SSH local forward.

No TCP listener, public site API, browser storage, request logging or daemon.
Run as the SSH operator, never as root. The installed Relay owns validation.
"""
import os
import re
import secrets
import signal
import socketserver
import subprocess
import sys
import time
from http.server import BaseHTTPRequestHandler
from pathlib import Path
from urllib.parse import parse_qs

RELEASE = Path("/opt/contract-relay-manager/current")
UNIT = "contract-relay-manager.service"
HOST = "127.0.0.1:17461"
LIFETIME = 300
MAX_BODY = 25_000
SUDO = "/usr/bin/sudo"
SYSTEMCTL = "/usr/bin/systemctl"

# Only the fixed, local installation step runs as root. Use the root-owned
# release, never import from the SSH operator's home. No candidate in argv.
INSTALL = """
import os, signal, stat, subprocess, sys
from datetime import datetime, timezone
from relay.session import SYSTEM_CREDENTIAL, USABLE, install_credential
signal.signal(signal.SIGHUP, signal.SIG_IGN)
parent = SYSTEM_CREDENTIAL.parent.lstat()
if os.geteuid() or parent.st_uid or not stat.S_ISDIR(parent.st_mode) or parent.st_mode & 0o077:
    sys.exit(2)
result = install_credential(SYSTEM_CREDENTIAL, sys.argv[1],
    sys.stdin.buffer.read(8193).decode("ascii"), datetime.now(timezone.utc))
if result["credential"] not in USABLE:
    sys.exit(1)
try:
    subprocess.run(["/usr/bin/systemctl", "restart", "contract-relay-manager.service"],
                   check=True, timeout=40, stdin=subprocess.DEVNULL)
except (OSError, subprocess.SubprocessError):
    sys.exit(3)
"""


def manager_account():
    pid = subprocess.check_output(
        [SYSTEMCTL, "show", UNIT, "-p", "MainPID", "--value"], text=True, timeout=5,
    ).strip()
    if not pid.isdecimal() or pid == "0":
        raise ValueError("Inactive service")
    args = Path(f"/proc/{pid}/cmdline").read_bytes().decode().strip("\0").split("\0")
    if "--steam-auto-enrollment" not in args or args.count("--steam-id64") != 1:
        raise ValueError("Not a single automatic Steam account")
    account = args[args.index("--steam-id64") + 1]
    if not re.fullmatch(r"[0-9]{17}", account):
        raise ValueError("Invalid account")
    return account


def confirm_steam(account, candidate):
    from relay.steam_friends import SteamSession, parse_community_credential

    # No disk copy during validation. Never accept invitations in the portal.
    class Candidate(SteamSession):
        def _community_credential(self, now=None):
            return parse_community_credential(candidate, self.account, time.time())

    Candidate(account, None).relationships()


def rotate(account, candidate):
    from relay.steam_friends import parse_community_credential

    try:
        _, expiry = parse_community_credential(candidate, account, time.time())
    except Exception:
        return "invalid"
    print("New session expires (UTC):", time.strftime("%Y-%m-%d %H:%M:%S", time.gmtime(expiry)), flush=True)
    if input("Type YES here to check Steam, replace the session and restart the manager: ") != "YES":
        return "cancelled"
    if manager_account() != account:
        return "cancelled"
    try:
        confirm_steam(account, candidate)
    except Exception:
        return "invalid"
    # A confirmed update must finish even if the form's input window closes.
    signal.alarm(0)
    installed = subprocess.run(
        [SUDO, "-n", "/usr/bin/python3", "-E", "-s", "-B", "-c", INSTALL, account],
        cwd=RELEASE, input=candidate.encode("ascii"), stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL, timeout=55,
    )
    return {0: "ok", 3: "restart"}.get(installed.returncode, "failed")


MESSAGES = {
    "ok": ("Cookie обновлена. Проверьте следующий отчёт в админке.", "Cookie updated. Check the next admin report."),
    "invalid": ("Steam не подтвердил сессию. Замены не было.", "Session not confirmed. No change made."),
    "cancelled": ("Замена отменена.", "Replacement cancelled."),
    "failed": ("Ошибка установки. Проверьте состояние на MCG.", "Installation failed. Check MCG status."),
    "restart": ("Cookie записана. Проверьте запуск менеджера.", "Cookie saved. Check the manager restart."),
    "denied": ("Запрос отклонён.", "Request denied."),
}


def page(en, code, nonce, result=None):
    def tr(ru, english):
        return english if en else ru

    content = f"<p>{tr(*MESSAGES[result])}</p>" if result else f"""
<p>{tr("Сверьте код с терминалом MCG", "Match this code with the MCG terminal")} <b>{code}</b></p>
<form action="{'/en' if en else '/'}" method="post" autocomplete="off">
<input type="hidden" name="nonce" value="{nonce}">
<label>steamLoginSecure
<input type="password" name="value" required maxlength="8192" autocomplete="off" spellcheck="false"></label>
<p>{tr("Только значение cookie служебного аккаунта. После отправки введите YES в терминале SSH.",
       "Relay account cookie value only. After submitting, type YES in the SSH terminal.")}</p>
<button>{tr("Проверить в Steam", "Check with Steam")}</button></form>"""
    return f"""<!doctype html><html lang="{'en' if en else 'ru'}"><meta charset=utf-8>
<meta name=viewport content="width=device-width, initial-scale=1"><title>Contract Relay · Steam Community</title>
<style>body{{margin:10vh auto;padding:1rem;max-width:28rem;background:#141a1d;color:#f6efdb;
font:1rem/1.5 system-ui}}h1{{font:2rem Georgia}}b{{color:#f5ce86;letter-spacing:.14em}}
input,button{{box-sizing:border-box;width:100%;padding:.85rem;font:inherit;border:1px solid #576266;
background:#21292d;color:inherit;border-radius:.35rem}}button{{background:#f5ce86;color:#191e22;
font-weight:650;cursor:pointer}}p{{color:#c6cecb}}</style>
<main>MCG · CONTRACT RELAY<h1>Steam Community</h1>{content}</main></html>""".encode()


class Form(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def send_error(self, *args, **kwargs):
        self.respond(400, "denied")

    def respond(self, status, result=None):
        data = page(getattr(self, "path", "") == "/en", self.server.code, self.server.nonce, result)
        self.send_response(status)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        # A no-referrer policy would serialize a same-origin form POST's Origin as null.
        self.send_header("Referrer-Policy", "same-origin")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Security-Policy", "default-src 'none'; style-src 'unsafe-inline'; "
                         "frame-ancestors 'none'; base-uri 'none'; form-action 'self'")
        self.end_headers()
        self.wfile.write(data)

    def valid(self):
        return (self.path in ("/", "/en") and self.headers.get_all("Host") == [HOST]
                and not self.server.used and time.monotonic() < self.server.expires)

    def do_GET(self):
        if not self.valid():
            return self.respond(403, "denied")
        self.respond(200)

    def do_POST(self):
        h = self.headers
        if (not self.valid() or h.get_all("Origin") != ["http://" + HOST]
                or h.get_all("Content-Type") != ["application/x-www-form-urlencoded"]
                or "Transfer-Encoding" in h or len(h.get_all("Content-Length", [])) != 1
                or not re.fullmatch("[0-9]{1,5}", h["Content-Length"])
                or not 1 <= int(h["Content-Length"]) <= MAX_BODY):
            return self.respond(403, "denied")
        try:
            raw = self.rfile.read(int(h["Content-Length"]))
            if len(raw) != int(h["Content-Length"]):
                raise ValueError
            fields = parse_qs(raw.decode("ascii"), strict_parsing=True, errors="strict", max_num_fields=2)
            if set(fields) != {"nonce", "value"} or not secrets.compare_digest(fields["nonce"][0], self.server.nonce):
                raise ValueError
            value = fields["value"][0].strip()
            if not value.isascii() or not 1 <= len(value) <= 8192 or not value.isprintable():
                raise ValueError
        except (ValueError, TypeError):
            return self.respond(400, "denied")
        if not self.valid():
            return self.respond(403, "denied")
        self.server.used = True
        result = self.server.submit(value)
        print("Relay:", result, flush=True)
        self.respond(200 if result == "ok" else 422, result)


def serve(path, submit):
    class PrivateServer(socketserver.UnixStreamServer):
        def get_request(self):
            conn, peer = super().get_request()
            conn.settimeout(8)
            return conn, peer

        def handle_error(self, *args):
            print("Relay: request failed", file=sys.stderr)

    with PrivateServer(str(path), Form) as server:
        server.timeout = 1
        server.used = False
        server.expires = time.monotonic() + LIFETIME
        server.submit = submit
        server.nonce = secrets.token_hex(32)
        server.code = f"{secrets.randbelow(1_000_000):06}"
        print("READY", server.code, "· 5 min · 127.0.0.1:17461", flush=True)
        while not server.used and time.monotonic() < server.expires:
            server.handle_request()


def stop_session(*_):
    raise SystemExit("Relay: session closed.")


def main():
    if (len(sys.argv) != 2 or not re.fullmatch("[a-f0-9]{32}", sys.argv[1])
            or not sys.stdin.isatty() or os.geteuid() == 0):
        sys.exit("Run the command from Relay admin as the SSH operator.")
    os.umask(0o077)
    account = manager_account()
    sys.path.insert(0, str(RELEASE.resolve(strict=True)))
    subprocess.run([SUDO, "-v"], check=True)
    rules = subprocess.check_output([SUDO, "-n", "-l"], timeout=8)
    if re.search(rb"\b(?:log_input|log_stdin)\b", rules, re.I):
        sys.exit("Relay: sudo input logging detected. Do not enter a cookie.")
    directory = Path("/tmp/contract-relay-portal-" + sys.argv[1])
    directory.mkdir(mode=0o700)
    path = directory / "session.sock"
    try:
        for sig in (signal.SIGALRM, signal.SIGHUP, signal.SIGTERM):
            signal.signal(sig, stop_session)
        signal.alarm(LIFETIME)
        serve(path, lambda value: rotate(account, value))
    finally:
        signal.alarm(0)
        path.unlink(missing_ok=True)
        directory.rmdir()


if __name__ == "__main__":
    try:
        main()
    except (OSError, EOFError, ValueError, IndexError, KeyboardInterrupt, subprocess.SubprocessError):
        sys.exit("Relay: check the service and operator permissions on MCG.")

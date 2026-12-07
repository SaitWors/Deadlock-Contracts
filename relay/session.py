"""Inspect or replace the Relay manager's Steam Community credential offline."""

import argparse
import getpass
import json
import os
import stat
import sys
import tempfile
import time
import warnings
from collections.abc import Callable
from datetime import datetime, timezone
from pathlib import Path

from .protocol import RequestFailed
from .steam_friends import (
    COMMUNITY, SteamCredentialFailure, SteamSession, credential_metadata, parse_community_credential,
    steam_id64, steam_token_claims,
)


SYSTEM_CREDENTIAL = Path("/etc/contract-relay-manager/steam-login-secure")
USABLE = {"valid", "expiring"}
RENEWAL_ATTEMPTS = 3
MAX_RENEWAL_RETRY_DELAY = 30


def install_credential(path: Path, account: str, candidate: str, now: datetime) -> dict:
    """Return inspection metadata. Replace the file only after successful validation."""
    timestamp = now.timestamp()
    try:
        _, expires_at = parse_community_credential(candidate, steam_id64(account), timestamp)
    except SteamCredentialFailure as error:
        return error.metadata()
    descriptor, temporary = tempfile.mkstemp(prefix=f".{path.name}.", dir=path.parent)
    try:
        with os.fdopen(descriptor, "wb") as handle:
            handle.write(candidate.strip().encode("ascii"))
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
        if hasattr(os, "O_DIRECTORY"):
            directory = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
            try:
                os.fsync(directory)
            finally:
                os.close(directory)
    finally:
        Path(temporary).unlink(missing_ok=True)
    return credential_metadata(expires_at, timestamp)


def renew_credential(
    path: Path, account: str, refresh_token: str, provider: Callable[[str], tuple[str, str]],
) -> dict:
    """Install a cookie returned as (domain, value) by a provider. No live provider is wired."""
    try:
        account = steam_id64(account)
        subject, audiences, expires_at = steam_token_claims(refresh_token)
    except ValueError:
        return {"renewal": "rejected", "reason": "invalid_format"}
    if subject != account:
        return {"renewal": "rejected", "reason": "account_mismatch"}
    if not {"web", "derive"} <= audiences or audiences & {"client", "mobile"}:
        return {"renewal": "rejected", "reason": "invalid_audience"}

    for attempt in range(RENEWAL_ATTEMPTS):
        if expires_at <= time.time():
            return {"renewal": "reauthorization_required", "reason": "expired"}
        try:
            domain, candidate = provider(refresh_token)
        except (RequestFailed, OSError) as error:
            failure = error if isinstance(error, RequestFailed) else RequestFailed()
        except Exception:
            return {"renewal": "provider_failed"}
        else:
            break

        if failure.status in (401, 403):
            return {"renewal": "reauthorization_required", "reason": "refresh_token_rejected"}
        if failure.status not in (None, 408, 429, 500, 502, 503, 504):
            return {"renewal": "provider_failed"}
        delay = max(2**attempt, failure.retry_after)
        if attempt + 1 == RENEWAL_ATTEMPTS or delay > MAX_RENEWAL_RETRY_DELAY:
            report = {"renewal": "provider_unavailable"}
            if failure.retry_after > 0:
                report["retry_after_seconds"] = failure.retry_after
            return report
        time.sleep(delay)

    if not isinstance(domain, str) or domain.removeprefix(".").lower() != COMMUNITY.removeprefix("https://"):
        return {"renewal": "rejected", "reason": "invalid_domain"}
    if not isinstance(candidate, str):
        return {"renewal": "rejected", "reason": "invalid_format"}
    try:
        report = install_credential(path, account, candidate, datetime.now(timezone.utc))
    except OSError:
        return {"renewal": "install_failed"}
    return {"renewal": "installed" if report["credential"] in USABLE else "rejected", **report}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("check", "install"))
    parser.add_argument("--steam-id64", required=True)
    parser.add_argument("--credential-file", type=Path, help="check a different local file")
    args = parser.parse_args()
    if args.action == "install" and args.credential_file is not None:
        parser.error("install uses the systemd credential path")
    try:
        account = steam_id64(args.steam_id64)
        if args.action == "check":
            report = SteamSession(account, args.credential_file or SYSTEM_CREDENTIAL).credential_status(
                datetime.now(timezone.utc),
            )
        else:
            if not hasattr(os, "geteuid") or os.geteuid() != 0:
                parser.error("install must run as root on the Relay host")
            directory = SYSTEM_CREDENTIAL.parent.lstat()
            if directory.st_uid != 0 or not stat.S_ISDIR(directory.st_mode) or directory.st_mode & 0o077:
                parser.error("expected a private root-owned systemd credential directory")
            with warnings.catch_warnings():
                warnings.simplefilter("error", getpass.GetPassWarning)
                candidate = getpass.getpass("Steam Community cookie value: ")
            report = install_credential(SYSTEM_CREDENTIAL, account, candidate, datetime.now(timezone.utc))
    except (ValueError, OSError, EOFError, getpass.GetPassWarning) as error:
        print(f"Relay: could not {args.action} Community credential ({type(error).__name__})", file=sys.stderr)
        return 2
    print(json.dumps(report, sort_keys=True))
    return 0 if report["credential"] in USABLE else 1


if __name__ == "__main__":
    raise SystemExit(main())

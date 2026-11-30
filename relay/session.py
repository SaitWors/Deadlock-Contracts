"""Inspect or replace the Relay manager's Steam Community credential offline."""

import argparse
import getpass
import json
import os
import stat
import sys
import tempfile
import warnings
from datetime import datetime, timezone
from pathlib import Path

from .steam_friends import SteamCredentialFailure, SteamSession, credential_metadata, parse_community_credential, steam_id64


SYSTEM_CREDENTIAL = Path("/etc/contract-relay-manager/steam-login-secure")
USABLE = {"valid", "expiring"}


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

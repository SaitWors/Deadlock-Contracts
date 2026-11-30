"""One opt-in boot attempt to recover an existing Relay scheduler container."""

from __future__ import annotations

import argparse
import json
import re
import stat
import subprocess
from pathlib import Path, PurePosixPath

COLLECTOR = "/run/contract-relay-collector"
SCHEDULER = "/var/lib/contract-relay-scheduler"
VOLATILE = (Path("/run"), Path("/tmp"), Path("/var/tmp"), Path("/dev/shm"))
MAX_JOURNAL = 8 * 1024 * 1024
INSPECT_FORMAT = (
    '[{{json .Id}},{{json .Name}},{{json .State.Status}},{{json .Path}},'
    '{{json .Args}},{{json .Config.Env}},{{json .Mounts}}]'
)


class RecoveryError(Exception):
    """An operator-facing error code; never contains Docker output or credentials."""


def docker(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["docker", "--host", "unix:///var/run/docker.sock", "container", *args],
        stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, encoding="utf-8", errors="replace",
        timeout=20, check=False,
    )


def absolute(value: str) -> PurePosixPath:
    path = PurePosixPath(value)
    if not path.is_absolute() or ".." in path.parts:
        raise RecoveryError("invalid_mount_path")
    return path


def verify_journal(env: dict, mounts: list) -> None:
    data = absolute(env.get("XDG_DATA_HOME") or str(absolute(env.get("HOME", "")) / ".local/share"))
    target = data / "deadlock-api-ingest/gc-quota.json"
    candidates = [(absolute(mount["Destination"]), mount) for mount in mounts
                  if target.is_relative_to(absolute(mount["Destination"]))]
    if not candidates:
        raise RecoveryError("quota_journal_not_mounted")
    destination, mount = max(candidates, key=lambda item: len(item[0].parts))
    if mount.get("Type") not in ("bind", "volume") or mount.get("RW") is not True:
        raise RecoveryError("quota_journal_not_persistent")
    try:
        source = Path(str(absolute(mount["Source"]))).resolve(strict=True)
        journal = (source / target.relative_to(destination)).resolve(strict=True)
        if not source.is_dir() or not journal.is_relative_to(source) or any(journal.is_relative_to(root) for root in VOLATILE):
            raise RecoveryError("quota_journal_not_persistent")
        details = journal.stat()
        if not stat.S_ISREG(details.st_mode) or not 0 < details.st_size <= MAX_JOURNAL:
            raise RecoveryError("quota_journal_invalid")
        with journal.open("rb") as handle:
            raw = handle.read(MAX_JOURNAL + 1)
        if len(raw) > MAX_JOURNAL:
            raise RecoveryError("quota_journal_invalid")
        document = json.loads(raw)
        if not isinstance(document, dict) or not isinstance(document.get("accounts"), dict):
            raise RecoveryError("quota_journal_invalid")
    except (OSError, ValueError, RecursionError, RuntimeError) as error:
        raise RecoveryError("quota_journal_invalid") from error


def systemd_collector_link(path: Path) -> bool:
    """Allow only systemd's protected DynamicUser runtime directory link."""
    if path != Path(COLLECTOR):
        return False
    private = path.parent / "private"
    expected = private / path.name
    try:
        if path.lstat().st_uid != 0:
            return False
        for parent in (path.parent, private):
            info = parent.lstat()
            if not stat.S_ISDIR(info.st_mode) or info.st_uid != 0 or info.st_mode & 0o022:
                return False
        if path.readlink() not in (Path("private") / path.name, expected):
            return False
        return stat.S_ISDIR(expected.lstat().st_mode) and path.resolve(strict=True) == expected
    except (OSError, RuntimeError):
        return False


def verify_mount(mounts: list, target: str, writable: bool) -> None:
    matches = [mount for mount in mounts if mount.get("Destination") == target]
    if len(matches) != 1:
        raise RecoveryError("required_mount_missing")
    mount = matches[0]
    if any(m.get("Destination") != target and absolute(m["Destination"]).is_relative_to(absolute(target)) for m in mounts):
        raise RecoveryError("required_mount_shadowed")
    path = Path(target)
    if (mount.get("Source") != target or mount.get("Type") != "bind"
            or mount.get("RW") is not writable or not path.is_dir()
            or (path.is_symlink() and (writable or not systemd_collector_link(path)))):
        raise RecoveryError("required_mount_invalid")


def recover(container: str, *, check_only: bool = False, runner=docker) -> str:
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,127}", container):
        raise RecoveryError("invalid_container_name")
    try:
        result = runner("inspect", "--format", INSPECT_FORMAT, "--", container)
        if result.returncode:
            raise RecoveryError("inspect_failed")
        identifier, name, status, executable, args, entries, mounts = json.loads(result.stdout)
        if not isinstance(identifier, str) or not re.fullmatch(r"[a-f0-9]{64}", identifier) or name != f"/{container}":
            raise RecoveryError("container_identity_mismatch")
        if status in ("running", "restarting") and not check_only:
            return "already_running"
        if status not in ("exited", "running", "restarting"):
            raise RecoveryError("container_not_recoverable")
        if executable != "/usr/local/bin/deadlock-api-ingest" or args != ["--no-memory"]:
            raise RecoveryError("unsupported_ingest_command")
        env = dict(item.split("=", 1) for item in entries if "=" in item)
        if env.get("RELAY_SCHEDULER_MODE") not in ("legacy", "shadow", "active"):
            raise RecoveryError("scheduler_not_configured")
        if any(env.get(key) != value for key, value in (
            ("RELAY_COLLECTOR_ALLOWLIST", f"{COLLECTOR}/participants.json"),
            ("RELAY_COLLECTOR_QUEUE", f"{COLLECTOR}/queue.json"),
            ("RELAY_SCHEDULER_STATUS", f"{SCHEDULER}/status.json"),
        )):
            raise RecoveryError("scheduler_paths_invalid")
        verify_mount(mounts, COLLECTOR, False)
        verify_mount(mounts, SCHEDULER, True)
        verify_journal(env, mounts)
        if check_only:
            return "preflight_ok"
        started = runner("start", "--", identifier)
        if started.returncode:
            raise RecoveryError("start_failed")
        return "start_requested"
    except (OSError, subprocess.TimeoutExpired, ValueError, TypeError, KeyError, AttributeError) as error:
        raise RecoveryError("docker_or_inspection_unavailable") from error


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--container", default="contract-relay-ingest")
    parser.add_argument("--check-only", action="store_true")
    args = parser.parse_args()
    try:
        print(recover(args.container, check_only=args.check_only))
    except RecoveryError as error:
        print(f"Relay recovery refused: {error}")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

"""Bounded local data and authenticated Relay transport."""

from __future__ import annotations

import json
import math
import os
import re
import ssl
import tempfile
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from http.client import HTTPException
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode, urlsplit
from urllib.request import HTTPSHandler, HTTPRedirectHandler, ProxyHandler, Request, build_opener
from uuid import UUID


PROTOCOL = 1
API_PREFIX = "/api/internal/relay/v1"
MAX_JSON = 128 * 1024
CONTAINER_STATES = {
    "running", "exited", "dead", "created", "restarting", "paused", "removing", "missing", "unknown",
}
GC_STATES = {"recent", "stale", "missing", "unavailable"}
DOCKER_ERRORS = {"docker_inspect_failed", "docker_logs_failed"}
INGEST_TIMES = {
    "observed_at", "container_started_at", "last_gc_event_at", "last_metadata_quota_signal_at",
    "last_history_rate_limit_at",
}
FRIEND_STATES = {"connected", "disconnected", "unknown", "error"}
SCHEDULER_MODES = ("legacy", "shadow", "active")
SCHEDULER_STATES = (
    "ready", "stale_input", "blocked", "no_tasks", "api_unavailable", "session_unavailable", "auth_unavailable",
)
SCHEDULER_OPERATIONS = ("history", "metadata")
SCHEDULER_REASONS = (
    "selected", "paced", "cooldown", "quota", "reserve", "stale_input", "no_friendship", "api_hit",
    "api_unavailable", "duplicate", "rate_limited", "not_available",
)
SCHEDULER_TOTALS = (
    "history_streamer", "history_regular", "metadata_streamer", "metadata_regular", "history_useful", "history_empty",
    "api_hits", "duplicates", "discovered_matches", "metadata_posted",
    "gc_history_received", "gc_history_rows", "gc_history_empty_page", "gc_history_undecodable",
    "gc_history_filtered_by_time", "gc_history_filtered_other", "gc_history_already_known",
    "gc_history_private", "gc_timeout", "gc_handshake_error", "gc_rate_limited", "gc_error",
)
SCHEDULER_QUOTA = ("used", "limit", "remaining", "reserve")
SCHEDULER_QUOTA_TIMES = ("next_release_at", "next_request_at", "rate_limited_until")
SCHEDULER_COUNTS = ("queued_streamer", "queued_regular", "oldest_wait_seconds")
SCHEDULER_DECISION_COUNTS = ("score", "streamer_bonus", "wait_seconds")


def _scheduler_numbers(payload: dict, fields: tuple[str, ...], minimum: int = 0, maximum: int = 2**31 - 1) -> dict:
    return {key: payload[key] for key in fields if type(payload.get(key)) is int and minimum <= payload[key] <= maximum}


def scheduler_snapshot(payload: object) -> dict:
    """Expose only structured, bounded counters and enum codes from Ingest's status file."""
    if not isinstance(payload, dict) or payload.get("mode") not in SCHEDULER_MODES or payload.get("status") not in SCHEDULER_STATES:
        raise ValueError("invalid scheduler status")
    result = {"mode": payload["mode"], "status": payload["status"]}
    times = _scheduler_numbers(payload, ("observed_at",), 946684800, 4102444800)
    if "observed_at" not in times:
        raise ValueError("invalid scheduler observation time")
    result.update(times)
    result.update(_scheduler_numbers(payload, SCHEDULER_COUNTS))
    for operation in SCHEDULER_OPERATIONS:
        quota = payload.get(operation)
        if isinstance(quota, dict):
            counts = _scheduler_numbers(quota, SCHEDULER_QUOTA)
            counts.update(_scheduler_numbers(quota, SCHEDULER_QUOTA_TIMES, 946684800, 4102444800))
            if counts:
                result[operation] = counts
    for key, fields in (("totals", SCHEDULER_TOTALS), ("simulated", SCHEDULER_OPERATIONS)):
        values = payload.get(key)
        if isinstance(values, dict):
            counts = _scheduler_numbers(values, fields)
            if counts:
                result[key] = counts
    rows = payload.get("decisions")
    if isinstance(rows, list) and len(rows) <= 30:
        decisions = []
        for row in rows:
            if (not isinstance(row, dict) or row.get("operation") not in SCHEDULER_OPERATIONS
                    or row.get("reason") not in SCHEDULER_REASONS or type(row.get("streamer")) is not bool):
                continue
            numbers = _scheduler_numbers(row, SCHEDULER_DECISION_COUNTS)
            if len(numbers) == len(SCHEDULER_DECISION_COUNTS):
                numbers.update(_scheduler_numbers(row, ("next_request_at",), 946684800, 4102444800))
                decisions.append({"operation": row["operation"], "streamer": row["streamer"], "reason": row["reason"], **numbers})
        if not rows or decisions:
            result["decisions"] = decisions
    return result


def utc(value: object) -> datetime:
    if not isinstance(value, str) or not 1 <= len(value) <= 40:
        raise ValueError("invalid UTC observation")
    parsed = datetime.fromisoformat(value)
    if parsed.utcoffset() != timezone.utc.utcoffset(None):
        raise ValueError("expected UTC observation")
    return parsed


def identifier(value: object) -> str:
    if not isinstance(value, str) or len(value) != 36 or str(UUID(value)) != value:
        raise ValueError("invalid connection identifier")
    return value


def read_limited(path: Path, limit: int = MAX_JSON) -> bytes:
    with path.open("rb") as handle:
        data = handle.read(limit + 1)
    if len(data) > limit:
        raise ValueError("local file exceeds size limit")
    return data


def read_json(path: Path) -> dict:
    result = json.loads(read_limited(path))
    if not isinstance(result, dict):
        raise ValueError("expected a JSON object")
    return result


def atomic_json(path: Path, payload: dict, mode: int = 0o600) -> None:
    encoded = json.dumps(payload, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()
    if len(encoded) > MAX_JSON:
        raise ValueError("JSON exceeds size limit")
    descriptor, temporary = tempfile.mkstemp(prefix=f".{path.name}.", dir=path.parent)
    try:
        with os.fdopen(descriptor, "wb") as handle:
            handle.write(encoded + b"\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.chmod(temporary, mode)
        os.replace(temporary, path)
        if hasattr(os, "O_DIRECTORY"):
            directory = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
            try:
                os.fsync(directory)
            finally:
                os.close(directory)
    finally:
        Path(temporary).unlink(missing_ok=True)


def ingest_snapshot(payload: dict) -> dict:
    """Reconstruct the typed observation before it crosses the network."""
    container = payload.get("container_status")
    gc = payload.get("gc_logs")
    if not isinstance(container, str) or container not in CONTAINER_STATES or not isinstance(gc, str) or gc not in GC_STATES:
        raise ValueError("invalid Ingest status")
    result = {"container_status": container, "gc_logs": gc}
    for field in INGEST_TIMES:
        if field in payload:
            result[field] = utc(payload[field]).isoformat()
    if "last_salt_upload" in payload:
        upload = payload["last_salt_upload"]
        if not isinstance(upload, dict) or type(upload.get("count")) is not int or not 1 <= upload["count"] <= 100_000:
            raise ValueError("invalid upload count")
        result["last_salt_upload"] = {"at": utc(upload.get("at")).isoformat(), "count": upload["count"]}
    if "scheduler" in payload:
        result["scheduler"] = scheduler_snapshot(payload["scheduler"])
    metrics = payload.get("metrics")
    if isinstance(metrics, dict):
        allowed = {}
        cpu = metrics.get("cpu_percent")
        ram = metrics.get("ram_bytes")
        if type(cpu) in (int, float) and math.isfinite(cpu) and 0 <= cpu <= 100_000:
            allowed["cpu_percent"] = cpu
        if type(ram) is int and 0 <= ram < 2**63:
            allowed["ram_bytes"] = ram
        if allowed:
            result["metrics"] = allowed
    return result


def community_snapshot(payload: dict) -> dict:
    """Whitelist the manager's local Community observation before sending it."""
    credential = payload.get("credential")
    relationship = payload.get("relationship_check")
    if credential not in ("valid", "expiring", "expired", "missing", "invalid", "unavailable"):
        raise ValueError("invalid Community credential state")
    if relationship not in ("confirmed", "rejected", "unavailable", "unchecked"):
        raise ValueError("invalid Community relationship state")
    # A previous release may have left a snapshot without an exact check timestamp.
    if "relationship_checked_at" not in payload:
        relationship = "unchecked"
    result = {
        "credential": credential, "relationship_check": relationship, "renewal_mode": "manual",
        "observed_at": utc(payload.get("observed_at")).isoformat(),
    }
    if credential in ("valid", "expiring", "expired"):
        expiry = payload.get("expires_at")
        if type(expiry) is not int or not 1 <= expiry <= 253402300799:
            raise ValueError("invalid Community expiry")
        result["expires_at"] = expiry
    if credential == "invalid" and payload.get("reason") in ("account_mismatch", "invalid_format", "invalid_audience"):
        result["reason"] = payload["reason"]
    if relationship != "unchecked":
        result["relationship_checked_at"] = utc(payload["relationship_checked_at"]).isoformat()
    if "last_confirmed_at" in payload:
        result["last_confirmed_at"] = utc(payload["last_confirmed_at"]).isoformat()
    return result


class RequestFailed(Exception):
    def __init__(self, status: int | None = None, retry_after: float = 0):
        self.status = status
        self.retry_after = retry_after
        super().__init__("Relay request failed")


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def retry_after_seconds(value: str | None) -> float:
    if value is None:
        return 0
    try:
        if value.isascii() and value.isdecimal() and len(value) <= 10:
            return int(value)
        return max(0, (parsedate_to_datetime(value) - datetime.now(timezone.utc)).total_seconds())
    except (TypeError, ValueError, OverflowError):
        return 0


class RelayClient:
    def __init__(self, base_url: str, token_file: Path):
        parts = urlsplit(base_url)
        if (
            parts.scheme != "https" or not parts.hostname or parts.username is not None or parts.password is not None
            or parts.query or parts.fragment or parts.path not in ("", "/") or parts.port == 0
            or any(ch.isspace() for ch in base_url)
        ):
            raise ValueError("expected a canonical HTTPS origin with no credentials or path")
        self.origin = base_url.rstrip("/")
        self.token_file = token_file
        self.opener = build_opener(ProxyHandler({}), NoRedirect(), HTTPSHandler(context=ssl.create_default_context()))

    def request(
        self, path: str, payload: dict | None = None, after: str | None = None, *, automatic: bool = False,
    ) -> dict:
        try:
            token = read_limited(self.token_file, 256).decode("ascii").strip()
            if not re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,63}\.[A-Za-z0-9_-]{43}", token):
                raise ValueError("invalid node token")
            url = self.origin + API_PREFIX + path
            query = {}
            if after:
                query["after"] = identifier(after)
            if automatic:
                query["automatic"] = "true"
            if query:
                url += "?" + urlencode(query)
            headers = {"Authorization": f"Bearer {token}", "Accept": "application/json"}
            body = None
            if payload is not None:
                headers["Content-Type"] = "application/json"
                body = json.dumps(payload, allow_nan=False).encode()
            req = Request(url, data=body, headers=headers)
            with self.opener.open(req, timeout=10) as response:
                data = response.read(MAX_JSON + 1)
            if len(data) > MAX_JSON:
                raise ValueError("Relay response exceeds size limit")
            result = json.loads(data)
            if not isinstance(result, dict) or type(result.get("protocol_version")) is not int or result["protocol_version"] != PROTOCOL:
                raise ValueError("invalid Relay response")
            if path == "/admissions":
                decision = result.get("decision")
                if decision == "allowed":
                    identifier(result.get("connection_id"))
                elif decision not in ("ineligible", "full") or result.get("connection_id") is not None:
                    raise ValueError("invalid Relay admission decision")
            elif payload is not None and (type(result.get("applied")) is not int or result["applied"] < 0):
                raise ValueError("invalid Relay acknowledgement")
            return result
        except HTTPError as error:
            with error:
                delay = retry_after_seconds(error.headers.get("Retry-After")) if error.headers else 0
            raise RequestFailed(error.code, delay) from None
        except (OSError, URLError, HTTPException, ValueError, RecursionError):
            raise RequestFailed() from None

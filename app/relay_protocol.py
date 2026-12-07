from __future__ import annotations

import hashlib
import hmac
import logging
import re
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
from typing import Annotated, Literal
from uuid import UUID

from anyio import from_thread
from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from pydantic import AwareDatetime, BaseModel, BeforeValidator, ConfigDict, Field, model_validator
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from .config import settings
from .contract_relay import PILOT_CAPACITY, _lock_pilot_admission, _pilot_places_used, _reservation_expired
from .db import get_db
from .models import AuditLog, ContractRelayConnection, User, utcnow
from .relay_credentials import NODE_PATTERN
from .relay_models import RelayFriendship, RelayHeartbeat, RelayNode
from .security import rate_limit_allow
from .services.auth import STEAM_ID64_BASE, require_csrf
from .services.relay_effectiveness import summary as effectiveness_summary
from .services.relay_notifications import queue_application
from .services.relay_state import (
    FRESHNESS, community_view, friendship_query, iso, observation_allowed, record_community, summarize_connection, utc,
)
from .services.relay_tasks import task_snapshot


PREFIX = "/api/internal/relay/v1"
ADMIN = "/api/admin/contract-relay"
MAX_AGE = timedelta(hours=24)
RESERVATION_LIFETIME = timedelta(minutes=30)
CLOCK_SKEW = timedelta(minutes=2)
PAGE_SIZE = 200
HISTORY_SIZE = 100
TOKEN = re.compile(rf"(?i:Bearer) (({NODE_PATTERN})\.[A-Za-z0-9_-]{{43}})")
VERSION = Annotated[str, Field(pattern=r"^[0-9][A-Za-z0-9.+-]{0,31}$")]
Count = Annotated[int, Field(strict=True, ge=0, le=2**31 - 1)]
ContainerStatus = Literal["running", "exited", "dead", "created", "restarting", "paused", "removing", "missing", "unknown"]
EventCode = Literal[
    "host_snapshot_invalid", "host_snapshot_unavailable", "participant_sync_failed", "friendship_sync_failed",
    "steam_enrollment_failed", "scheduler_sync_failed",
]
SchedulerEpoch = Annotated[int, Field(strict=True, ge=946684800, le=4102444800)]
SchedulerOperation = Literal["history", "metadata"]
log = logging.getLogger(__name__)
router = APIRouter(prefix=PREFIX)


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Upload(Strict):
    at: AwareDatetime
    count: Annotated[int, Field(strict=True, gt=0, le=2**31 - 1)]


class Metrics(Strict):
    metadata_used: Count | None = None
    metadata_available: Count | None = None
    history_used: Count | None = None
    history_available: Count | None = None
    cpu_percent: Annotated[float, Field(ge=0, le=1000)] | None = None
    ram_bytes: Annotated[int, Field(strict=True, ge=0, le=2**53 - 1)] | None = None


class SchedulerQuota(Strict):
    used: Count | None = None
    limit: Count | None = None
    remaining: Count | None = None
    reserve: Count | None = None
    next_release_at: SchedulerEpoch | None = None
    next_request_at: SchedulerEpoch | None = None
    rate_limited_until: SchedulerEpoch | None = None


class SchedulerDecision(Strict):
    operation: SchedulerOperation
    streamer: Annotated[bool, Field(strict=True)]
    score: Count
    streamer_bonus: Count
    wait_seconds: Count
    next_request_at: SchedulerEpoch | None = None
    reason: Literal[
        "selected", "paced", "cooldown", "quota", "reserve", "stale_input", "no_friendship", "api_hit",
        "api_unavailable", "duplicate", "rate_limited", "not_available",
    ]


class SchedulerTotals(Strict):
    history_streamer: Count | None = None
    history_regular: Count | None = None
    metadata_streamer: Count | None = None
    metadata_regular: Count | None = None
    history_useful: Count | None = None
    history_empty: Count | None = None
    gc_history_received: Count | None = None
    gc_history_rows: Count | None = None
    gc_history_empty_page: Count | None = None
    gc_history_undecodable: Count | None = None
    gc_history_filtered_by_time: Count | None = None
    gc_history_filtered_other: Count | None = None
    gc_history_already_known: Count | None = None
    gc_history_private: Count | None = None
    gc_timeout: Count | None = None
    gc_handshake_error: Count | None = None
    gc_rate_limited: Count | None = None
    gc_error: Count | None = None
    api_hits: Count | None = None
    duplicates: Count | None = None
    discovered_matches: Count | None = None
    metadata_posted: Count | None = None


class SchedulerSimulation(Strict):
    history: Count | None = None
    metadata: Count | None = None


class SchedulerObservation(Strict):
    mode: Literal["legacy", "shadow", "active"]
    status: Literal[
        "ready", "stale_input", "blocked", "no_tasks", "api_unavailable", "session_unavailable", "auth_unavailable",
    ]
    observed_at: SchedulerEpoch
    history: SchedulerQuota | None = None
    metadata: SchedulerQuota | None = None
    queued_streamer: Count | None = None
    queued_regular: Count | None = None
    oldest_wait_seconds: Count | None = None
    decisions: Annotated[list[SchedulerDecision], Field(max_length=30)] | None = None
    totals: SchedulerTotals | None = None
    simulated: SchedulerSimulation | None = None


class IngestObservation(Strict):
    container_status: ContainerStatus
    gc_logs: Literal["recent", "stale", "missing", "unavailable"]
    observed_at: AwareDatetime | None = None
    container_started_at: AwareDatetime | None = None
    last_gc_event_at: AwareDatetime | None = None
    last_metadata_quota_signal_at: AwareDatetime | None = None
    last_history_rate_limit_at: AwareDatetime | None = None
    last_salt_upload: Upload | None = None
    ingest_version: VERSION | None = None
    steam_session: Literal["unknown", "active", "expired", "unavailable"] | None = None
    metrics: Metrics | None = None
    scheduler: SchedulerObservation | None = None
    error: Literal["docker_inspect_failed", "docker_logs_failed"] | None = None


def _community_time(value: object) -> datetime:
    if not isinstance(value, str) or not 1 <= len(value) <= 40:
        raise ValueError("Invalid Community timestamp")
    parsed = datetime.fromisoformat(value)
    if parsed.utcoffset() != timedelta(0):
        raise ValueError("Expected UTC Community timestamp")
    return parsed


CommunityTime = Annotated[AwareDatetime, BeforeValidator(_community_time)]


class CommunityObservation(Strict):
    credential: Literal["valid", "expiring", "expired", "missing", "invalid", "unavailable"]
    observed_at: CommunityTime
    expires_at: Annotated[int, Field(strict=True, ge=1, le=253402300799)] | None = None
    relationship_check: Literal["confirmed", "rejected", "unavailable", "unchecked"]
    relationship_checked_at: CommunityTime | None = None
    last_confirmed_at: CommunityTime | None = None
    reason: Literal["account_mismatch", "invalid_format", "invalid_audience"] | None = None
    renewal_mode: Literal["manual", "automatic"]
    renewal_status: Literal["failed", "refresh_expired", "refresh_rejected", "reauthorization_required"] | None = None
    last_renewal_attempt_at: CommunityTime | None = None
    last_renewal_success_at: CommunityTime | None = None
    next_renewal_at: CommunityTime | None = None

    @model_validator(mode="after")
    def check_consistency(self):
        usable = self.credential in ("valid", "expiring")
        if (self.expires_at is not None) != (usable or self.credential == "expired"):
            raise ValueError("Unexpected Community expiry")
        if self.reason is not None and self.credential != "invalid":
            raise ValueError("Unexpected Community credential reason")
        checked = self.relationship_check != "unchecked"
        if checked != (self.relationship_checked_at is not None) or (checked and not usable):
            raise ValueError("Unexpected Community relationship observation")
        if self.relationship_check == "confirmed" and self.last_confirmed_at != self.relationship_checked_at:
            raise ValueError("Expected time of confirmed Community check")
        if self.relationship_checked_at and self.last_confirmed_at and self.last_confirmed_at > self.relationship_checked_at:
            raise ValueError("Unexpected time of confirmed Community check")
        if self.renewal_mode == "manual" and (self.renewal_status or self.next_renewal_at):
            raise ValueError("Unexpected automatic Community renewal state")
        return self


def _protocol_version(value):
    if type(value) is not int or value != 1:
        raise ValueError("Unsupported Relay protocol version")
    return value


ProtocolVersion = Annotated[Literal[1], BeforeValidator(_protocol_version)]


class Heartbeat(Strict):
    protocol_version: ProtocolVersion
    agent_version: VERSION
    observed_at: AwareDatetime
    ingest: IngestObservation
    steam_community: CommunityObservation | None = None
    events: Annotated[list[EventCode], Field(max_length=4)] = Field(default_factory=list)
    last_successful_cycle_at: AwareDatetime | None = None


class Friendship(Strict):
    connection_id: UUID
    observed_at: AwareDatetime
    state: Literal["connected", "disconnected", "unknown", "error"]
    source: Literal["manual", "steam_web_api", "steam_session"]


class FriendshipBatch(Strict):
    protocol_version: ProtocolVersion
    observations: Annotated[list[Friendship], Field(min_length=1, max_length=100)]


class Admission(Strict):
    protocol_version: ProtocolVersion
    steam_id64: Annotated[str, Field(strict=True, pattern=r"^[0-9]{17}$")]


class AdmissionResult(Strict):
    protocol_version: ProtocolVersion = 1
    decision: Literal["allowed", "ineligible", "full"]
    connection_id: UUID | None = None


class NodeAction(Strict):
    action: Literal["enable", "disable", "revoke"]


def _unauthorized() -> HTTPException:
    return HTTPException(401, "Relay authentication failed", headers={"WWW-Authenticate": "Bearer"})


def _authorized(node: RelayNode | None, digest: str) -> bool:
    expected = (node.token_hash if node else None) or ("0" * 64)
    matches = hmac.compare_digest(expected, digest)
    return bool(matches and node and node.enabled and node.token_hash)


def _authenticate(request: Request, response: Response, db: Session, *, write: bool = False) -> RelayNode:
    response.headers["Cache-Control"] = "private, no-store"
    if not settings.relay_enabled or (settings.is_production and request.url.scheme != "https"):
        raise _unauthorized()
    auth = TOKEN.fullmatch(request.headers.get("Authorization", ""))
    if auth is None:
        raise _unauthorized()
    token, node_id = auth.groups()
    digest = hashlib.sha256(token.encode("ascii")).hexdigest()
    node = db.get(RelayNode, node_id)
    if not _authorized(node, digest):
        raise _unauthorized()
    allowed, retry = from_thread.run(rate_limit_allow, f"relay:node:{node_id}", 60, 60)
    if not allowed:
        raise HTTPException(429, "Relay request limit exceeded", headers={"Retry-After": str(retry)})
    if write:
        node = db.get(RelayNode, node_id, populate_existing=True, with_for_update=True)
        if not _authorized(node, digest):
            raise _unauthorized()
    return node


def _accepted(applied: int) -> dict:
    return {"protocol_version": 1, "applied": applied}


def _check_time(observed_at: datetime, now: datetime) -> None:
    if not now - MAX_AGE <= observed_at <= now + CLOCK_SKEW:
        raise HTTPException(422, "Relay observation is outside the allowed time window")


def _require_auto_enrollment() -> None:
    if not settings.relay_auto_enrollment_enabled:
        raise HTTPException(403, "Relay automatic enrollment is not enabled")


def _eligible_steam_account():
    return (
        User.status == "ACTIVE", User.relay_auto_enrollment_blocked.is_(False),
        User.account_id.between(1, 2**32 - 1), User.steam_id64 == STEAM_ID64_BASE + User.account_id,
    )


@router.get("/participants")
def participants(
    request: Request, response: Response, after: UUID | None = None, automatic: bool = False,
    db: Session = Depends(get_db),
) -> dict:
    node = _authenticate(request, response, db)
    if not node.friendship_writes:
        raise HTTPException(403, "Relay credential may not read participant data")
    query = (
        select(ContractRelayConnection.id, User.steam_id64)
        .join(User, User.id == ContractRelayConnection.user_id)
        .where(User.status == "ACTIVE", User.steam_id64 > 0)
        .order_by(ContractRelayConnection.id)
        .limit(PAGE_SIZE + 1)
    )
    if automatic:
        _require_auto_enrollment()
        query = query.where(*_eligible_steam_account())
    else:
        query = query.where(ContractRelayConnection.auto_enrollment_expires_at.is_(None))
    if after is not None:
        query = query.where(ContractRelayConnection.id > str(after))
    rows = db.execute(query).all()
    return {
        "protocol_version": 1,
        "participants": [{"connection_id": key, "steam_id64": str(steam_id)} for key, steam_id in rows[:PAGE_SIZE]],
        "next_cursor": rows[PAGE_SIZE - 1][0] if len(rows) > PAGE_SIZE else None,
    }


@router.get("/tasks")
def scheduler_tasks(request: Request, response: Response, db: Annotated[Session, Depends(get_db)]) -> dict:
    node = _authenticate(request, response, db)
    if not node.friendship_writes:
        raise HTTPException(403, "Relay credential may not read scheduler tasks")
    return task_snapshot(db, node.id, utcnow())


@router.post("/admissions", response_model=AdmissionResult)
def admit_incoming_request(
    payload: Admission, request: Request, response: Response, db: Session = Depends(get_db),
) -> AdmissionResult:
    """Reserve a pilot place for an observed incoming Steam friend request, not a confirmed friendship."""
    node = _authenticate(request, response, db, write=True)
    if not node.friendship_writes:
        raise HTTPException(403, "Relay credential may not admit participants")
    _require_auto_enrollment()
    steam_id = int(payload.steam_id64)
    if not STEAM_ID64_BASE < steam_id < STEAM_ID64_BASE + 2**32:
        raise HTTPException(422, "Invalid individual Steam account")

    # Use the same admission lock as the player-facing opt-in, then lock the user.
    _lock_pilot_admission(db)
    user = db.scalar(select(User).where(User.steam_id64 == steam_id, *_eligible_steam_account()).with_for_update())
    if user is None:
        return AdmissionResult(decision="ineligible")
    connection = db.scalar(select(ContractRelayConnection).where(ContractRelayConnection.user_id == user.id))
    now = utcnow()
    if connection is None or _reservation_expired(connection, now):
        if _pilot_places_used(db, now) >= PILOT_CAPACITY:
            return AdmissionResult(decision="full")
        if connection is None:
            connection = ContractRelayConnection(user_id=user.id, consented_at=now)
            db.add(connection)
        connection.auto_enrollment_expires_at = now + RESERVATION_LIFETIME
        db.commit()
    return AdmissionResult(decision="allowed", connection_id=connection.id)


@router.post("/heartbeat")
def heartbeat(payload: Heartbeat, request: Request, response: Response, db: Session = Depends(get_db)) -> dict:
    node = _authenticate(request, response, db, write=True)
    now = utcnow()
    _check_time(payload.observed_at, now)
    ingest = payload.ingest
    community = payload.steam_community
    scheduler_observed_at = datetime.fromtimestamp(ingest.scheduler.observed_at, timezone.utc) if ingest.scheduler else None
    timestamps = (
        ingest.observed_at, ingest.container_started_at, ingest.last_gc_event_at,
        ingest.last_metadata_quota_signal_at, ingest.last_history_rate_limit_at,
        ingest.last_salt_upload.at if ingest.last_salt_upload else None, payload.last_successful_cycle_at,
        scheduler_observed_at,
    )
    if community is not None:
        timestamps += (community.observed_at, community.relationship_checked_at, community.last_confirmed_at,
                       community.last_renewal_attempt_at, community.last_renewal_success_at)
        if community.credential == "expired" and community.expires_at > (now + CLOCK_SKEW).timestamp():
            raise HTTPException(422, "Community expiry is in the future")
    if any(value and value > now + CLOCK_SKEW for value in timestamps):
        raise HTTPException(422, "Relay telemetry timestamp is in the future")
    if node.last_observed_at and payload.observed_at <= utc(node.last_observed_at):
        return {**_accepted(0), "steam_community_supported": True}

    node.last_observed_at = payload.observed_at
    node.last_heartbeat_at = now
    node.agent_version = payload.agent_version
    if payload.last_successful_cycle_at and (
        node.last_successful_cycle_at is None or payload.last_successful_cycle_at > utc(node.last_successful_cycle_at)
    ):
        node.last_successful_cycle_at = payload.last_successful_cycle_at
    stored = ingest.model_dump(mode="json", exclude_none=True)
    if community is not None:
        stored["steam_community"] = record_community(
            node.steam_community, community.model_dump(mode="json", exclude_none=True), now,
        )
    elif "steam_community" not in payload.model_fields_set and node.steam_community is not None:
        # Legacy heartbeats leave the last observation to age out. Explicit null clears it.
        stored["steam_community"] = node.steam_community
    node.ingest = stored
    db.add(RelayHeartbeat(
        node_id=node.id, observed_at=payload.observed_at, received_at=now,
        events=sorted(set(payload.events)), container_status=ingest.container_status,
    ))
    db.flush()
    overflow = (
        select(RelayHeartbeat.id).where(RelayHeartbeat.node_id == node.id)
        .order_by(RelayHeartbeat.observed_at.desc()).offset(HISTORY_SIZE)
    )
    db.execute(delete(RelayHeartbeat).where(RelayHeartbeat.id.in_(overflow)))
    db.commit()
    return {**_accepted(1), "steam_community_supported": True}


@router.post("/friendship-status")
def friendship_status(payload: FriendshipBatch, request: Request, response: Response, db: Session = Depends(get_db)) -> dict:
    node = _authenticate(request, response, db, write=True)
    if not node.friendship_writes:
        raise HTTPException(403, "Relay credential may not submit friendship observations")
    now = utcnow()
    automatic = any(item.source == "steam_session" for item in payload.observations)
    if automatic:
        _require_auto_enrollment()
    for item in payload.observations:
        _check_time(item.observed_at, now)
        if item.source == "steam_web_api" and item.state not in ("connected", "disconnected"):
            raise HTTPException(422, "Steam friendship observations require a definitive result")
        if automatic and (
            item.source != "steam_session" or item.state == "error" or item.observed_at < now - FRESHNESS
        ):
            raise HTTPException(422, "Expected a fresh Steam session snapshot")

    # Finalizing an expired reservation consumes a place, just like a new admission.
    places_left = 0
    if automatic:
        _lock_pilot_admission(db)
        now = utcnow()
        places_left = PILOT_CAPACITY - _pilot_places_used(db, now)

    # Lock the consent row while deciding whether the observation is still authorized.
    ids = {str(item.connection_id) for item in payload.observations}
    query = (
        select(ContractRelayConnection)
        .join(User, User.id == ContractRelayConnection.user_id)
        .where(ContractRelayConnection.id.in_(ids), User.status == "ACTIVE", User.steam_id64 > 0)
        .order_by(ContractRelayConnection.id)
        .with_for_update(of=ContractRelayConnection)
    )
    if automatic:
        query = query.where(*_eligible_steam_account())
    current = {row.id: row for row in db.scalars(query)}
    latest: dict[str, Friendship] = {}
    for item in payload.observations:
        key = str(item.connection_id)
        other = latest.get(key)
        if other is None or item.observed_at > other.observed_at:
            latest[key] = item
        elif item.observed_at == other.observed_at and (item.state, item.source) != (other.state, other.source):
            raise HTTPException(422, "Conflicting Relay observations")

    applied = 0
    collector_connections = []
    for key, item in latest.items():
        connection = current.get(key)
        if not connection or not observation_allowed(connection, item.observed_at):
            continue
        observation = db.get(RelayFriendship, (key, node.id))
        if observation is not None and item.observed_at <= utc(observation.observed_at):
            if (
                automatic and connection.auto_enrollment_expires_at is None
                and item.state == observation.state == "connected" and observation.source == "steam_session"
                and item.observed_at == utc(observation.observed_at)
            ):
                collector_connections.append(key)
            continue
        if connection.auto_enrollment_expires_at is not None:
            if not automatic or item.state != "connected":
                continue
            if _reservation_expired(connection, now):
                if places_left <= 0:
                    continue
                places_left -= 1
            connection.auto_enrollment_expires_at = None
            queue_application(db, user_id=connection.user_id, now=now)
        if observation is None:
            observation = RelayFriendship(connection_id=key, node_id=node.id)
            db.add(observation)
        observation.state = item.state
        observation.observed_at = item.observed_at
        observation.source = item.source
        applied += 1
        if automatic and item.state == "connected":
            collector_connections.append(key)

    if applied:
        db.commit()
        log.info("Relay friendship observations applied node=%s count=%s", node.id, applied)
    result = _accepted(applied)
    if automatic:
        result["collector_connections"] = sorted(collector_connections)
    return result


def _serialize_node(node: RelayNode, history: list[RelayHeartbeat], now: datetime) -> dict:
    effective = bool(settings.relay_enabled and node.enabled and node.token_hash)
    status = "disabled" if not effective else "unknown"
    if effective and node.last_heartbeat_at:
        status = "online" if utc(node.last_heartbeat_at) >= now - FRESHNESS else "stale"
    observed_at = (node.ingest or {}).get("observed_at")
    ingest_status = "unknown"
    if observed_at:
        ingest_status = "fresh" if datetime.fromisoformat(observed_at) >= now - FRESHNESS else "stale"
    scheduler_observed_at = ((node.ingest or {}).get("scheduler") or {}).get("observed_at")
    scheduler_freshness = "unknown"
    if scheduler_observed_at is not None:
        scheduler_observed = datetime.fromtimestamp(scheduler_observed_at, timezone.utc)
        scheduler_freshness = "fresh" if scheduler_observed >= now - FRESHNESS else "stale"
    return {
        "id": node.id, "enabled": node.enabled, "has_token": bool(node.token_hash),
        "friendship_writes": node.friendship_writes, "status": status, "ingest_status": ingest_status,
        "scheduler_freshness": scheduler_freshness,
        "last_observed_at": iso(node.last_observed_at), "last_heartbeat_at": iso(node.last_heartbeat_at),
        "last_successful_cycle_at": iso(node.last_successful_cycle_at), "agent_version": node.agent_version,
        "ingest": {key: value for key, value in node.ingest.items() if key != "steam_community"} if node.ingest else None,
        "steam_community": community_view(node, now, enabled=effective),
        "history": [
            {"observed_at": iso(row.observed_at), "received_at": iso(row.received_at),
             "events": row.events, "container_status": row.container_status}
            for row in history
        ],
    }


@router.get("/health")
def relay_health(request: Request, response: Response, db: Session = Depends(get_db)) -> dict:
    """Return only the authenticated node's current observations, not participant data."""
    node = _authenticate(request, response, db)
    now = utcnow()
    view = _serialize_node(node, [], now)
    ingest = node.ingest or {}
    scheduler = ingest.get("scheduler") or {}
    ingest_fresh = view["status"] == "online" and view["ingest_status"] == "fresh"
    scheduler_fresh = ingest_fresh and view["scheduler_freshness"] == "fresh"
    return {
        "protocol_version": 1,
        **({"steam_community": view["steam_community"]} if view["steam_community"] is not None else {}),
        "timeweb": {"status": "reachable", "checked_at": iso(now)},
        "manager": {
            "status": view["status"],
            "last_heartbeat_at": view["last_heartbeat_at"],
            "last_observed_at": view["last_observed_at"],
            "last_successful_cycle_at": view["last_successful_cycle_at"],
        },
        "ingest": {
            "freshness": view["ingest_status"],
            "observed_at": ingest.get("observed_at"),
            "container_status": ingest.get("container_status", "unknown") if ingest_fresh else "unknown",
            "steam_session": ingest.get("steam_session", "unknown") if ingest_fresh else "unknown",
            "gc_logs": ingest.get("gc_logs", "unavailable") if ingest_fresh else "unavailable",
            "error": ingest.get("error") if ingest_fresh else None,
        },
        "scheduler": {
            "freshness": view["scheduler_freshness"],
            "mode": scheduler.get("mode") if scheduler_fresh else None,
            "status": scheduler.get("status", "unknown") if scheduler_fresh else "unknown",
            "observed_at": scheduler.get("observed_at"),
        },
    }


def build_admin_router(require_admin, require_owner) -> APIRouter:
    admin_router = APIRouter(prefix=ADMIN)

    @admin_router.get("")
    def overview(response: Response, admin: User = Depends(require_admin), db: Session = Depends(get_db)) -> dict:
        response.headers["Cache-Control"] = "private, no-store"
        now = utcnow()
        nodes = db.scalars(select(RelayNode).order_by(RelayNode.id)).all()
        history_by_node = defaultdict(list)
        for row in db.scalars(select(RelayHeartbeat).order_by(RelayHeartbeat.observed_at.desc())):
            if len(history_by_node[row.node_id]) < 20:
                history_by_node[row.node_id].append(row)
        observations = defaultdict(list)
        if settings.relay_enabled:
            for row in db.scalars(friendship_query()):
                observations[row.connection_id].append(row)
        counts = Counter({"connected": 0, "pending": 0, "disconnected": 0, "error": 0})
        for row in db.scalars(select(ContractRelayConnection).join(User, User.id == ContractRelayConnection.user_id)
                              .where(User.status == "ACTIVE", User.steam_id64 > 0)):
            counts[summarize_connection(row, observations[row.id], now)["status"]] += 1
        return {"integration_enabled": settings.relay_enabled, "participants": counts,
                "nodes": [_serialize_node(node, history_by_node[node.id], now) for node in nodes]}

    @admin_router.get("/effectiveness")
    def effectiveness(
        response: Response, days: Annotated[int, Query(ge=1, le=30)] = 7,
        admin: User = Depends(require_admin), db: Session = Depends(get_db),
    ) -> dict:
        response.headers["Cache-Control"] = "private, no-store"
        now = utcnow()
        return effectiveness_summary(db, now - timedelta(days=days), now, now=now)

    @admin_router.post("/nodes/{node_id}", dependencies=[Depends(require_csrf)])
    def manage_node(node_id: str, payload: NodeAction, owner: User = Depends(require_owner), db: Session = Depends(get_db)) -> dict:
        if not re.fullmatch(NODE_PATTERN, node_id):
            raise HTTPException(404, "Relay node not found")
        node = db.get(RelayNode, node_id, with_for_update=True)
        if not node:
            raise HTTPException(404, "Relay node not found")
        if payload.action == "enable" and not node.token_hash:
            raise HTTPException(409, "Install a Relay credential first")
        enabled = payload.action == "enable"
        if node.enabled != enabled or (payload.action == "revoke" and node.token_hash):
            node.enabled = enabled
            if payload.action == "revoke":
                node.token_hash = None
                db.execute(delete(RelayFriendship).where(RelayFriendship.node_id == node.id))
            db.add(AuditLog(user_id=owner.id, action=f"relay.node_{payload.action}",
                            entity_type="relay_node", entity_id=node.id, data={}))
            db.commit()
        return {"ok": True}

    return admin_router

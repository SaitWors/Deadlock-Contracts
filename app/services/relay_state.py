from __future__ import annotations

from datetime import datetime, timedelta, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..config import settings
from ..models import ContractRelayConnection, utcnow
from ..relay_models import RelayFriendship, RelayNode


FRESHNESS = timedelta(minutes=5)
COMMUNITY_EXPIRY_WARNING = timedelta(hours=24)
COMMUNITY_AUTH_LOST = {"expired", "invalid", "missing", "rejected"}
COMMUNITY_REAUTHORIZE = {"refresh_expired", "refresh_rejected", "reauthorization_required"}


def utc(value: datetime) -> datetime:
    return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value.astimezone(timezone.utc)


def iso(value: datetime | None) -> str | None:
    return utc(value).isoformat() if value else None


def record_community(previous: dict | None, observation: dict, now: datetime) -> dict:
    """Track one authorization cycle across repeated observations and manager restarts."""
    previous = previous or {}
    observed_at = datetime.fromisoformat(observation["observed_at"])
    last_observation = previous.get("observation")
    if last_observation and observed_at <= datetime.fromisoformat(last_observation["observed_at"]):
        return previous

    expires_at = observation.get("expires_at")
    prior_cycle = previous.get("cycle")
    cycle = expires_at or prior_cycle
    same_cycle = bool(previous) and cycle == prior_cycle
    state = {
        "observation": observation, "cycle": cycle,
        "first_seen_at": previous["first_seen_at"] if same_cycle else observation["observed_at"],
    }
    if same_cycle and "recovered_at" in previous:
        state["recovered_at"] = previous["recovered_at"]

    lost = previous.get("authorization_lost", False)
    if prior_cycle is not None and prior_cycle <= observed_at.timestamp():
        lost = True
    if observation["credential"] in COMMUNITY_AUTH_LOST or observation["relationship_check"] == "rejected":
        lost = True
    elif (observation["relationship_check"] == "confirmed" and expires_at is not None
          and expires_at > now.timestamp() and observed_at >= now - FRESHNESS):
        checked_at = observation["relationship_checked_at"]
        if datetime.fromisoformat(checked_at) >= now - FRESHNESS:
            if lost:
                state["recovered_at"] = checked_at
            lost = False
    state["authorization_lost"] = lost
    return state


def community_view(node: RelayNode, now: datetime, *, enabled: bool) -> dict | None:
    state = node.steam_community
    if not state:
        return None
    observation = state["observation"]
    observed_at = datetime.fromisoformat(observation["observed_at"])
    heartbeat_at = utc(node.last_heartbeat_at) if node.last_heartbeat_at else None
    fresh_until = min(heartbeat_at, observed_at) + FRESHNESS if heartbeat_at else None
    check_time = observation.get("relationship_checked_at")
    check_until = datetime.fromisoformat(check_time) + FRESHNESS if check_time else None
    fresh = enabled and fresh_until is not None and now <= fresh_until
    relationship = "unknown"
    if fresh and (check_until is None or now <= check_until):
        relationship = observation["relationship_check"]
    expiry = observation.get("expires_at")
    status = observation["credential"]
    if not enabled:
        status = "disabled"
    elif status == "expired" or (expiry is not None and expiry <= now.timestamp()):
        status = "expired"
    elif not fresh:
        status = "stale"
    elif relationship == "rejected":
        status = "rejected"
    elif expiry is not None:
        status = "expiring" if expiry - now.timestamp() <= COMMUNITY_EXPIRY_WARNING.total_seconds() else "valid"
    return {
        **observation, "status": status, "relationship_check": relationship,
        "fresh_until": iso(fresh_until), "relationship_fresh_until": iso(check_until),
        "expiry_inferred": status == "expired" and (not fresh or observation["credential"] != "expired"),
        "requires_manual_authorization": status in COMMUNITY_AUTH_LOST or (
            fresh and observation.get("renewal_status") in COMMUNITY_REAUTHORIZE
        ),
    }


def friendship_query():
    return (
        select(RelayFriendship)
        .join(RelayNode, RelayNode.id == RelayFriendship.node_id)
        .where(RelayNode.enabled.is_(True), RelayNode.friendship_writes.is_(True), RelayNode.token_hash.is_not(None))
    )


def observation_allowed(connection: ContractRelayConnection, observed_at: datetime) -> bool:
    instant = utc(observed_at)
    return instant >= utc(connection.consented_at) and (
        connection.friendship_cleared_at is None or instant > utc(connection.friendship_cleared_at)
    )


def summarize_connection(connection: ContractRelayConnection, observations: list[RelayFriendship], now: datetime) -> dict:
    expires_at = connection.auto_enrollment_expires_at
    if expires_at is not None:
        return {
            "status": "pending" if utc(expires_at) > now else "disconnected",
            "friendship_source": None,
            "friendship_observed_at": None,
        }
    cutoff = now - timedelta(hours=24)
    latest = []
    if connection.friendship_confirmed_at:
        latest.append((utc(connection.friendship_confirmed_at), "connected", "manual"))
    latest.extend(
        (utc(row.observed_at), row.state, row.source if row.source in ("steam_web_api", "steam_session") else "relay_manual")
        for row in observations
        if utc(row.observed_at) >= cutoff and observation_allowed(connection, row.observed_at)
    )
    observed_at, state, source = max(latest, default=(None, "pending", None))
    return {
        "status": "pending" if state == "unknown" else state,
        "friendship_source": source,
        "friendship_observed_at": iso(observed_at),
    }


def connection_status(db: Session, connection: ContractRelayConnection) -> dict:
    observations = []
    if settings.relay_enabled:
        observations = list(db.scalars(friendship_query().where(RelayFriendship.connection_id == connection.id)))
    return summarize_connection(connection, observations, utcnow())

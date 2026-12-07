from __future__ import annotations

import io
import json
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from urllib.error import HTTPError, URLError

import pytest
from fastapi import Response
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session

from app import worker
from app.config import settings
from app.contract_relay import opt_in, opt_out
from app.db import Base
from app.models import OutboxEvent, User
from app.relay_models import RelayNode
from app.services import relay_notifications as notifications, telegram_moderation
from app.services.relay_state import record_community


NOW = datetime(2026, 11, 27, 12, tzinfo=timezone.utc)


@pytest.fixture
def db():
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    with Session(engine, expire_on_commit=False) as session:
        yield session
    engine.dispose()


@pytest.fixture
def configured(monkeypatch):
    result = replace(
        settings,
        relay_enabled=True,
        relay_notifications_enabled=True,
        telegram_bot_token="123456:" + "x" * 35,
        relay_telegram_chat_id="-1001234567890",
        relay_telegram_thread_id=42,
    )
    monkeypatch.setattr(notifications, "settings", result)
    monkeypatch.setattr(worker, "settings", result)
    monkeypatch.setattr(telegram_moderation, "settings", result)
    return result


def _node(db, *, updated_at, **ingest):
    node = RelayNode(
        id="mcg", token_hash="f" * 64, enabled=True, friendship_writes=False,
        last_heartbeat_at=updated_at,
        ingest={"observed_at": updated_at.isoformat(), **ingest},
    )
    db.add(node)
    db.commit()
    return node


def _events(db):
    return list(db.scalars(select(OutboxEvent).order_by(OutboxEvent.created_at)))


def _types(db):
    return [event.payload["type"] for event in _events(db)]


def test_maintenance_queues_a_stale_episode_and_daily_summary_once(db, configured):
    _node(db, updated_at=NOW - timedelta(minutes=6), container_status="exited", steam_session="expired")
    notifications.collect(db, NOW)
    db.commit()
    notifications.collect(db, NOW + timedelta(hours=2))
    db.commit()

    assert _types(db) == ["heartbeat_stale", "daily_summary"]
    assert _events(db)[0].payload["node_id"] == "mcg"
    assert "2026-11-26" in _events(db)[1].payload["message"]


def test_fresh_diagnostics_are_distinct_and_deduplicated(db, configured):
    node = _node(
        db, updated_at=NOW, container_status="exited", steam_session="expired",
        last_history_rate_limit_at=(NOW - timedelta(minutes=1)).isoformat(),
        metrics={"metadata_available": 0},
    )
    notifications.collect(db, NOW)
    db.commit()
    later = NOW + timedelta(minutes=2)
    node.last_heartbeat_at = later
    node.ingest = {**node.ingest, "observed_at": later.isoformat()}
    db.commit()
    notifications.collect(db, later)
    db.commit()

    assert _types(db) == [
        "ingest_stopped", "steam_session_expired", "history_rate_limited",
        "metadata_quota_exhausted", "daily_summary",
    ]


def test_missing_telemetry_does_not_claim_steam_expiry_or_quota(db, configured):
    _node(
        db, updated_at=NOW, container_status="unknown", steam_session="unavailable",
        last_history_rate_limit_at=(NOW - timedelta(hours=3)).isoformat(),
        metrics={"metadata_available": None},
    )
    notifications.collect(db, NOW)
    db.commit()

    assert _types(db) == ["daily_summary"]


def _community(db, node, *, at, expires, relationship="confirmed", credential="valid", **extra):
    previous = node.steam_community
    snapshot = {
        "observed_at": at.isoformat(), "credential": credential, "relationship_check": relationship,
        "renewal_mode": "manual", **extra,
    }
    if expires is not None:
        snapshot["expires_at"] = int(expires.timestamp())
    if relationship != "unchecked":
        snapshot["relationship_checked_at"] = at.isoformat()
    if relationship == "confirmed":
        snapshot["last_confirmed_at"] = at.isoformat()
    node.last_heartbeat_at = at
    node.ingest = {**node.ingest, "steam_community": record_community(previous, snapshot, at)}
    db.commit()


def _community_types(db):
    return [kind for kind in _types(db) if kind.startswith("steam_community_")]


def test_community_thresholds_deduplicate_and_expire_without_a_new_heartbeat(db, configured):
    node = _node(db, updated_at=NOW)
    expires = NOW + timedelta(hours=26)
    _community(db, node, at=NOW, expires=expires)
    for remaining in (24, 6, 1):
        instant = expires - timedelta(hours=remaining)
        _community(db, node, at=instant, expires=expires)
        notifications.collect(db, instant)
        notifications.collect(db, instant + timedelta(minutes=1))
        db.commit()

    notifications.collect(db, expires)
    notifications.collect(db, expires + timedelta(hours=1))
    db.commit()
    assert _community_types(db) == [
        "steam_community_expiring_24h", "steam_community_expiring_6h", "steam_community_expiring_1h",
        "steam_community_expired",
    ]
    expiry = next(event for event in _events(db) if event.payload["type"] == "steam_community_expired")
    assert "по данным cookie" in expiry.payload["message"]
    assert expiry.payload["node_id"] == node.id


def test_new_daily_cookie_and_skipped_thresholds_do_not_create_backlog(db, configured):
    node = _node(db, updated_at=NOW)
    expires = NOW + timedelta(hours=24)
    _community(db, node, at=NOW, expires=expires)
    notifications.collect(db, NOW)
    db.commit()
    assert not _community_types(db)

    later = expires - timedelta(minutes=50)
    _community(db, node, at=later, expires=expires)
    notifications.collect(db, later)
    db.commit()
    assert _community_types(db) == ["steam_community_expiring_1h"]

    later += timedelta(minutes=5)
    _community(db, node, at=later, expires=later + timedelta(hours=20))
    notifications.collect(db, later)
    db.commit()
    assert _community_types(db) == ["steam_community_expiring_1h"]


def test_community_recovery_requires_a_fresh_confirmed_relationship_check(db, configured):
    node = _node(db, updated_at=NOW, steam_session="active")
    _community(db, node, at=NOW, expires=NOW + timedelta(hours=9), relationship="rejected")
    notifications.collect(db, NOW)
    notifications.collect(db, NOW + timedelta(minutes=1))
    db.commit()
    assert _community_types(db) == ["steam_community_rejected"]

    later = NOW + timedelta(minutes=2)
    expires = later + timedelta(hours=24)
    _community(db, node, at=later, expires=expires, relationship="unchecked")
    notifications.collect(db, later)
    db.commit()
    assert _community_types(db) == ["steam_community_rejected"]

    later += timedelta(minutes=1)
    _community(db, node, at=later, expires=expires)
    notifications.collect(db, later)
    notifications.collect(db, later + timedelta(minutes=1))
    db.commit()
    assert _community_types(db) == ["steam_community_rejected", "steam_community_restored"]
    restored = next(event for event in _events(db) if event.payload["type"] == "steam_community_restored")
    assert "списку друзей" in restored.payload["message"]
    assert "очередь" not in restored.payload["message"]


@pytest.mark.parametrize(("renewal_status", "expected"), [
    ("failed", "steam_community_renewal_failed"),
    ("refresh_expired", "steam_community_refresh_token_unusable"),
    ("refresh_rejected", "steam_community_refresh_token_unusable"),
    ("reauthorization_required", "steam_community_manual_authorization_required"),
])
def test_community_supported_renewal_failures_have_safe_deduplicated_messages(db, configured, renewal_status, expected):
    node = _node(db, updated_at=NOW)
    _community(
        db, node, at=NOW, expires=NOW + timedelta(hours=8), renewal_mode="automatic",
        renewal_status=renewal_status, last_renewal_attempt_at=NOW.isoformat(),
    )
    notifications.collect(db, NOW)
    notifications.collect(db, NOW + timedelta(minutes=1))
    db.commit()
    assert _community_types(db) == [expected]


def test_community_missing_cookie_alert_respects_notification_flag(db, configured, monkeypatch):
    node = _node(db, updated_at=NOW)
    _community(db, node, at=NOW, expires=None, credential="missing", relationship="unchecked")
    monkeypatch.setattr(notifications, "settings", replace(configured, relay_notifications_enabled=False))
    notifications.collect(db, NOW)
    assert not _types(db)
    monkeypatch.setattr(notifications, "settings", configured)
    notifications.collect(db, NOW)
    db.commit()
    assert _community_types(db) == ["steam_community_manual_authorization_required"]


def test_opt_in_queues_once_without_player_identifiers(db, configured):
    user = User(display_name="Private", steam_id64=76561197960265737, account_id=9)
    db.add(user)
    db.commit()
    opt_in(Response(), user, db)
    opt_in(Response(), user, db)
    opt_out(Response(), user, db)
    opt_in(Response(), user, db)

    assert _types(db) == ["new_application"]
    payload = _events(db)[0].payload
    assert set(payload) == {"type", "message", "occurred_at"}
    assert "Private" not in str(payload)
    assert "76561197960265737" not in str(payload)


def test_disabled_feature_keeps_pending_delivery_in_outbox(db, configured, monkeypatch):
    notifications.collect(db, NOW)
    db.commit()
    disabled = replace(configured, relay_notifications_enabled=False)
    monkeypatch.setattr(notifications, "settings", disabled)
    notifications.collect(db, NOW + timedelta(days=1))
    db.commit()
    assert _types(db) == ["daily_summary"]
    assert worker.dispatch_outbox(db) is False
    assert _events(db)[0].published_at is None


def test_delivery_requires_telegram_ack_and_honors_retry_after(db, configured, monkeypatch):
    notifications.collect(db, NOW)
    db.commit()
    clock = NOW + timedelta(minutes=5)
    monkeypatch.setattr(worker, "utcnow", lambda: clock)
    event = _events(db)[0]
    requests = []

    def receive(request, *, timeout):
        requests.append(request)
        if len(requests) == 1:
            body = json.dumps({
                "ok": False, "error_code": 429,
                "description": configured.telegram_bot_token,
                "parameters": {"retry_after": 600},
            }).encode()
            raise HTTPError(request.full_url, 429, "rate limited", {}, io.BytesIO(body))
        response = io.BytesIO(json.dumps({
            "ok": True, "result": {"message_id": 123, "chat": {"id": -1001234567890}},
        }).encode())
        response.status = 200
        return response

    monkeypatch.setattr(telegram_moderation.urllib.request, "urlopen", receive)
    assert worker.dispatch_outbox(db) is True
    db.refresh(event)
    assert event.attempts == 1 and event.published_at is None
    assert event.run_after.replace(tzinfo=timezone.utc) >= clock + timedelta(seconds=600)
    assert configured.telegram_bot_token not in event.last_error
    assert configured.telegram_bot_token not in str(event.payload)

    event.run_after = NOW
    db.commit()
    assert worker.dispatch_outbox(db) is True
    db.refresh(event)
    assert event.published_at is not None
    assert requests[0].data == requests[1].data
    assert requests[1].full_url == f"https://api.telegram.org/bot{configured.telegram_bot_token}/sendMessage"
    assert json.loads(requests[1].data) == {
        "chat_id": configured.relay_telegram_chat_id,
        "message_thread_id": 42,
        "text": event.payload["message"],
        "link_preview_options": {"is_disabled": True},
        "protect_content": True,
    }


@pytest.mark.parametrize("reply", [
    {"ok": False, "description": "test rejected"},
    {"ok": True, "result": {}},
    {"ok": True, "result": {"message_id": True}},
])
def test_unconfirmed_telegram_delivery_is_not_published(db, configured, monkeypatch, reply):
    notifications.collect(db, NOW)
    db.commit()
    monkeypatch.setattr(worker, "utcnow", lambda: NOW + timedelta(minutes=5))

    def receive(request, *, timeout):
        response = io.BytesIO(json.dumps(reply).encode())
        response.status = 200
        return response

    monkeypatch.setattr(telegram_moderation.urllib.request, "urlopen", receive)
    assert worker.dispatch_outbox(db) is True
    event = _events(db)[0]
    assert event.published_at is None and event.attempts == 1


def test_relay_network_error_is_redacted_and_zero_thread_is_omitted(db, configured, monkeypatch, caplog):
    notifications.collect(db, NOW)
    db.commit()
    monkeypatch.setattr(notifications, "settings", replace(configured, relay_telegram_thread_id=0))
    monkeypatch.setattr(worker, "utcnow", lambda: NOW + timedelta(minutes=5))
    requests = []

    def receive(request, *, timeout):
        requests.append(request)
        raise URLError(request.full_url)

    monkeypatch.setattr(telegram_moderation.urllib.request, "urlopen", receive)
    assert worker.dispatch_outbox(db) is True
    event = _events(db)[0]
    assert event.published_at is None and event.attempts == 1
    assert len(requests) == 1
    assert "message_thread_id" not in json.loads(requests[0].data)
    assert configured.telegram_bot_token not in event.last_error
    assert configured.telegram_bot_token not in caplog.text


def test_worker_requires_telegram_token_chat_and_valid_thread(configured):
    worker_settings = replace(configured, service_role="worker")
    worker_settings.validate()
    for field, value, error in (
        ("telegram_bot_token", "", "TELEGRAM_BOT_TOKEN"),
        ("relay_telegram_chat_id", "", "CONTRACT_RELAY_TELEGRAM_CHAT_ID"),
        ("relay_telegram_chat_id", "@public_channel", "CONTRACT_RELAY_TELEGRAM_CHAT_ID"),
        ("relay_telegram_chat_id", "0", "CONTRACT_RELAY_TELEGRAM_CHAT_ID"),
        ("relay_telegram_thread_id", -1, "CONTRACT_RELAY_TELEGRAM_THREAD_ID"),
    ):
        with pytest.raises(RuntimeError, match=error):
            replace(worker_settings, **{field: value}).validate()
    replace(worker_settings, relay_notifications_enabled=False, telegram_bot_token="",
            relay_telegram_chat_id="").validate()


def test_community_repeated_rejection_after_recovery_in_same_cookie(db, configured):
    node = _node(db, updated_at=NOW)
    expires = NOW + timedelta(hours=12)
    for minute, relationship in ((0, "rejected"), (1, "confirmed"), (2, "rejected"), (3, "confirmed")):
        instant = NOW + timedelta(minutes=minute)
        _community(db, node, at=instant, expires=expires, relationship=relationship)
        notifications.collect(db, instant)
        notifications.collect(db, instant + timedelta(seconds=10))
        db.commit()
    assert _community_types(db) == [
        "steam_community_rejected", "steam_community_restored",
        "steam_community_rejected", "steam_community_restored",
    ]

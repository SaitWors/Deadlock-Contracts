from __future__ import annotations

from datetime import datetime, timedelta
from uuid import NAMESPACE_URL, uuid5

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert as postgresql_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.orm import Session

from ..config import settings
from ..models import ContractRelayConnection, OutboxEvent, User
from ..relay_models import RelayNode
from .relay_state import COMMUNITY_EXPIRY_WARNING, FRESHNESS, community_view, iso, utc
from .telegram_moderation import TelegramDeliveryError, _telegram_api_call


EVENT_TYPE = "contract_relay.operator_notification"
STOPPED = {"exited", "dead", "created", "paused", "removing", "missing"}
QUOTA_SIGNALS = {
    "history": ("last_history_rate_limit_at", "Steam GC ограничил запросы истории матчей"),
    "metadata": ("last_metadata_quota_signal_at", "Ingest сообщил об ограничении запросов метаданных"),
}
QUOTA_NAMES = {"history": "истории матчей", "metadata": "метаданных"}
COMMUNITY_RENEWAL_ALERTS = {
    "failed": ("renewal_failed", "не удалось обновить cookie"),
    "refresh_expired": ("refresh_token_unusable", "срок refresh token истёк"),
    "refresh_rejected": ("refresh_token_unusable", "Steam отклонил refresh token"),
    "reauthorization_required": ("manual_authorization_required", "требуется ручная авторизация"),
}


def enabled() -> bool:
    return settings.relay_enabled and settings.relay_notifications_enabled


def _payload(kind: str, message: str, observed_at: datetime) -> dict:
    return {"type": kind, "message": f"Contract Relay — {message}", "occurred_at": iso(observed_at)}


def queue_application(db: Session, *, user_id: str, now: datetime) -> None:
    if enabled():
        _queue(
            db, kind="new_application",
            message="новая заявка на участие. Откройте раздел Contract Relay в админке.",
            key=f"{user_id}/{utc(now).date().isoformat()}", now=now,
        )


def _observed_timestamp(value: object) -> datetime | None:
    if not isinstance(value, str):
        return None
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        return None
    return utc(parsed) if parsed.tzinfo is not None else None


def _recent(value: datetime | None, now: datetime, age: timedelta) -> bool:
    return value is not None and now - age <= value <= now + FRESHNESS


def _event_id(entity: str, kind: str, key: str) -> str:
    return str(uuid5(NAMESPACE_URL, f"deadlock-contracts/relay/{entity}/{kind}/{key}"))


def _queue(
    db: Session, *, kind: str, message: str, key: str, now: datetime,
    node: RelayNode | None = None, observed_at: datetime | None = None,
) -> None:
    entity = node.id if node else "contract_relay"
    payload = _payload(kind, message, observed_at or now)
    if node:
        payload["node_id"] = node.id
    insert = postgresql_insert if db.get_bind().dialect.name == "postgresql" else sqlite_insert
    db.execute(
        insert(OutboxEvent).values(
            id=_event_id(entity, kind, key), event_type=EVENT_TYPE, aggregate_id=entity,
            payload=payload, created_at=now, run_after=now,
        ).on_conflict_do_nothing(index_elements=[OutboxEvent.id])
    )


def _collect_community(db: Session, node: RelayNode, now: datetime) -> None:
    view = community_view(node, now, enabled=True)
    if view is None or view["status"] == "stale":
        return
    record = node.steam_community
    cycle = str(record["cycle"] or "unconfigured")
    status = view["status"]
    occurred = _observed_timestamp(view["observed_at"])
    last_confirmed = _observed_timestamp(view.get("last_confirmed_at"))
    mode = "ручной" if view["renewal_mode"] == "manual" else "автоматический"
    details = [
        f"Узел — {node.id}",
        f"Режим обновления — {mode}",
        f"Последняя успешная проверка — {iso(last_confirmed) or 'неизвестно'}",
    ]
    if status == "expired":
        kind = "expired"
        message = "истёк срок авторизации по данным cookie" if view["expiry_inferred"] else "авторизация истекла"
        if view["expiry_inferred"]:
            occurred = datetime.fromtimestamp(view["expires_at"], tz=now.tzinfo)
    elif status == "rejected":
        kind, message = "rejected", "Steam отклонил авторизацию"
        occurred = _observed_timestamp(view["relationship_checked_at"])
    elif status in ("invalid", "missing"):
        kind, message = "manual_authorization_required", "требуется действующая Community cookie"
    elif view.get("renewal_status") in COMMUNITY_RENEWAL_ALERTS:
        kind, message = COMMUNITY_RENEWAL_ALERTS[view["renewal_status"]]
        occurred = _observed_timestamp(view.get("last_renewal_attempt_at")) or occurred
    else:
        recovered_at = _observed_timestamp(record.get("recovered_at"))
        if view["relationship_check"] == "confirmed" and _recent(recovered_at, now, FRESHNESS):
            _queue(
                db, kind="steam_community_restored", key=f"{cycle}/{iso(recovered_at)}",
                node=node, now=now, observed_at=recovered_at,
                message=f"Steam Community на {node.id} снова подтвердил доступ к списку друзей.",
            )

        expiry = view.get("expires_at")
        if expiry is None:
            return
        remaining = expiry - now.timestamp()
        if remaining <= 3600:
            hours = 1
        elif remaining <= 6 * 3600:
            hours = 6
        elif (remaining <= COMMUNITY_EXPIRY_WARNING.total_seconds()
              and expiry - datetime.fromisoformat(record["first_seen_at"]).timestamp()
              > COMMUNITY_EXPIRY_WARNING.total_seconds()):
            hours = 24
        else:
            return
        kind, message = f"expiring_{hours}h", f"до истечения авторизации осталось не более {hours} ч"
        details.append(f"Срок действия — {iso(datetime.fromtimestamp(expiry, tz=now.tzinfo))}")
    if view["requires_manual_authorization"]:
        details.append("Обновите авторизацию на MCG вручную.")
    else:
        details.append("Проверьте состояние Relay в админке.")
    # Expiry thresholds remain per cookie; failures after a confirmed recovery form a new episode.
    episode = record.get("recovered_at")
    key = f"{cycle}/{episode}" if episode and not kind.startswith("expiring_") else cycle
    _queue(
        db, kind=f"steam_community_{kind}", key=key, node=node, now=now, observed_at=occurred,
        message="\n".join([f"Steam Community — {message}.", *details]),
    )


def _collect_node(db: Session, node: RelayNode, now: datetime) -> str:
    _collect_community(db, node, now)
    heartbeat_at = utc(node.last_heartbeat_at) if node.last_heartbeat_at else None
    if heartbeat_at is None:
        return "нет heartbeat"
    if not _recent(heartbeat_at, now, FRESHNESS):
        _queue(
            db, kind="heartbeat_stale", message=f"нет свежего heartbeat от {node.id}",
            key=heartbeat_at.isoformat(), now=now, node=node,
        )
        return "heartbeat устарел"

    ingest = node.ingest or {}
    observed_at = _observed_timestamp(ingest.get("observed_at"))
    if not _recent(observed_at, now, FRESHNESS):
        return "нет свежего наблюдения Ingest"

    # Remind at most once per UTC hour while a fresh observation reports an ongoing problem.
    hour = now.strftime("%Y-%m-%dT%H")
    container_status = ingest.get("container_status")
    if container_status in STOPPED:
        _queue(
            db, kind="ingest_stopped", message=f"Ingest на {node.id} остановлен ({container_status})",
            key=hour, now=now, node=node, observed_at=observed_at,
        )
    if ingest.get("steam_session") == "expired":
        _queue(
            db, kind="steam_session_expired", message=f"наблюдение на {node.id} подтвердило истечение Steam-сессии",
            key=hour, now=now, node=node, observed_at=observed_at,
        )
    metrics = ingest.get("metrics") or {}
    for quota, (field, message) in QUOTA_SIGNALS.items():
        signal_at = _observed_timestamp(ingest.get(field))
        available = metrics.get(f"{quota}_available")
        if type(available) is int and available == 0:
            _queue(
                db, kind=f"{quota}_quota_exhausted", message=f"квота {QUOTA_NAMES[quota]} на {node.id} исчерпана",
                key=hour, now=now, node=node, observed_at=observed_at,
            )
        elif signal_at and _recent(signal_at, now, timedelta(hours=1)):
            _queue(
                db, kind=f"{quota}_rate_limited", message=f"{message} на {node.id}",
                key=signal_at.isoformat(), now=now, node=node, observed_at=signal_at,
            )
    return f"Ingest {container_status or 'unknown'}"


def collect(db: Session, now: datetime) -> None:
    if not enabled():
        return
    now = utc(now)
    nodes = db.scalars(select(RelayNode).where(
        RelayNode.enabled.is_(True), RelayNode.token_hash.is_not(None),
    ).order_by(RelayNode.id))
    states = [f"{node.id} — {_collect_node(db, node, now)}" for node in nodes]

    day_end = now.replace(hour=0, minute=0, second=0, microsecond=0)
    day_start = day_end - timedelta(days=1)
    day = day_start.date().isoformat()
    if db.get(OutboxEvent, _event_id("contract_relay", "daily_summary", day)):
        return
    applications = db.scalar(select(func.count()).select_from(OutboxEvent).where(
        OutboxEvent.event_type == EVENT_TYPE,
        OutboxEvent.payload["type"].as_string() == "new_application",
        OutboxEvent.created_at >= day_start,
        OutboxEvent.created_at < day_end,
    ))
    participants = db.scalar(select(func.count()).select_from(ContractRelayConnection).join(
        User, User.id == ContractRelayConnection.user_id,
    ).where(User.status == "ACTIVE", User.steam_id64 > 0))
    lines = [
        f"сводка за {day} UTC",
        f"Зарегистрировано новых заявок: {applications}",
        f"Активных подключений на момент сводки: {participants}",
        *states[:10],
    ]
    if not states:
        lines.append("Активных узлов нет")
    elif len(states) > 10:
        lines.append(f"Остальные узлы доступны в админке ({len(states) - 10})")
    _queue(db, kind="daily_summary", message="\n".join(lines), key=day, now=now)


def send(event: OutboxEvent) -> None:
    if not enabled():
        raise TelegramDeliveryError("Relay notifications are disabled")
    if not settings.relay_telegram_chat_id or not settings.telegram_bot_token:
        raise TelegramDeliveryError("Relay Telegram destination or token is not configured")
    request = {
        "chat_id": settings.relay_telegram_chat_id,
        "text": event.payload["message"],
        "link_preview_options": {"is_disabled": True},
        "protect_content": True,
    }
    if settings.relay_telegram_thread_id > 0:
        request["message_thread_id"] = settings.relay_telegram_thread_id
    try:
        result = _telegram_api_call("sendMessage", request)
    except TelegramDeliveryError as exc:
        # The shared client may include remote error descriptions or a URL.
        # Do not let these reach persistent Outbox errors or worker logs.
        raise TelegramDeliveryError(
            "Relay Telegram delivery failed", retry_after_seconds=exc.retry_after_seconds,
        ) from None
    except Exception:
        raise TelegramDeliveryError("Relay Telegram delivery failed") from None
    message_id = result.get("message_id")
    if type(message_id) is not int or message_id <= 0:
        raise TelegramDeliveryError("Telegram sendMessage returned no valid message_id")

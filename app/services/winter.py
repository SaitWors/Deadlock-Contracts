"""Winter Ritual uses confirmed contract facts and normal gifted pack entitlements."""
from datetime import datetime, timedelta, timezone
from logging import getLogger
from uuid import uuid4

from fastapi import HTTPException
from sqlalchemy import and_, func, or_, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert

from ..models import (
    ArchiveCard, ArchiveOperation, ArchivePack, ArchivePackVersion, BoardOption,
    ContractBoard, Evaluation, Match, RewardLedgerEntry, User, utcnow,
)
from ..pack_models import ArchivePackGift
from ..winter_models import WINTER_PACK_KIND, WINTER_SEASON, WinterContribution, WinterEvent
from . import archive_packs as packs
from . import souls
from .archive import aware, lock_user
from .match_trust import independent_provider_parts, provider_parts
from .progression import TRUSTED_REWARD_SOURCES

log = getLogger(__name__)
REWARD_KIND = "WINTER_STAGE_GIFT"
SEASON_END = datetime(2027, 1, 12, 21, tzinfo=timezone.utc)
FIXTURE_PROVIDERS = {"mock", "test", "demo", "sandbox"}


def defaults():
    return dict(
        id=WINTER_SEASON, revision=0, theme_enabled=False, tree_enabled=False,
        starts_at=datetime(2026, 12, 11, tzinfo=timezone.utc),
        ends_at=SEASON_END, claims_end_at=SEASON_END + timedelta(days=7),
        rules={"thresholds": [25, 50, 100, 150, 175, 200, 250],
               "minimum_contribution": 1, "reward_stages": [5, 7]},
        windows=[], pack_version_id=None, check_failed=False,
    )


def _insert(db, model):
    return (pg_insert if db.get_bind().dialect.name == "postgresql" else sqlite_insert)(model)


def _windows(event):
    return [(datetime.fromisoformat(w["start"]), datetime.fromisoformat(w["end"]) if w["end"] else aware(event.ends_at))
            for w in event.windows]


def _started(event, now):
    return bool(event.windows and datetime.fromisoformat(event.windows[0]["start"]) <= now)


def _version(db, event):
    return db.get(ArchivePackVersion, event.pack_version_id) if event.pack_version_id else None


def _benefit(stage):
    return f"{WINTER_SEASON}:stage:{stage}"


def _stats(db, user_id=None):
    total = func.count()
    participants = func.count(func.distinct(WinterContribution.user_id))
    personal = func.count().filter(WinterContribution.user_id == user_id) if user_id else func.count().filter(False)
    return db.execute(select(total, participants, personal).select_from(WinterContribution)
                      .where(WinterContribution.event_id == WINTER_SEASON)).one()


def _claimed_stages(db, user_id):
    keys = db.scalars(select(ArchiveOperation.benefit_key)
                      .where(ArchiveOperation.user_id == user_id, ArchiveOperation.kind == REWARD_KIND))
    return {int(key.rsplit(":", 1)[-1]) for key in keys if key}


def _reward_pool(db, version):
    config = version.config
    cards = {card.id: card for card in db.scalars(select(ArchiveCard).where(
        ArchiveCard.id.in_([entry["card_id"] for entry in config["entries"]])
    ))}
    weight = sum(entry["weight"] for entry in config["entries"])
    return {
        "title": config["title"], "description": config["description"],
        "draws": config["draws"], "odds": packs.rank_odds(config["entries"]),
        "duplicate_protection": souls.state(db).duplicate_protection,
        "entries": [{"id": card.id, "title": card.title, "rank": entry["rank"],
                     "percent": round(entry["weight"] * 100 / weight, 4)}
                    for entry in config["entries"] if (card := cards.get(entry["card_id"])) is not None],
    }


def public_status(db, user_id=None, *, include_pack=False, now=None):
    now = now or utcnow()
    event = db.get(WinterEvent, WINTER_SEASON)
    if event is None:
        return {"server_time": now, "theme_enabled": False, "event": None}
    start, end, claims_end = map(aware, (event.starts_at, event.ends_at, event.claims_end_at))
    result = {"server_time": now, "theme_enabled": event.theme_enabled and now < end,
              "starts_at": start, "ends_at": end, "event": None}
    windows = _windows(event)
    if not windows or now >= claims_end:
        return result
    scheduled_start = windows[0][0]
    if now < scheduled_start and not event.tree_enabled:
        return result
    total, participants, personal = _stats(db, user_id)
    claimed = _claimed_stages(db, user_id) if user_id else set()
    state = "upcoming" if now < scheduled_start else "claims" if now >= end else "active" if event.tree_enabled else "paused"
    minimum = event.rules["minimum_contribution"]
    stages = [{"stage": stage, "target": target,
               "reward": stage in event.rules["reward_stages"],
               "claimed": stage in claimed,
               "claimable": bool(user_id and state != "upcoming" and personal >= minimum and
                                 total >= target and stage in event.rules["reward_stages"] and stage not in claimed)}
              for stage, target in enumerate(event.rules["thresholds"], 1)]
    version = _version(db, event)
    result["event"] = {
        "state": state, "starts_at": scheduled_start, "ends_at": end, "claims_end_at": claims_end,
        "total": total, "participants": participants, "personal": personal if user_id else None,
        "minimum_contribution": minimum, "stages": stages,
        "pack_title": version.config["title"] if version else None,
        "pack": _reward_pool(db, version) if version and include_pack else None,
    }
    return result


def admin_status(db, now=None):
    event = db.get(WinterEvent, WINTER_SEASON)
    version = _version(db, event) if event else None
    data = (defaults() | {"checked_at": None}) if event is None else {
        key: getattr(event, key) for key in ("revision", "theme_enabled", "tree_enabled", "starts_at",
                                             "ends_at", "claims_end_at", "rules", "checked_at", "check_failed")
    }
    for key in ("starts_at", "ends_at", "claims_end_at", "checked_at"):
        if data.get(key):
            data[key] = aware(data[key])
    total, participants, _ = _stats(db)
    issued = db.scalar(select(func.count()).select_from(ArchiveOperation).where(ArchiveOperation.kind == REWARD_KIND))
    available_packs = db.scalars(select(ArchivePack).where(ArchivePack.season == WINTER_SEASON)
                                 .order_by(ArchivePack.created_at.desc())).all()
    return {**data, "pack_id": version.pack_id if version else None,
            "pack_revision": version.revision if version else None,
            "available_packs": [{"id": pack.id, "active": pack.active, "title": packs.pack_version(db, pack).config["title"]}
                                for pack in available_packs],
            "locked": bool(event and _started(event, now or utcnow())),
            "total": total, "participants": participants, "issued": issued}


def configure(db, owner_id, payload, now=None):
    event = db.get(WinterEvent, WINTER_SEASON, with_for_update=True)
    if event is None:
        db.execute(_insert(db, WinterEvent).values(**defaults()).on_conflict_do_nothing(index_elements=["id"]))
        event = db.get(WinterEvent, WINTER_SEASON, with_for_update=True)
    if event.revision != payload.revision:
        raise HTTPException(409, "Настройки изменились. Обновите страницу / Refresh the event settings")
    now = now or utcnow()
    dates = (payload.starts_at, payload.ends_at, payload.claims_end_at)
    rules = {"thresholds": payload.thresholds, "minimum_contribution": payload.minimum_contribution,
             "reward_stages": payload.reward_stages}
    version = _version(db, event)
    pack_id = str(payload.pack_id) if payload.pack_id else None
    locked = _started(event, now)
    if locked:
        saved_dates = tuple(map(aware, (event.starts_at, event.ends_at, event.claims_end_at)))
        if dates != saved_dates or rules != event.rules or pack_id != (version.pack_id if version else None):
            raise HTTPException(409, "Сроки и награды закреплены с начала события / Dates and rewards are pinned")
    else:
        pack = db.get(ArchivePack, pack_id) if pack_id else None
        version = packs.pack_version(db, pack) if pack and pack.season == WINTER_SEASON else None
        if pack_id and not version:
            raise HTTPException(422, "Выберите сезонный пак / Choose a seasonal pack")
        if payload.tree_enabled and rules["reward_stages"] and (
            not version or not pack.active or not packs.free_pool_cards(db, version.config)
        ):
            raise HTTPException(422, "Сначала подготовьте и включите сезонный пак / Prepare and enable a seasonal pack")
        event.starts_at, event.ends_at, event.claims_end_at = dates
        event.rules = rules
        event.pack_version_id = version.id if version else None

    windows = list(event.windows) if locked else []
    if payload.tree_enabled and (not windows or windows[-1]["end"]):
        start = max(payload.starts_at, now)
        if start >= payload.ends_at:
            raise HTTPException(422, "Срок события прошёл / Event has ended")
        windows.append({"start": start.isoformat(), "end": None})
    elif not payload.tree_enabled and windows and windows[-1]["end"] is None:
        windows[-1] = {**windows[-1], "end": min(now, payload.ends_at).isoformat()}
    event.windows = windows
    event.theme_enabled = payload.theme_enabled
    event.tree_enabled = payload.tree_enabled
    event.revision += 1
    packs.audit(db, owner_id, "winter_settings", WINTER_SEASON, {
        "revision": event.revision, "theme_enabled": event.theme_enabled, "tree_enabled": event.tree_enabled,
        "starts_at": payload.starts_at.isoformat(), "ends_at": payload.ends_at.isoformat(),
        "claims_end_at": payload.claims_end_at.isoformat(), "rules": rules, "pack_version_id": event.pack_version_id,
    })
    db.commit()
    return admin_status(db, now)


def reconcile(db, now=None):
    """Match time selects the earning window. The XP ledger confirms delivery."""
    event = db.get(WinterEvent, WINTER_SEASON, with_for_update=True)
    now = now or utcnow()
    if not event or not _started(event, now):
        return
    deadline = aware(event.claims_end_at)
    if event.checked_at and aware(event.checked_at) >= deadline and not event.check_failed:
        return
    windows = [and_(Match.started_at >= start, Match.ended_at < end)
               for start, end in _windows(event) if start <= now and start < end]
    reward = select(RewardLedgerEntry.id).where(
        RewardLedgerEntry.user_id == ContractBoard.user_id,
        RewardLedgerEntry.source_id == BoardOption.id, RewardLedgerEntry.asset == "XP",
        RewardLedgerEntry.delta > 0, RewardLedgerEntry.source_type.in_(TRUSTED_REWARD_SOURCES),
        RewardLedgerEntry.created_at < deadline, RewardLedgerEntry.created_at <= now,
    ).exists()
    recorded = select(WinterContribution.option_id).where(
        WinterContribution.event_id == event.id, WinterContribution.option_id == BoardOption.id,
    ).exists()
    rows = db.execute(select(BoardOption.id, ContractBoard.user_id, Match.ended_at, Match.provider)
                      .join(ContractBoard, ContractBoard.id == BoardOption.board_id)
                      .join(User, User.id == ContractBoard.user_id)
                      .join(Evaluation, Evaluation.id == BoardOption.final_evaluation_id)
                      .join(Match, Match.id == Evaluation.match_id)
                      .where(User.status == "ACTIVE", BoardOption.selected.is_(True),
                             BoardOption.status == "COMPLETED", Evaluation.status == "COMPLETED",
                             Evaluation.assignment_id == BoardOption.id, BoardOption.bound_match_id == Match.id,
                             Match.is_final.is_(True), Match.integrity_status != "CLIENT_ATTESTED_GEP",
                             BoardOption.locked_at <= Match.started_at, Match.started_at <= Match.ended_at,
                             Match.ended_at <= now, BoardOption.settled_at < deadline,
                             BoardOption.settled_at <= now, or_(False, *windows), reward, ~recorded))
    contributions = [{"event_id": event.id, "option_id": option, "user_id": user, "played_at": ended}
                     for option, user, ended, provider in rows
                     if independent_provider_parts(provider) and not FIXTURE_PROVIDERS.intersection(provider_parts(provider))]
    if contributions:
        stmt = _insert(db, WinterContribution).on_conflict_do_nothing(index_elements=["event_id", "option_id"])
        db.execute(stmt, contributions)
        # Core bulk inserts bypass the ORM flush hooks used by Journey.
        from .journey_queue import enqueue_sources
        enqueue_sources(db, [select(User.id).where(User.id.in_({c["user_id"] for c in contributions}))])
    event.checked_at = now
    event.check_failed = False
    db.commit()


def maintenance(factory):
    try:
        with factory() as db:
            reconcile(db)
    except Exception:
        log.exception("Winter Ritual progress reconciliation failed")
        with factory() as db:
            event = db.get(WinterEvent, WINTER_SEASON, with_for_update=True)
            if event:
                event.check_failed = True
                db.commit()


def claim(db, user_id, stage, now=None):
    lock_user(db, user_id)
    key = _benefit(stage)
    prior = db.scalar(select(ArchiveOperation).where(ArchiveOperation.user_id == user_id,
                                                    ArchiveOperation.benefit_key == key))
    if prior:
        return packs.receipt_payload(prior)

    event = db.get(WinterEvent, WINTER_SEASON)
    now = now or utcnow()
    if not event or not _started(event, now) or now >= aware(event.claims_end_at):
        raise HTTPException(409, "Получение наград закрыто / The claim period is closed")
    if stage not in event.rules["reward_stages"]:
        raise HTTPException(404, "Награда не найдена / Reward not found")
    total, _, personal = _stats(db, user_id)
    if total < event.rules["thresholds"][stage - 1] or personal < event.rules["minimum_contribution"]:
        raise HTTPException(409, "Условия получения ещё не выполнены / Reward requirements are not met")
    version = _version(db, event)
    if not version or version.config.get("kind") != WINTER_PACK_KIND:
        raise HTTPException(409, "Сезонный пак недоступен / Seasonal pack unavailable")
    operation, _ = packs.begin(db, user_id, REWARD_KIND, uuid4(), {"stage": stage})
    operation.benefit_key = key
    operation.pack_version_id = version.id
    db.add(ArchivePackGift(grant_id=operation.id, remaining=1))
    return packs.finish(db, operation, extra={"quantity": 1, "stage": stage, "title": version.config["title"]})

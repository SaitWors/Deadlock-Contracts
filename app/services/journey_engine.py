"""Reconcile trusted player facts into reversible, non-spendable Journey awards.

Never invoked by a page read. The queue key, player projection, current medals
and audit events change atomically. No XP, cards or inventory are minted here.
"""
from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone

from sqlalchemy import delete, false, select, update
from sqlalchemy.orm import Session

from ..journey_models import JourneyAward, JourneyAwardEvent, JourneyPolicy, JourneyQueue, JourneyState
from ..models import User, utcnow
from .journey_catalog import DEFINITIONS
from .journey_queue import enqueue as enqueue

log = logging.getLogger(__name__)


def _utc(value: datetime) -> datetime:
    return value if value.tzinfo else value.replace(tzinfo=timezone.utc)


def _records(state: JourneyState, summary: dict) -> list[dict]:
    """Keep distinct increases. A corrected best invalidates its old series."""
    current = {r["id"]: r for r in summary.get("records", [])}
    previous = {r["id"]: r for r in (state.summary or {}).get("records", [])}
    keep = {key for key, row in current.items() if key in previous and row["value"] >= previous[key]["value"]}
    history = [r for r in state.record_history or [] if r["id"] in keep]
    for key, row in current.items():
        old = previous.get(key)
        if old and row["value"] == old["value"]:
            if row == old:
                continue
            # A correction can shift the first occurrence of an unchanged record.
            history = [r for r in history if r["id"] != key or r["value"] != row["value"]]
        if row.get("at") and row["value"] > 0:
            history.append(row)
    return sorted(history, key=lambda r: r["at"], reverse=True)[:100]


def _serialize(db: Session, user_id: str) -> None:
    # Live jobs already claim a unique queue row. Operator-initiated historical
    # repairs can run in parallel, so serialize them with that same player too.
    if db.get_bind().dialect.name == "postgresql":
        db.execute(select(User.id).where(User.id == user_id).with_for_update(key_share=True)).scalar_one()
    else:
        # SQLite: obtain a write reservation before taking the facts snapshot.
        db.execute(update(JourneyState).where(false()).values(updated_at=JourneyState.updated_at))


def reconcile(db: Session, user_id: str, *, now: datetime | None = None, dry_run: bool = False) -> dict[str, int]:
    """Project one player. Caller owns the transaction, including failures."""
    from .journey_facts import build_facts

    if not dry_run:
        _serialize(db, user_id)
    # A writer can commit after the initial queue poll but before the key
    # is claimed. Snapshot the time only after acquiring the player's lock.
    now = _utc(now or utcnow())
    owned = {a.achievement_id: a for a in db.scalars(
        select(JourneyAward).where(JourneyAward.user_id == user_id).execution_options(populate_existing=True)
    )}
    disabled = set(db.scalars(select(JourneyPolicy.achievement_id).where(JourneyPolicy.enabled.is_(False))))
    # A pause blocks new trials. Owned trials still require current evidence.
    facts = build_facts(db, user_id, now=now, blocked_trials=disabled - owned.keys())
    state = db.get(JourneyState, user_id, populate_existing=True)
    counts = {"created": 0, "updated": 0, "revoked": 0, "earned": len(owned)}
    # build_facts indexes only observed metric families. Compare grant candidates
    # and existing entitlements, never sweep all definitions for every player.
    for key in facts.dates.keys() | owned.keys():
        rule = DEFINITIONS.get(key)
        award = owned.get(key)
        if not rule or not rule.enabled or (award and award.version != rule.version):
            # A retired/replaced definition cannot erase an older edition.
            continue
        at = facts.dates.get(key)
        if at is not None:
            at = _utc(at)
            if at > now or facts.values.get(rule.metric, 0) < rule.target:
                raise ValueError("Inconsistent Journey threshold or timestamp")
        if at is None:
            if award is None:
                continue
            action = "revoke"
            counts["revoked"] += 1
            counts["earned"] -= 1
            if not dry_run:
                db.delete(award)
        elif award is None:
            if key in disabled:
                continue
            action = "grant"
            counts["created"] += 1
            counts["earned"] += 1
            if not dry_run:
                db.add(JourneyAward(user_id=user_id, achievement_id=key, version=rule.version,
                                    earned_at=at, recorded_at=now))
        elif _utc(award.earned_at) != at:
            action = "correct"
            counts["updated"] += 1
            if not dry_run:
                award.earned_at = at
        else:
            continue
        if not dry_run:
            db.add(JourneyAwardEvent(user_id=user_id, achievement_id=key, version=rule.version,
                                     action=action, earned_at=at if at is not None else award.earned_at,
                                     recorded_at=now))
    if not dry_run:
        if state is None:
            state = JourneyState(user_id=user_id)
            db.add(state)
        state.record_history = _records(state, facts.summary)
        state.values = facts.values
        state.summary = facts.summary
        state.updated_at = now
        db.flush()
    return counts


def process_next(db: Session, *, now: datetime | None = None, user_id: str | None = None) -> bool:
    """Claim one key and refresh it within a short transaction.

    Deleting *before* reading source rows is deliberate. A concurrent insert for
    the same player waits for the delete and leaves a new invalidation. A crash
    rolls the delete back. Failed work retains its place with bounded backoff.
    """
    polled_at = _utc(now or utcnow())
    ready = select(JourneyQueue.user_id).join(User).where(JourneyQueue.available_at <= polled_at)
    if user_id is not None:
        ready = ready.where(JourneyQueue.user_id == user_id)
    ready = ready.order_by(JourneyQueue.available_at, JourneyQueue.user_id).limit(1).with_for_update(
        key_share=True, skip_locked=True,
    )
    claim = db.execute(delete(JourneyQueue).where(JourneyQueue.user_id == ready.scalar_subquery())
                       .returning(JourneyQueue.user_id, JourneyQueue.pending_since, JourneyQueue.attempts)
                       .execution_options(synchronize_session="fetch")).first()
    if claim is None:
        return False

    try:
        with db.begin_nested():
            reconcile(db, claim.user_id, now=now)
    except Exception as exc:
        # Do not copy exception messages, player facts or SQL into the admin UI.
        reason = type(exc).__name__[:96]
        db.add(JourneyQueue(user_id=claim.user_id, pending_since=claim.pending_since,
                            available_at=polled_at + timedelta(seconds=min(3600, 15 * 2 ** min(8, claim.attempts))),
                            attempts=claim.attempts + 1, last_error=reason))
        log.warning("Journey refresh deferred (%s), attempt %d", reason, claim.attempts + 1)
    return True


def process_batch(factory, *, limit: int = 4) -> int:
    processed = 0
    for _ in range(limit):
        with factory.begin() as db:
            if not process_next(db):
                break
        processed += 1
    return processed

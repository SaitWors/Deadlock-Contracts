"""Transactional invalidation of the private Journey projection.

Only a player identifier goes into the queue. The worker must read authoritative
facts again, never trust an event payload. In particular a GEP import can request
a refresh but cannot satisfy an award condition by itself.
"""
from __future__ import annotations

from itertools import chain

from sqlalchemy import event, false, inspect, literal, select, union_all
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.orm import Session

from ..journey_models import JourneyQueue
from ..models import (
    ArchiveCard, ArchiveItem, ArchiveOperation, BoardOption, ContractBoard,
    Evaluation, Match, MatchParticipant, RewardLedgerEntry,
    SessionToken, User, utcnow,
)
from ..winter_models import WinterContribution


def _insert(db):
    return {"postgresql": pg_insert, "sqlite": sqlite_insert}[db.get_bind().dialect.name](JourneyQueue)


def enqueue(db: Session, user_id: str) -> None:
    """Explicit retry, in the caller's transaction. No commits and no XP writes."""
    now = utcnow()
    db.execute(_insert(db).values(user_id=user_id, pending_since=now, available_at=now, attempts=0)
               .on_conflict_do_update(index_elements=["user_id"],
                                      set_={"available_at": now, "attempts": 0, "last_error": None}))


def enqueue_sources(db: Session, sources: list) -> None:
    """One bounded round trip per flush, including multi-player match revisions."""
    if not sources:
        return
    now = utcnow()
    ids = union_all(*sources).subquery()
    # Filter out deleted users and acquire queue keys in a consistent order.
    users = select(User.id, literal(now), literal(now), literal(0)).where(
        User.id.in_(select(ids.c[0]))
    ).order_by(User.id)
    # ON CONFLICT DO NOTHING could lose an update: a worker might remove the
    # existing key while this source transaction is still uncommitted. PostgreSQL
    # locks a conflicting row for DO UPDATE even when its WHERE prevents writes.
    db.execute(_insert(db).from_select(
        ["user_id", "pending_since", "available_at", "attempts"], users, include_defaults=False
    ).on_conflict_do_update(index_elements=["user_id"], set_={"attempts": 0}, where=false()))


@event.listens_for(Session, "after_flush")
def _capture_changes(db, _context):
    users, boards, options, matches, accounts, cards = set(), set(), set(), set(), set(), set()
    new, dirty, deleted = db.new, db.dirty, db.deleted
    for row in chain(new, dirty, deleted):
        if row in dirty and not db.is_modified(row, include_collections=False):
            continue
        if isinstance(row, SessionToken) and row in new:
            # Bootstrap a player at sign-in, never on a dashboard GET or token touch.
            users.add(row.user_id)
        elif isinstance(row, User) and row in dirty:
            if any(inspect(row).attrs[field].history.has_changes() for field in ("account_id", "xp")):
                users.add(row.id)
        elif isinstance(row, (RewardLedgerEntry, WinterContribution)):
            users.add(row.user_id)
            users.update(inspect(row).attrs.user_id.history.deleted)
        elif isinstance(row, (ArchiveOperation, ArchiveItem)):
            if row.scope == "REAL" or "REAL" in inspect(row).attrs.scope.history.deleted:
                users.add(row.user_id)
                users.update(inspect(row).attrs.user_id.history.deleted)
        elif isinstance(row, ArchiveCard):
            users.add(row.creator_id)
            users.update(inspect(row).attrs.creator_id.history.deleted)
            if row in dirty and any(inspect(row).attrs[field].history.has_changes()
                                       for field in ("rank", "hero", "status", "season")):
                cards.add(row.id)
        elif isinstance(row, ContractBoard):
            if row in deleted or row.status != "OFFERED":
                users.add(row.user_id)
        elif isinstance(row, BoardOption):
            if row.selected or True in inspect(row).attrs.selected.history.deleted:
                boards.add(row.board_id)
        elif isinstance(row, Evaluation):
            options.add(row.assignment_id)
        elif isinstance(row, MatchParticipant):
            accounts.add(row.account_id)
            accounts.update(inspect(row).attrs.account_id.history.deleted)
        elif isinstance(row, Match) and row in dirty:
            matches.add(row.id)

    sources = []
    users.discard(None)
    if users:
        sources.append(select(User.id).where(User.id.in_(users)))
    if boards:
        sources.append(select(ContractBoard.user_id).where(ContractBoard.id.in_(boards)))
    if options:
        sources.append(select(ContractBoard.user_id).join(BoardOption).where(BoardOption.id.in_(options)))
    if accounts:
        sources.append(select(User.id).where(User.account_id.in_(accounts)))
    if matches:
        sources.append(select(User.id).join(MatchParticipant, User.account_id == MatchParticipant.account_id)
                       .where(MatchParticipant.match_id.in_(matches)))
        sources.append(select(ContractBoard.user_id).join(BoardOption).where(BoardOption.bound_match_id.in_(matches)))
    if cards:
        sources.append(select(ArchiveItem.user_id).where(ArchiveItem.card_id.in_(cards), ArchiveItem.scope == "REAL"))
    enqueue_sources(db, sources)

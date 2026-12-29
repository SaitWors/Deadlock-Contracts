"""Private rank observations against canonical scores and real SQL."""

import importlib.util
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import pytest
import test_journey_engine
from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import event, select
from sqlalchemy.exc import IntegrityError

from app import worker
from app.journey_models import JourneyRank, JourneyState
from app.models import PublicProfile, RewardLedgerEntry, User
from app.services import journey_rank
from app.services.archive import aware
from app.services.leaderboard import public_leaderboard

factory = test_journey_engine.factory
pg = test_journey_engine.pg
NOW = datetime(2026, 12, 21, 21, tzinfo=timezone.utc)
HOUR = timedelta(hours=1)


def credit(db, user_id, amount, source="assignment"):
    db.add(RewardLedgerEntry(user_id=user_id, delta=amount, source_type=source, source_id=str(uuid4()),
                             balance_after=amount, created_at=NOW - HOUR))


def player(db, user_id, amount, *, tracked=True, public=True, stats=True, status="ACTIVE"):
    db.add(User(id=user_id, display_name=user_id, status=status))
    db.flush()
    db.add(PublicProfile(user_id=user_id, slug="profile-" + user_id, is_public=public, show_stats=stats))
    if tracked:
        db.add(JourneyState(user_id=user_id))
    credit(db, user_id, amount)


@pytest.mark.parametrize("backend", ["factory", "pg"], ids=["sqlite", "postgres"])
def test_observation_uses_original_places_and_only_replaces_on_improvement(request, backend):
    sessions = request.getfixturevalue(backend)
    with sessions.begin() as db:
        player(db, "leader", 500, tracked=False)
        player(db, "alpha", 300)
        player(db, "beta", 300)
        player(db, "unpublished", 900, public=False)
        player(db, "hidden", 1000, stats=False)
        player(db, "blocked", 1100, status="BANNED")
        credit(db, "beta", 2000, source="ADMIN_ADJUSTMENT")
    journey_rank.observe_ranks(sessions, now=NOW.astimezone(timezone(3 * HOUR)))
    journey_rank.observe_ranks(sessions, now=NOW + HOUR)
    with sessions.begin() as db:
        rows = db.scalars(select(JourneyRank).order_by(JourneyRank.rank)).all()
        assert [(r.user_id, r.rank, aware(r.observed_at)) for r in rows] == [("alpha", 2, NOW), ("beta", 3, NOW)]
        credit(db, "beta", 250)
    journey_rank.observe_ranks(sessions, now=NOW + 2 * HOUR)
    with sessions.begin() as db:
        alpha, beta = (db.get(JourneyRank, name) for name in ("alpha", "beta"))
        assert (alpha.rank, aware(alpha.observed_at)) == (2, NOW)
        assert (beta.rank, aware(beta.observed_at)) == (1, NOW + 2 * HOUR)
        board = public_leaderboard(db, "all_time", now=NOW + 2 * HOUR)
        assert board["rows"][2]["slug"] == "profile-alpha"
        assert not any("observed_at" in row or "user_id" in row or "best_rank" in row for row in board["rows"])
        db.scalar(select(PublicProfile).filter_by(user_id="alpha")).show_stats = False
        credit(db, "alpha", 1000)
        db.delete(db.get(User, "beta"))
    journey_rank.observe_ranks(sessions, now=NOW + 3 * HOUR)
    with sessions() as db:
        assert db.get(JourneyRank, "alpha").rank == 2
        assert not db.get(JourneyRank, "beta")


def test_top_100_cutoff_and_single_bulk_write(factory):
    journey_rank.observe_ranks(factory, now=NOW)
    with factory.begin() as db:
        for i in range(1, 102):
            player(db, str(i), 200 - i)
    writes = []

    @event.listens_for(factory.kw["bind"], "before_cursor_execute")
    def capture(conn, cursor, statement, params, context, many):
        if statement.startswith("INSERT INTO journey_ranks"):
            writes.append(statement)

    journey_rank.observe_ranks(factory, now=NOW)
    assert len(writes) == 1
    with factory() as db:
        assert db.get(JourneyRank, "100").rank == 100
        assert not db.get(JourneyRank, "101")


def test_worker_limits_frequency_and_retries_failed_observations(factory, monkeypatch, caplog):
    with factory.begin() as db:
        player(db, "alpha", 50)
    monkeypatch.setattr(worker, "SessionLocal", factory)
    monkeypatch.setattr(worker, "time", SimpleNamespace(monotonic=lambda: 10))

    def fail(db, *args, **kwargs):
        db.add(JourneyRank(user_id="alpha", rank=100, observed_at=NOW))
        db.flush()
        raise RuntimeError("private profile data")

    with monkeypatch.context() as patch:
        patch.setattr(journey_rank, "public_leaderboard", fail)
        retry = worker._poll_journey_ranks(0)
        assert retry == 310
        assert "private profile data" not in caplog.text
    assert worker._poll_journey_ranks(retry) == retry
    with factory() as db:
        assert not db.get(JourneyRank, "alpha")
    monkeypatch.setattr(worker, "time", SimpleNamespace(monotonic=lambda: retry))
    next_at = worker._poll_journey_ranks(retry)
    assert next_at == retry + 3600
    with factory() as db:
        assert db.get(JourneyRank, "alpha").rank == 1


def test_rank_limits_and_migration_refuses_to_discard_measurements(factory):
    with factory.begin() as db:
        db.add(User(id="player"))
    for rank in (0, 101):
        with pytest.raises(IntegrityError), factory.begin() as db:
            db.add(JourneyRank(user_id="player", rank=rank, observed_at=NOW))
    with factory.begin() as db:
        db.add(JourneyRank(user_id="player", rank=42, observed_at=NOW))
    path = Path(__file__).parents[1] / "alembic/versions/0042_personal_journey.py"
    spec = importlib.util.spec_from_file_location("journey_0042", path)
    migration = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(migration)
    with factory.begin() as db:
        context = MigrationContext.configure(db.connection())
        with Operations.context(context), pytest.raises(RuntimeError, match="journey_ranks"):
            migration.downgrade()
        assert db.get(JourneyRank, "player").rank == 42

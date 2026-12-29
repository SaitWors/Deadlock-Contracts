"""Queue capture, historical replay and cosmetic award ownership against real databases."""
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
import importlib.util
import os
from pathlib import Path
from threading import Barrier
from uuid import uuid4

import pytest
from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import create_engine, event, func, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.schema import CreateSchema, DropSchema

from app.db import Base
from app.journey_backfill import replay
from app.journey_models import (
    JourneyAward, JourneyAwardEvent, JourneyPolicy, JourneyPreference, JourneyQueue, JourneyState,
)
from app.models import ArchiveCard, Match, MatchParticipant, RewardLedgerEntry, SessionToken, User, utcnow
from app.services import journey_engine as engine
from app.services.archive import aware


@pytest.fixture
def factory(tmp_path):
    bind = create_engine(f"sqlite:///{tmp_path / 'journey.db'}")

    @event.listens_for(bind, "connect")
    def _foreign_keys(connection, _):
        connection.execute("PRAGMA foreign_keys=ON")
        # Disposable fixture. Avoid forcing every individual CREATE TABLE to disk.
        connection.execute("PRAGMA synchronous=OFF")

    Base.metadata.create_all(bind)
    try:
        yield sessionmaker(bind, autoflush=False, expire_on_commit=False)
    finally:
        bind.dispose()


def _art(db, *, count=1, name="artist", reviewed_by="mod"):
    creator = User(id=name, display_name="Test artist", xp=837)
    db.add(creator)
    if not db.get(User, reviewed_by):
        db.add(User(id=reviewed_by, display_name="Reviewer"))
    db.flush()
    cards = []
    for index in range(count):
        card = ArchiveCard(hero="abrams", rank="F", title=f"Test {index}", creator_id=creator.id,
                           reviewed_by=reviewed_by, status="PUBLISHED",
                           published_at=utcnow() - timedelta(days=1, minutes=-index))
        db.add(card)
        cards.append(card)
    db.flush()
    return cards


def _count(db, cls):
    return db.scalar(select(func.count()).select_from(cls))


def test_flush_rollback_coalescing_and_login_bootstrap(factory):
    with factory() as db:
        _art(db, count=10)
        assert _count(db, JourneyQueue) == 1
        db.rollback()
        assert _count(db, JourneyQueue) == 0
    with factory.begin() as db:
        user = User()
        db.add(user)
        db.flush()
        db.add(SessionToken(user_id=user.id, token_hash="example", expires_at=utcnow() + timedelta(days=1)))
    with factory.begin() as db:
        assert db.get(JourneyQueue, user.id)
        db.delete(db.get(JourneyQueue, user.id))
    with factory.begin() as db:
        db.get(SessionToken, "example").last_seen_at = utcnow()
    with factory() as db:
        assert not db.get(JourneyQueue, user.id)


def test_snapshot_time_follows_claim_even_when_work_was_pending(factory, monkeypatch):
    with factory.begin() as db:
        card, = _art(db)
        polled = utcnow()
        card.published_at = polled + timedelta(milliseconds=1)
    # A second source update can commit between initiating the poll and
    # claiming a previously queued player's key.
    clock = iter((polled, polled + timedelta(milliseconds=2)))
    monkeypatch.setattr(engine, "utcnow", lambda: next(clock))
    with factory.begin() as db:
        assert engine.process_next(db)
        assert db.get(JourneyAward, ("artist", "published.1"))


def test_exact_threshold_overflow_and_repeated_correction(factory):
    with factory.begin() as db:
        cards = _art(db, count=11)
    assert engine.process_batch(factory) == 1
    with factory.begin() as db:
        assert _count(db, JourneyAward) == _count(db, JourneyAwardEvent) == 3
        assert aware(db.get(JourneyAward, ("artist", "published.5")).earned_at) == cards[4].published_at
        assert db.get(JourneyState, "artist").values["published"] == 11
        engine.enqueue(db, "artist")
        engine.enqueue(db, "artist")
    assert engine.process_batch(factory) == 1
    with factory.begin() as db:
        assert _count(db, JourneyAwardEvent) == 3
        db.get(ArchiveCard, cards[0].id).status = "REJECTED"
    assert engine.process_batch(factory) == 1
    with factory.begin() as db:
        assert _count(db, JourneyAward) == 3
        assert aware(db.get(JourneyAward, ("artist", "published.5")).earned_at) == cards[5].published_at
        assert _count(db, JourneyAwardEvent) == 6
        db.get(ArchiveCard, cards[1].id).status = "REJECTED"
    assert engine.process_batch(factory) == 1
    with factory() as db:
        assert _count(db, JourneyAward) == 2
        assert not db.get(JourneyAward, ("artist", "published.10"))
        assert db.scalar(select(JourneyAwardEvent.achievement_id)
                         .where(JourneyAwardEvent.action == "revoke")) == "published.10"
        assert db.get(User, "artist").xp == 837
        assert _count(db, RewardLedgerEntry) == 0


def test_revised_match_trust_recomputes_all_linked_players_and_records(factory):
    with factory.begin() as db:
        players = [User(account_id=i) for i in (512, 402)]
        end = utcnow() - timedelta(hours=1)
        game = Match(external_match_id=23450123, provider="deadlock_api", settlement_source="DEADLOCK_API",
                     integrity_status="SERVER_VERIFIED", game_match_mode="STANDARD", mode_confidence="HIGH",
                     mode_classifier_version="test", started_at=end - timedelta(minutes=35), ended_at=end)
        db.add_all([*players, game])
        db.flush()
        db.add_all([MatchParticipant(match_id=game.id, account_id=p.account_id, hero_id=1,
                                     assists=20, won=True) for p in players])
    assert engine.process_batch(factory) == 2
    with factory.begin() as db:
        for player in players:
            assert db.get(JourneyAward, (player.id, "best_assists.20"))
            assert db.get(JourneyState, player.id).record_history
        db.get(Match, game.id).integrity_status = "CLIENT_ATTESTED_GEP"
    assert engine.process_batch(factory) == 2
    with factory() as db:
        assert not _count(db, JourneyAward)
        for player in players:
            assert not db.get(JourneyState, player.id).record_history


def test_chapter_requires_all_four_earned_trials_across_policy_changes_and_corrections(factory):
    from test_journey_facts import NOW, add_case, game

    trial, chapter = "hero.65.damage.180000", "hero.65.chapter.4"
    with factory.begin() as db:
        user = User(account_id=83)
        db.add_all([user, JourneyPolicy(achievement_id=trial, enabled=False)])
        db.flush()
        for i in range(3):
            match = game(db, user, i, hero=65, won=True, kills=1, deaths=0, hero_damage=60000)
            add_case(db, user, match)
    with factory.begin() as db:
        engine.reconcile(db, user.id, now=NOW)
        assert not db.get(JourneyAward, (user.id, trial))
        assert not db.get(JourneyAward, (user.id, chapter))
        assert db.get(JourneyState, user.id).values["hero.65.chapter"] == 3
        assert engine.reconcile(db, user.id, now=NOW, dry_run=True)["created"] == 0
        db.get(JourneyPolicy, trial).enabled = True
    with factory.begin() as db:
        assert engine.reconcile(db, user.id, now=NOW, dry_run=True)["created"] == 2
        assert engine.reconcile(db, user.id, now=NOW)["created"] == 2
        assert db.get(JourneyState, user.id).values["hero.65.chapter"] == 4
        db.get(JourneyPolicy, trial).enabled = False
    with factory.begin() as db:
        # Pausing new grants leaves previously verified trials intact.
        assert engine.reconcile(db, user.id, now=NOW)["revoked"] == 0
        assert db.get(JourneyAward, (user.id, chapter))
        db.scalar(select(MatchParticipant).filter_by(match_id=match.id)).hero_damage -= 1
    with factory.begin() as db:
        engine.reconcile(db, user.id, now=NOW)
        assert not db.get(JourneyAward, (user.id, trial))
        assert not db.get(JourneyAward, (user.id, chapter))
        assert db.get(JourneyState, user.id).values["hero.65.chapter"] == 3


def test_policy_reenable_and_account_deletion_cleanup(factory):
    with factory.begin() as db:
        _art(db)
        db.add(JourneyPolicy(achievement_id="published.1", enabled=False))
        db.add(JourneyPreference(user_id="artist", goals=[{"metric": "cards", "target": 20}]))
    assert engine.process_batch(factory) == 1
    with factory.begin() as db:
        assert _count(db, JourneyAward) == 0
        assert not db.get(JourneyPreference, "artist").publish
        db.get(JourneyPolicy, "published.1").enabled = True
        engine.enqueue(db, "artist")
    assert engine.process_batch(factory) == 1
    with factory.begin() as db:
        assert _count(db, JourneyAward) == 1
        engine.enqueue(db, "artist")
        db.delete(db.get(User, "artist"))
    with factory() as db:
        for cls in (JourneyState, JourneyAward, JourneyAwardEvent, JourneyPreference, JourneyQueue):
            assert not _count(db, cls)


def test_failure_rolls_back_partial_grants_and_schedules_safe_retry(factory, monkeypatch):
    with factory.begin() as db:
        _art(db)

    def fail(db, user_id, **kwargs):
        db.add(JourneyAward(user_id=user_id, achievement_id="published.1", earned_at=utcnow()))
        db.flush()
        raise RuntimeError("sensitive exception text")

    with monkeypatch.context() as patch:
        patch.setattr(engine, "reconcile", fail)
        assert engine.process_batch(factory) == 1
    with factory.begin() as db:
        assert not _count(db, JourneyAward)
        pending = db.get(JourneyQueue, "artist")
        assert pending.last_error == "RuntimeError" and pending.attempts == 1
        assert not engine.process_next(db, now=aware(pending.available_at) - timedelta(seconds=1))
        assert engine.process_next(db, now=aware(pending.available_at))
    with factory() as db:
        assert _count(db, JourneyAward) == 1 and not _count(db, JourneyQueue)


def test_backfill_preview_continue_and_idempotence(factory):
    with factory.begin() as db:
        for name in ("a", "b", "c"):
            _art(db, name=name)
    cursor, preview = replay(factory, limit=3, batch_size=1, pause_ms=0)
    assert cursor == "c" and preview["created"] == 3
    with factory() as db:
        assert _count(db, JourneyQueue) == 3
        for cls in (JourneyState, JourneyAward, JourneyAwardEvent):
            assert not _count(db, cls)
    cursor, result = replay(factory, limit=2, apply=True)
    assert cursor == "b" and result["created"] == 2
    _, rest = replay(factory, after=cursor, limit=1, apply=True)
    assert rest["created"] == 1
    assert replay(factory, apply=True)[1]["created"] == 0
    assert engine.process_batch(factory) == 3
    with factory() as db:
        assert _count(db, JourneyAward) == _count(db, JourneyAwardEvent) == 3
        assert _count(db, RewardLedgerEntry) == 0
    with pytest.raises(ValueError):
        replay(factory, batch_size=0)


def test_record_history_keeps_improvements_and_drops_invalidated_series():
    state = JourneyState(user_id="history", record_history=[], summary={})
    now = utcnow()

    def refresh(step, value):
        data = {"records": [{"id": "day_cards", "value": value, "at": (now + timedelta(hours=step)).isoformat()}]}
        state.record_history = engine._records(state, data)
        state.summary = data

    refresh(0, 3)
    refresh(1, 5)
    refresh(1, 5)
    assert [r["value"] for r in state.record_history] == [5, 3]
    refresh(2, 4)
    assert [r["value"] for r in state.record_history] == [4]
    for n in range(5, 111):
        refresh(n, n)
    assert len(state.record_history) == 100
    assert state.record_history[0]["value"] == 110
    assert engine._records(state, {"records": []}) == []


def test_migration_preserves_existing_players_and_protects_preferences():
    source = Path(__file__).parents[1] / "alembic/versions/0042_personal_journey.py"
    spec = importlib.util.spec_from_file_location("journey_0042", source)
    migration = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(migration)
    bind = create_engine("sqlite://")
    Base.metadata.create_all(bind, tables=[t for t in Base.metadata.sorted_tables if not t.name.startswith("journey_")])
    with bind.begin() as connection:
        connection.execute(User.__table__.insert().values(id="p", xp=996))
        context = MigrationContext.configure(connection)
        with Operations.context(context):
            migration.upgrade()
            assert compare_metadata(context, Base.metadata) == []
            assert not connection.scalar(select(func.count()).select_from(JourneyQueue))
            migration.downgrade()
            migration.upgrade()
            assert connection.scalar(select(User.xp)) == 996
            connection.execute(JourneyPreference.__table__.insert().values(user_id="p"))
            with pytest.raises(RuntimeError, match="journey_preferences"):
                migration.downgrade()
    bind.dispose()


@pytest.fixture
def pg():
    url = os.environ.get("JOURNEY_TEST_DATABASE_URL")
    if not url:
        pytest.skip("Set JOURNEY_TEST_DATABASE_URL for isolated PostgreSQL concurrency")
    schema = f"journey_{uuid4().hex}"
    bind = create_engine(url, execution_options={"schema_translate_map": {None: schema}})
    assert bind.dialect.name == "postgresql"
    with bind.begin() as connection:
        connection.execute(CreateSchema(schema))
        Base.metadata.create_all(connection)
    try:
        yield sessionmaker(bind, autoflush=False, expire_on_commit=False)
    finally:
        with bind.begin() as connection:
            connection.execute(DropSchema(schema, cascade=True))
        bind.dispose()


@pytest.mark.parametrize("backend", ["factory", "pg"], ids=["sqlite", "postgres"])
def test_parallel_claims_grant_once(request, backend):
    factory = request.getfixturevalue(backend)
    with factory.begin() as db:
        _art(db, count=5)
    barrier = Barrier(2, timeout=10)

    def claim(_):
        with factory.begin() as db:
            barrier.wait()
            return engine.process_next(db)

    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sorted(pool.map(claim, range(2))) == [False, True]
    with factory() as db:
        assert _count(db, JourneyAwardEvent) == _count(db, JourneyAward) == 2
        assert not _count(db, JourneyQueue)


def test_postgres_uncommitted_correction_cannot_be_lost(pg):
    with pg.begin() as db:
        card, = _art(db)
    # A worker must skip an older pending key while the writer is modifying
    # the underlying data. It should see the corrected facts after COMMIT.
    with pg.begin() as writer:
        writer.get(ArchiveCard, card.id).status = "REJECTED"
        writer.flush()
        with pg.begin() as worker:
            assert not engine.process_next(worker)
    assert engine.process_batch(pg) == 1
    with pg() as db:
        assert not _count(db, JourneyAward)
        assert _count(db, JourneyState) == 1

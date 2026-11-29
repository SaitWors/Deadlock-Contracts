"""Real concurrent API-side transactions, isolated from other CI fixtures."""
import os
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from threading import Barrier
from uuid import uuid4

import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.schema import CreateSchema, DropSchema

from app.db import Base
from app.models import ArchiveCard, ArchiveItem, ArchiveLedger, ArchiveOperation, ArchivePack, ArchivePackVersion, User
from app.services import archive_packs as packs, soul_case_rewards as rewards, soul_extraction, souls
from app.souls import Purchase, Selection
from app.soul_models import SoulEconomyState, SoulLedgerEntry
from test_souls import _confirmed_case


@pytest.fixture
def pg():
    url = os.environ.get("SOULS_TEST_DATABASE_URL")
    if not url:
        pytest.skip("SOULS_TEST_DATABASE_URL is required for PostgreSQL concurrency")
    schema = f"souls_{uuid4().hex}"
    engine = create_engine(url, execution_options={"schema_translate_map": {None: schema}})
    assert engine.dialect.name == "postgresql"
    with engine.begin() as connection:
        connection.execute(CreateSchema(schema))
        Base.metadata.create_all(connection)
    factory = sessionmaker(engine, autoflush=False, expire_on_commit=False)
    try:
        yield factory
    finally:
        with engine.begin() as connection:
            connection.execute(DropSchema(schema, cascade=True))
        engine.dispose()


def _player(db, *, envelopes=True):
    db.add(SoulEconomyState(id=1, extraction_enabled=True, envelopes_enabled=envelopes))
    user = User(display_name="Local integration fixture")
    pack = ArchivePack(active=True, starter=True)
    card = ArchiveCard(hero="abrams", rank="SSS", title="Local fixture", status="PUBLISHED",
                       image_data=b"local fixture", image_digest="fixture")
    db.add_all([user, card, pack])
    db.flush()
    db.add(ArchivePackVersion(pack_id=pack.id, revision=1, config={
        "title": "Local integration fixture", "draws": 5, "price": 1, "description": "",
        "entries": [{"card_id": card.id, "rank": card.rank, "weight": 1}],
    }))
    db.commit()
    return user.id, card.id


def _race(factory, *actions):
    gate = Barrier(len(actions))

    def run(action):
        with factory() as db:
            gate.wait(timeout=10)
            try:
                return (200, action(db))
            except HTTPException as error:
                db.rollback()
                return (error.status_code, error.detail)

    with ThreadPoolExecutor(max_workers=len(actions)) as pool:
        return list(pool.map(run, actions))


def test_extraction_purchase_and_free_claim_serialize(pg):
    with pg() as db:
        user, card = _player(db)
        first = packs.claim_daily_pack(db, user, uuid4())
        selection = Selection(design_id=card, include_rare=True).selection()
        quote = soul_extraction.preview(db, user, selection)["quote"]

    extraction_key = uuid4()
    results = _race(pg, *[lambda db: soul_extraction.confirm(db, user, extraction_key, selection, quote)] * 2)
    assert results[0] == results[1]
    assert results[0][1]["delta"] == 1000

    with pg() as db:
        offer = souls.envelope_status(db, user)
        request = Purchase(request_key=uuid4(), expected_price=offer["price"],
                           policy_revision=offer["policy_revision"], pack_version=offer["pack_version"],
                           claim_day=offer["claim_day"])
    other = request.model_copy(update={"request_key": uuid4()})
    results = _race(pg, lambda db: souls.purchase(db, user, request),
                    lambda db: souls.purchase(db, user, other), lambda db: packs.claim_daily_pack(db, user, uuid4()))
    assert sorted(status for status, _ in results) == [200, 200, 409]
    assert next(body for status, body in results if status == 409) == "SOUL_DAILY_LIMIT"
    assert results[2] == (200, first)
    paid = next(body for status, body in results if status == 200 and body["kind"] == "SOULS_PACK")
    with pg() as db:
        assert souls.net_balance(db, user) == 800
        assert db.scalar(select(func.count()).select_from(ArchiveLedger)) == 0
        assert db.scalar(select(func.count()).select_from(ArchiveOperation).where(
            ArchiveOperation.kind == "SOULS_PACK")) == 1
        assert db.scalar(select(func.count()).select_from(ArchiveItem).where(ArchiveItem.state == "OWNED")) == 6
        quote = soul_extraction.preview(db, user, selection)["quote"]

    results = _race(pg, *[lambda db: soul_extraction.confirm(db, user, uuid4(), selection, quote)] * 2)
    assert sorted(status for status, _ in results) == [200, 409]
    with pg() as db:
        assert db.scalar(select(func.count()).select_from(ArchiveItem).where(ArchiveItem.state == "OWNED")) == 1
        prior = request if str(request.request_key) == db.get(ArchiveOperation, paid["id"]).request_key else other
        assert souls.purchase(db, user, prior) == paid


def test_parallel_case_workers_grant_one_reward_for_all_modes(pg):
    confirmed = datetime(2026, 11, 29, 18, tzinfo=timezone.utc)
    with pg() as db:
        user, _ = _player(db)
        policy = souls.state(db)
        policy.rewards_enabled = True
        policy.rewards_active_since = confirmed - timedelta(days=1)
        db.commit()
    first, _ = _confirmed_case(pg, user, confirmed)
    last, _ = _confirmed_case(pg, user, confirmed + timedelta(minutes=2), mode="STREET_BRAWL")

    def grant(db, board_id):
        rewards.deliver(db, {"board_id": board_id, "confirmed_at": (confirmed + timedelta(
            minutes=0 if board_id == first else 2)).isoformat()})
        db.commit()

    assert _race(pg, lambda db: grant(db, last), lambda db: grant(db, first),
                 lambda db: grant(db, first)) == [(200, None)] * 3
    with pg() as db:
        row = db.scalars(select(SoulLedgerEntry)).one()
        assert (row.source_id, row.delta, row.reward_day) == (first, 15, confirmed.date())

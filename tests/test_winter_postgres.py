from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from threading import Barrier

from sqlalchemy import func, select

from app.models import ArchiveCard, ArchiveOperation, ArchivePack, ArchivePackVersion, User, utcnow
from app.pack_models import ArchivePackGift
from app.services import winter
from app.winter import WinterSettings
from app.winter_models import WINTER_PACK_KIND, WINTER_SEASON, WinterContribution
from test_souls_postgres import pg  # noqa: F401
from test_winter_ritual import _settings, _verified


def test_parallel_workers_and_claims_preserve_one_credit_and_one_reward(pg):
    start = utcnow()
    played = start + timedelta(minutes=10)
    confirmed = start + timedelta(minutes=20)
    with pg() as db:
        players = [User(display_name="First player"), User(display_name="Second player")]
        card = ArchiveCard(hero="abrams", rank="F", title="Season design", season=WINTER_SEASON,
                           image_digest="fixture", image_data=b"fixture", status="PUBLISHED")
        pack = ArchivePack(season=WINTER_SEASON, active=True)
        db.add_all([*players, card, pack])
        db.flush()
        users = [user.id for user in players]
        db.add(ArchivePackVersion(pack_id=pack.id, revision=1, config={
            "kind": WINTER_PACK_KIND, "title": "Community gift", "price": 0, "draws": 1,
            "description": "", "entries": [{"card_id": card.id, "rank": card.rank, "weight": 1}],
        }))
        db.flush()
        winter.configure(db, users[0], WinterSettings.model_validate(_settings(start, pack.id)), now=start)
        for user in users:
            _verified(db, user, 0, played, confirmed)
        db.commit()

    ready = Barrier(2, timeout=10)

    def settle(_):
        with pg() as db:
            ready.wait()
            winter.reconcile(db, now=confirmed)

    with ThreadPoolExecutor(max_workers=2) as pool:
        list(pool.map(settle, range(2)))

    ready.reset()

    def claim(_):
        with pg() as db:
            ready.wait()
            return winter.claim(db, users[0], 1, now=confirmed)["id"]

    with ThreadPoolExecutor(max_workers=2) as pool:
        ids = list(pool.map(claim, range(2)))

    assert ids[0] == ids[1]
    with pg() as db:
        assert db.scalar(select(func.count()).select_from(WinterContribution)) == 2
        assert db.scalar(select(func.count()).select_from(ArchiveOperation)) == 1
        assert db.get(ArchivePackGift, ids[0]).remaining == 1

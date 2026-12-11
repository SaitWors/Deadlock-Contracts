from dataclasses import replace
from datetime import timedelta
from uuid import uuid4

from sqlalchemy import func, select

from app import main as main_module
from app.models import ArchiveItem, Match, RewardLedgerEntry, User, utcnow
from app.services import winter
from app.winter_models import WINTER_PACK_KIND, WINTER_SEASON, WinterContribution
from test_archive import action, create, decide, design
from test_archive_packs import owner, published  # noqa: F401
from test_bureau_operations import elevate, verified
from test_player_community import community  # noqa: F401


def _publish_winter(client):
    card = create(client, season=WINTER_SEASON)
    pending = action(client, card, "submit")
    assert pending.status_code == 200, pending.text
    result = decide(client, pending.json()["card"], "PUBLISH")
    assert result.status_code == 200, result.text
    return result.json()["card"]


def _pack(client, card_id, seasonal=True, title="Season gift"):
    return client.post("/api/owner/archive/packs", json={
        "kind": WINTER_PACK_KIND if seasonal else "LEGACY",
        "title": title, "description": "Fixture", "price": 0 if seasonal else 5, "draws": 1,
        "active": True, "starter": False, "entries": [{"card_id": card_id, "weight": 1}],
    })


def _settings(now, pack_id, **changes):
    return {
        "revision": 0, "theme_enabled": True, "tree_enabled": True,
        "starts_at": (now - timedelta(days=1)).isoformat(),
        "ends_at": (now + timedelta(hours=2)).isoformat(),
        "claims_end_at": (now + timedelta(days=7)).isoformat(),
        "thresholds": list(range(1, 8)), "minimum_contribution": 1,
        "reward_stages": [1, 2], "pack_id": pack_id, **changes,
    }


def _verified(db, user, index, played, confirmed, **kwargs):
    option = verified(db, user, index=index, ended=played, signed=played - timedelta(minutes=10, seconds=30), **kwargs)
    option.settled_at = confirmed
    db.flush()
    receipt = db.scalar(select(RewardLedgerEntry).where(RewardLedgerEntry.source_id == option.id))
    if receipt:
        receipt.created_at = confirmed
    return option


def test_season_authoring_requires_the_designated_owner_and_totp(community, owner, monkeypatch):
    factory, player = community
    owner_id, author = owner
    second_id, second = player("Other elevated owner")
    admin_id, admin = player("Admin")
    _, regular = player()
    with factory() as db:
        steam = str(db.get(User, owner_id).steam_id64)
        second_steam = "76561198000000035"
        db.get(User, second_id).steam_id64 = int(second_steam)
        db.commit()
    monkeypatch.setattr(main_module, "settings", replace(
        main_module.settings, admin_steam_ids=(steam, second_steam), reward_owner_steam_id=steam,
    ))
    elevate(factory, second_id, second, role="PLAYER")
    elevate(factory, admin_id, admin, role="ADMIN")
    elevate(factory, owner_id, author, role="PLAYER", elevated=False)
    for client in (second, regular, admin, author):
        assert client.get("/api/owner/winter").status_code == 403
        assert client.post("/api/archive/cards", json=design(season=WINTER_SEASON)).status_code == 403
    elevate(factory, owner_id, author, role="PLAYER")
    assert author.get("/api/owner/winter").json()["total"] == 0
    assert author.get("/api/public/winter").json()["theme_enabled"] is False
    assert regular.get("/api/archive/catalog?winter=true").json()["total"] == 0
    assert author.get("/api/archive/meta").json()["can_manage_winter"]
    assert not second.get("/api/archive/meta").json()["can_manage_winter"]
    draft = create(author, season=WINTER_SEASON)
    pending = action(author, draft, "submit").json()["card"]
    assert decide(admin, pending, "PUBLISH").status_code == 403
    winter_card = decide(author, pending, "PUBLISH").json()["card"]
    assert _pack(second, winter_card["id"]).status_code == 403
    assert _pack(author, winter_card["id"], seasonal=False).status_code == 422
    assert _pack(author, published(factory)).status_code == 422
    assert _pack(author, winter_card["id"]).status_code == 200


def test_late_confirmations_and_pinned_gift_remain_available_after_the_season(community, owner, monkeypatch):
    factory, player = community
    _, author = owner
    user_id, client = player()
    second_id, second = player()
    _, outsider = player()
    start = utcnow()
    clock = start
    monkeypatch.setattr(winter, "utcnow", lambda: clock)
    winter_card = _publish_winter(author)
    pack = _pack(author, winter_card["id"]).json()["pack"]
    regular_card = published(factory)
    regular = _pack(author, regular_card, seasonal=False, title="Ordinary gift").json()["pack"]
    payload = _settings(start, pack["id"])
    response = author.put("/api/owner/winter", json=payload)
    assert response.status_code == 200, response.text
    assert author.put("/api/owner/winter", json=payload).status_code == 409
    assert client.get("/api/public/winter").json()["theme_enabled"]
    assert client.get("/api/archive/daily-pack").json()["pack"]["id"] == regular["id"]
    assert client.get(f"/api/archive/packs/{pack['id']}").status_code == 404
    assert client.get("/api/archive/catalog?winter=true").json()["total"] == 1

    clock = start + timedelta(hours=3)
    with factory() as db:
        _verified(db, user_id, 0, start + timedelta(hours=1), clock)
        _verified(db, second_id, 0, start + timedelta(hours=1), clock)
        _verified(db, user_id, 1, start - timedelta(seconds=1), clock)
        _verified(db, user_id, 2, start + timedelta(hours=2), clock)
        _verified(db, user_id, 3, start + timedelta(hours=1), clock, gep=True)
        _verified(db, user_id, 4, start + timedelta(hours=1), clock, reward=False)
        fixture = _verified(db, user_id, 5, start + timedelta(hours=1), clock)
        db.get(Match, fixture.bound_match_id).provider = "mock"
        db.commit()
    for _ in range(2):
        with factory() as db:
            winter.reconcile(db)
    with factory() as db:
        assert db.scalar(select(func.count()).select_from(WinterContribution)) == 2

    expired_theme = client.get("/api/public/winter?details=true").json()
    assert expired_theme["event"]["state"] == "claims"
    assert expired_theme["theme_enabled"] is False
    assert expired_theme["event"]["total"] == 2
    assert expired_theme["event"]["personal"] == 1
    assert expired_theme["event"]["participants"] == 2
    assert expired_theme["event"]["pack"]["entries"][0]["id"] == winter_card["id"]
    assert all(stage["claimable"] for stage in expired_theme["event"]["stages"][:2])
    assert outsider.post("/api/winter/rewards/1/claim").status_code == 409
    first = client.post("/api/winter/rewards/1/claim")
    assert first.status_code == 200, first.text
    assert client.post("/api/winter/rewards/1/claim").json()["id"] == first.json()["id"]
    assert len(client.get("/api/archive/gift-packs").json()["items"]) == 1

    assert author.post(f"/api/owner/archive/packs/{pack['id']}/pause", json={"revision": 1}).status_code == 200
    assert decide(author, winter_card, "ARCHIVE").status_code == 409
    clock = start + timedelta(days=8)
    assert client.get("/api/public/winter").json()["event"] is None
    assert client.post("/api/winter/rewards/2/claim").status_code == 409
    assert client.post("/api/winter/rewards/1/claim").json()["id"] == first.json()["id"]
    gift = client.get("/api/archive/gift-packs").json()["items"][0]
    assert gift["active"] and gift["kind"] == WINTER_PACK_KIND
    url = f"/api/archive/gift-packs/{gift['id']}/open"
    body = {"remaining": 1, "request_key": str(uuid4())}
    assert second.post(url, json=body).status_code == 404
    opened = client.post(url, json=body)
    assert opened.status_code == 200, opened.text
    assert opened.json()["pack"]["kind"] == WINTER_PACK_KIND
    assert opened.json()["pack"]["revision"] == 1
    assert opened.json()["items"][0]["card"]["id"] == winter_card["id"]
    assert client.post(url, json=body).json()["id"] == opened.json()["id"]
    assert client.get("/api/archive/inventory?winter=true").json()["total"] == 1
    with factory() as db:
        assert db.scalar(select(func.count()).select_from(ArchiveItem)) == 1


def test_pausing_tree_excludes_play_during_the_pause_but_preserves_open_windows(community, owner, monkeypatch):
    factory, player = community
    _, author = owner
    user, client = player()
    start = utcnow()
    clock = start
    monkeypatch.setattr(winter, "utcnow", lambda: clock)
    payload = _settings(start, None, reward_stages=[])
    assert author.put("/api/owner/winter", json=payload).status_code == 200
    clock = start + timedelta(minutes=20)
    paused = {**payload, "revision": 1, "tree_enabled": False}
    assert author.put("/api/owner/winter", json=paused).status_code == 200
    assert client.get("/api/public/winter").json()["event"]["state"] == "paused"
    clock = start + timedelta(minutes=40)
    resumed = {**payload, "revision": 2}
    assert author.put("/api/owner/winter", json=resumed).status_code == 200
    assert author.put("/api/owner/winter", json={**payload, "revision": 3,
                                                "thresholds": list(range(2, 9))}).status_code == 409
    clock = start + timedelta(hours=1)
    with factory() as db:
        for i, minute in enumerate((10, 30, 50)):
            _verified(db, user, i, start + timedelta(minutes=minute), clock)
        db.commit()
    with factory() as db:
        winter.reconcile(db)
    assert client.get("/api/public/winter").json()["event"]["total"] == 2

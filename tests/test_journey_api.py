from datetime import timedelta
from http.cookies import SimpleCookie
from uuid import uuid4

import pytest
from fastapi import Response
from fastapi.testclient import TestClient
from sqlalchemy import event, select

from app.db import SessionLocal, engine
from app.journey_models import JourneyAward, JourneyPolicy, JourneyQueue, JourneyRank, JourneyState
from app.main import app, _require_owner
from app.models import AuditLog, PublicProfile, User, utcnow
from app.services.auth import COOKIE_NAME, create_session
from app.services.journey_catalog import DEFINITIONS
from app.services.journey_engine import process_next
from app.services.journey_view import CATALOGUE, LEGACY, PERMANENT, Journey
from test_journey_engine import factory  # noqa: F401


@pytest.fixture
def player():
    with TestClient(app) as client:
        with SessionLocal() as db:
            user = User(display_name="Investigator", xp=90000)
            db.add(user)
            db.commit()
            response = Response()
            create_session(db, user, response)
            db.commit()
            client.cookies.set(COOKIE_NAME, SimpleCookie(response.headers["set-cookie"])[COOKIE_NAME].value)
            headers = {"X-CSRF-Token": client.get("/api/me").json()["csrf_token"]}
            yield client, headers, user
        with SessionLocal.begin() as db:
            db.delete(db.get(User, user.id))


def test_empty_queued_rebuild_keeps_account_xp_out_of_verified_awards(player):
    client, headers, user = player
    before = client.get("/api/journey")
    assert before.status_code == 200 and before.headers["cache-control"] == "private, no-store"
    assert before.json()["status"] == "pending"
    assert client.post("/api/journey/refresh", headers=headers).status_code == 202
    with SessionLocal.begin() as db:
        assert process_next(db, user_id=user.id)
    data = client.get("/api/journey").json()
    assert data["status"] == "ready"
    assert data["earned"] == 0 and data["progression"]["total_xp"] == 90000
    assert data["metrics"]["xp"] == 0 and data["metrics"]["level"] == 1
    assert len(data["heroes"]) == 44 and all(h["level"] == 1 for h in data["heroes"])
    assert data["track"] and not any(i["earned"] for i in data["track"])
    assert client.post("/api/journey/refresh", headers=headers).status_code == 429
    assert not any(i["secret"] or i["archived"] or not i["enabled"] for i in data["nearest"])


def test_pagination_discovery_secret_censorship_and_bounded_sql(player):
    client, headers, user = player
    url = "/api/journey/achievements"
    queries = []
    def record(*args):
        queries.append(args[2])
    event.listen(engine, "before_cursor_execute", record)
    try:
        page = client.get(url + "?page=1&limit=60").json()
    finally:
        event.remove(engine, "before_cursor_execute", record)
    assert len(LEGACY) == 12 and len(DEFINITIONS) >= 44 * 20
    assert page["total"] == len(CATALOGUE) and len(page["items"]) == 60
    assert len(queries) <= 16, queries
    assert not any("INSERT INTO journey" in q for q in queries)
    page2 = client.get(url + "?page=2&limit=60").json()
    assert not {i["id"] for i in page["items"]}.intersection(i["id"] for i in page2["items"])
    assert client.get(url + "?limit=1000").status_code == 422
    assert client.get(url + "?hero_id=7").json()["total"] == 20
    assert client.get(url + "?q=Wraith").json()["total"] == 20
    secret = next(i for i in DEFINITIONS.values() if i.secret)
    locked = client.get(url + "?status=secret").json()
    assert locked["total"] and all(i["id"].startswith("sealed-") and i["source"] == "" for i in locked["items"])
    assert client.get(url, params={"q": secret.title["ru"], "status": "secret"}).json()["total"] == 0
    assert client.patch("/api/journey", headers=headers, json={"favorites": [secret.id]}).status_code == 422
    assert client.get(url + "?status=unavailable").json()["total"] >= 3
    assert not any(i["percent"] is not None for i in page["items"])
    with SessionLocal.begin() as db:
        db.add(JourneyAward(user_id=user.id, achievement_id=secret.id, earned_at=utcnow()))
    revealed = client.get(url + "?status=secret").json()
    assert next(i for i in revealed["items"] if i["id"] == secret.id)["description"] == secret.description


def test_private_goals_dont_mint_xp_and_cannot_forge_rewards(player):
    client, headers, user = player
    url = "/api/journey"
    assert client.patch(url, json={"publish": True}).status_code == 403
    assert client.post(url + "/refresh").status_code == 403
    assert client.get("/api/owner/journey").status_code == 403
    assert client.post("/api/owner/journey/recalculate/" + user.id, headers=headers).status_code == 403
    goal = {"metric": "hero.7.level", "target": 8}
    for invalid in [{"goals": [{**goal, "current": 8}]}, {"goals": [goal, goal]},
                    {"goals": [{**goal, "target": 11}]}, {"goals": [{"metric": "fake", "target": 2}]},
                    {"showcase": ["first_case"]}, {"frame_id": "level.5"}, {"title_id": "unknown"},
                    {"publish": "false"}, {"user_id": "another"}, {"favorites": ["first_case"] * 2}]:
        assert client.patch(url, json=invalid, headers=headers).status_code == 422
    for target in [8, 9]:
        result = client.patch(url, headers=headers, json={"goals": [{**goal, "target": target}],
                                                        "favorites": ["first_case"]}).json()
        assert result["goals"][0]["target"] == target
        assert result["favorites"] == ["first_case"]
    assert client.patch(url, headers=headers, json={"goals": []}).json()["goals"] == []
    with SessionLocal() as db:
        assert db.get(User, user.id).xp == user.xp
        assert not db.scalar(select(JourneyAward).filter_by(user_id=user.id))
    client.cookies.clear()
    assert client.get(url).status_code == 401
    assert client.get(url + "/achievements").status_code == 401


def test_cosmetics_are_opt_in_and_disappear_after_correction(player):
    client, headers, user = player
    slug = "test-" + uuid4().hex[:12]
    key = "hero.7.level.10"
    with SessionLocal.begin() as db:
        db.add(PublicProfile(user_id=user.id, slug=slug, is_public=True, show_stats=True,
                             show_achievements=True, show_showcase=True))
        db.add(JourneyAward(user_id=user.id, achievement_id=key, earned_at=utcnow()))
    url = "/api/public/profiles/" + slug
    def public():
        return client.get(url).json()["profile"]["journey"]
    selection = {"title_id": key, "frame_id": key, "background_id": key, "showcase": [key]}
    assert client.patch("/api/journey", headers=headers, json=selection).status_code == 200
    assert not public()
    assert client.patch("/api/journey", headers=headers, json={"publish": True}).status_code == 200
    visible = public()
    assert visible["medals"][0]["id"] == visible["frame"]["id"] == visible["title"]["id"] == key
    assert set(visible["medals"][0]) == {"id", "title", "rarity", "hero_id", "icon"}
    for flag in ("show_stats", "show_achievements", "show_showcase"):
        with SessionLocal.begin() as db:
            profile = db.scalar(select(PublicProfile).filter_by(user_id=user.id))
            setattr(profile, flag, False)
        assert public() is None
        with SessionLocal.begin() as db:
            setattr(db.scalar(select(PublicProfile).filter_by(user_id=user.id)), flag, True)
    with SessionLocal.begin() as db:
        db.delete(db.get(JourneyAward, (user.id, key)))
    assert not public()["medals"] and public()["title"] is None
    private = client.get("/api/journey").json()
    assert private["showcase"] == [] and not private["frame_id"]


def test_owner_policy_audits_changes_and_refuses_stale_updates(player):
    client, headers, user = player
    base = "/api/owner/journey"
    key = "hero.7.level.10"
    body = {"enabled": False, "reward_enabled": False, "reason": "Correction pending", "expected_updated_at": None}
    assert client.patch(base + "/" + key, headers=headers, json=body).status_code == 403
    app.dependency_overrides[_require_owner] = lambda: user
    try:
        assert client.get(base).json()["total"] == len(CATALOGUE)
        assert client.patch(base + "/" + key, json=body).status_code == 403
        assert client.patch(base + "/" + key, headers=headers, json=body).status_code == 200
        assert client.patch(base + "/" + key, headers=headers, json=body).status_code == 409
        assert client.patch(base + "/first_blood.1", headers=headers, json=body).status_code == 422
        assert client.post(base + "/recalculate/" + user.id, headers=headers).status_code == 202
        with SessionLocal() as db:
            assert db.get(JourneyQueue, user.id)
            assert db.scalar(select(AuditLog).filter_by(user_id=user.id, action="journey.policy")).data["reason"] == body["reason"]
            assert db.scalar(select(AuditLog).filter_by(user_id=user.id, action="journey.recalculate"))
    finally:
        app.dependency_overrides.pop(_require_owner)
        with SessionLocal.begin() as db:
            policy = db.get(JourneyPolicy, key)
            if policy:
                db.delete(policy)


def test_goal_and_catalogue_share_the_available_permanent_count(player):
    client, headers, user = player
    trial = "hero.65.damage.180000"
    chapter = "hero.65.chapter.4"
    with SessionLocal.begin() as db:
        db.add(JourneyState(user_id=user.id, values={"slots": 220, "hero.65.chapter": 3},
                            summary={"heroes": [{"hero_id": 65, "available_card_ranks": 1,
                                                "any_card_available": True, "points": 5}],
                                     "archive_limits": {"slots": 221, "sets": 1, "card_heroes": 25}}))
        db.add(JourneyPolicy(achievement_id=trial, enabled=False))
    try:
        unavailable = {trial, chapter, "hero.65.ranks.5", "hero.65.ranks.9", "slots.377", "slots.396",
                       "sets.5", "sets.10", "sets.20", "card_heroes.44"}
        overview = client.get("/api/journey").json()
        assert overview["total"] == len(PERMANENT - unavailable)
        assert not unavailable.intersection(i["id"] for i in overview["nearest"])
        rows = client.get("/api/journey/achievements?status=unavailable&limit=60").json()
        assert unavailable == {r["id"] for r in rows["items"] if r["id"] in PERMANENT}
        for extra, code in ((1, 422), (0, 200)):
            goal = {"metric": "achievements", "target": overview["total"] + extra}
            assert client.patch("/api/journey", headers=headers, json={"goals": [goal]}).status_code == code
        with SessionLocal.begin() as db:
            db.add(JourneyAward(user_id=user.id, achievement_id=trial, earned_at=utcnow()))
        assert client.get("/api/journey").json()["total"] == overview["total"] + 1
    finally:
        with SessionLocal.begin() as db:
            db.delete(db.get(JourneyPolicy, trial))


def test_private_rank_goal_needs_an_observation_and_smaller_places_are_better(player):
    client, headers, user = player
    url = "/api/journey"
    def pin(target):
        return client.patch(url, headers=headers, json={"goals": [{"metric": "rank", "target": target}]})
    assert pin(101).status_code == 422
    assert pin(10).json()["completed_goals"] == 0
    at = utcnow()
    with SessionLocal.begin() as db:
        db.add(JourneyRank(user_id=user.id, rank=10, observed_at=at))
    for target, complete in ((9, False), (10, True), (11, True)):
        summary = pin(target).json()
        assert summary["goals"] == [{"metric": "rank", "current": 10, "target": target, "complete": complete}]
        assert summary["completed_goals"] == int(complete)
        rank = next(r for r in summary["records"] if r["id"] == "rank")
        assert rank["value"] == 10 and rank["at"] == at.isoformat()


def test_rarity_requires_a_sufficient_cohort_and_no_recent_pause(factory):
    key = "completed.25"
    with factory.begin() as db:
        players = [User(steam_id64=76561198000000000 + i) for i in range(100)]
        db.add_all(players)
        db.flush()
        db.add_all(JourneyState(user_id=p.id, values={"completed": 25 if n < 5 else 1})
                   for n, p in enumerate(players))
        db.add_all(JourneyAward(user_id=p.id, achievement_id=key, earned_at=utcnow()) for p in players[:5])
        db.flush()

        def rate():
            page = Journey(db, players[0]).page(category="contracts", q="Trusted Agent", hero_id=None,
                                               rarity="", status="", sort="series", page=1, limit=24)
            return next(i["percent"] for i in page["items"] if i["id"] == key)

        assert rate() == 5
        pending = JourneyQueue(user_id=players[-1].id)
        db.add(pending)
        db.flush()
        assert rate() is None
        db.delete(pending)
        policy = JourneyPolicy(achievement_id=key, enabled=True)
        db.add(policy)
        db.flush()
        assert rate() is None
        policy.updated_at = utcnow() - timedelta(days=31)
        db.flush()
        assert rate() == 5


def test_sample_size_below_threshold_uses_design_rarity(player):
    client, _, user = player
    with SessionLocal.begin() as db:
        db.add(JourneyState(user_id=user.id, values={"completed": 125}, summary={},
                            updated_at=utcnow() - timedelta(days=31)))
    rows = client.get("/api/journey/achievements?category=contracts&sort=rarity").json()["items"]
    assert all(i["percent"] is None for i in rows)
    assert rows[0]["rarity"] in ("legendary", "mythic")

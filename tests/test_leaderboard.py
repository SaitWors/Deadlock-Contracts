from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

import test_player_community
from fastapi.testclient import TestClient
from sqlalchemy import event, select

from app.db import SessionLocal
from app.journey_models import (
    JourneyAward,
    JourneyPolicy,
    JourneyPreference,
    JourneyRank,
)
from app.main import app
from app.models import (
    ArchiveCard,
    ArchiveItem,
    ArchiveOperation,
    ArchiveShowcase,
    BoardOption,
    ContractBoard,
    MissionDefinition,
    PublicProfile,
    RewardLedgerEntry,
    User,
)
from app.services.leaderboard import public_leaderboard

community = test_player_community.community  # isolated DB and real browser sessions


def _player(db, name: str, *, public: bool = True, show_stats: bool = True) -> User:
    token = uuid.uuid4().hex[:10]
    user = User(display_name=name, xp=500)
    db.add(user)
    db.flush()
    db.add(PublicProfile(
        user_id=user.id,
        slug=f"agent-{token}",
        is_public=public,
        show_stats=show_stats,
        show_showcase=True,
        show_links=False,
    ))
    db.flush()
    return user


def _completed_option(db, user: User, *, rarity: str, difficulty: str, mode: str = "STANDARD") -> None:
    token = uuid.uuid4().hex
    mission = MissionDefinition(
        key=f"leader-{token}",
        version=1,
        title="Leaderboard contract",
        description="Verified leaderboard fixture",
        metric="player.kills",
        operator=">=",
        target=5,
        reward_xp=100,
        rarity=rarity,
        difficulty=difficulty,
    )
    db.add(mission)
    db.flush()
    board = ContractBoard(
        user_id=user.id,
        board_date=datetime.now(timezone.utc).date(),
        game_match_mode=mode,
        seed=token,
        status="SETTLED",
        expires_at=datetime.now(timezone.utc) + timedelta(days=1),
    )
    db.add(board)
    db.flush()
    db.add(BoardOption(
        board_id=board.id,
        mission_definition_id=mission.id,
        rendered_title=mission.title,
        rendered_description=mission.description,
        metric=mission.metric,
        operator=mission.operator,
        target=mission.target,
        reward_xp=mission.reward_xp,
        difficulty=difficulty,
        rarity=rarity,
        selected=True,
        status="COMPLETED",
        settled_at=datetime.now(timezone.utc),
    ))
    db.flush()


def test_public_leaderboard_uses_verified_contract_rewards_and_privacy() -> None:
    with TestClient(app) as client:
        with SessionLocal() as db:
            visible = _player(db, "Visible Agent")
            hidden = _player(db, "Hidden Agent", public=False)
            quiet = _player(db, "Quiet Agent", show_stats=False)
            for user, delta, source in (
                (visible, 240, "assignment"),
                (visible, 9999, "ADMIN_ADJUSTMENT"),
                (hidden, 500, "assignment"),
                (quiet, 600, "assignment"),
            ):
                db.add(RewardLedgerEntry(
                    user_id=user.id,
                    source_type=source,
                    source_id=uuid.uuid4().hex,
                    delta=delta,
                    balance_after=delta,
                ))
            db.commit()
            visible_slug = db.query(PublicProfile).filter(PublicProfile.user_id == visible.id).one().slug

        response = client.get("/api/public/leaderboard?scope=all_time&limit=50")
        assert response.status_code == 200
        assert response.headers["cache-control"].startswith("public, max-age=60")
        rows = response.json()["rows"]
        row = next(item for item in rows if item["slug"] == visible_slug)
        assert row["score"] == 240
        assert all(item["display_name"] != "Hidden Agent" for item in rows)
        assert all(item["display_name"] != "Quiet Agent" for item in rows)


def test_leaderboard_rare_and_mastery_scores_are_server_derived() -> None:
    with TestClient(app) as client:
        with SessionLocal() as db:
            user = _player(db, "Mastery Agent")
            _completed_option(db, user, rarity="RARE", difficulty="HARD")
            _completed_option(db, user, rarity="EPIC", difficulty="EXTREME", mode="RANKED")
            db.add(RewardLedgerEntry(user_id=user.id, source_type="assignment", source_id=uuid.uuid4().hex, delta=200, balance_after=200))
            db.commit()
            slug = db.query(PublicProfile).filter(PublicProfile.user_id == user.id).one().slug

        rare = client.get("/api/public/leaderboard?scope=rare").json()
        mastery = client.get("/api/public/leaderboard?scope=mastery").json()
        rare_row = next(item for item in rare["rows"] if item["slug"] == slug)
        mastery_row = next(item for item in mastery["rows"] if item["slug"] == slug)
        assert rare_row["score"] == 3
        assert mastery_row["score"] == 3
        assert rare_row["contracts_completed"] == 2


def test_leaderboard_rejects_unbounded_limit() -> None:
    with TestClient(app) as client:
        assert client.get("/api/public/leaderboard?limit=1000").status_code == 422


def _award(db, user_id, amount, at=None, source="assignment"):
    db.add(RewardLedgerEntry(user_id=user_id, source_id=uuid.uuid4().hex, source_type=source,
                             delta=amount, balance_after=amount, created_at=at or datetime.now(timezone.utc)))


def test_leaders_and_personal_targets_use_global_ranks_even_off_page(community):
    factory, player = community
    me, client = player("Zed", public=True)
    observed = datetime(2026, 12, 21, 12, tzinfo=timezone.utc)
    with factory.begin() as db:
        for i in range(1, 12):
            user = _player(db, f"Agent {i:02}")
            _award(db, user.id, 120 - 10 * i)
        _award(db, me, 20)
        db.add(JourneyRank(user_id=me, rank=4, observed_at=observed))
    response = client.get("/api/leaderboard?limit=3&offset=3")
    assert response.headers["cache-control"] == "private, no-store"
    board = response.json()
    assert board["offset"] == 3 and board["total"] == 12
    assert [r["rank"] for r in board["leaders"]] == [1, 2, 3]
    assert [r["rank"] for r in board["rows"]] == [4, 5, 6]
    standing = board["me"]
    assert standing["row"]["rank"] == 11 and standing["above"]["rank"] == 10
    assert standing["below"]["rank"] == 12 and standing["below"]["score"] == 10
    assert standing["to_pass"] == 1  # score tied with #10, loses alphabetical tie-breaker
    assert standing["milestone"] == {"rank": 10, "score": 20, "to_pass": 1}
    assert standing["best_observed"] == {"rank": 4, "observed_at": observed.isoformat()}
    public = client.get("/api/public/leaderboard?limit=3&offset=9").json()
    assert public["leaders"] == board["leaders"]
    assert public["rows"] == [standing["above"], standing["row"], standing["below"]]
    assert "me" not in public and "observed_at" not in str(public)
    assert client.get("/api/leaderboard?offset=12").json()["rows"] == []
    assert client.get("/api/leaderboard?offset=-1").status_code == 422
    assert client.get("/api/public/leaderboard?offset=-1").status_code == 422


def test_daily_targets_are_in_scope_units_and_keep_all_time_tiebreaks(community):
    factory, _ = community
    now = datetime(2026, 12, 22, 1, tzinfo=timezone.utc)
    start = now - timedelta(hours=1)
    with factory.begin() as db:
        one, two, three, four = [_player(db, name) for name in ("One", "Z", "A", "Last")]
        for user, today, prior in ((one, 20, 200), (two, 20, 90), (three, 20, 90), (four, 9, 500)):
            _award(db, user.id, today, start, "AUTO_REVIEW")
            _award(db, user.id, prior, start - timedelta(seconds=1), "MANUAL_EVIDENCE")
        _completed_option(db, two, rarity="RARE", difficulty="HARD")
        db.flush()
        board = public_leaderboard(db, "today", viewer=one, now=now.astimezone(timezone(timedelta(hours=-4))))
        assert [r["display_name"] for r in board["rows"]] == ["One", "Z", "A", "Last"]
        assert board["reset_at"] == (start + timedelta(days=1)).isoformat()
        leader = board["me"]
        assert leader["above"] is leader["to_pass"] is leader["milestone"] is None
        assert leader["below"]["score"] == leader["row"]["score"] == 20
        assert "best_observed" not in leader
        runner = public_leaderboard(db, "today", viewer=two, now=now)["me"]
        assert runner["milestone"] == {"rank": 1, "score": 20, "to_pass": 1}
        last = public_leaderboard(db, "today", viewer=four, now=now)["me"]
        assert last["below"] is None and last["to_pass"] == 12
        assert last["milestone"] == {"rank": 3, "score": 20, "to_pass": 12}
        empty = public_leaderboard(db, "today", viewer=one, now=now + timedelta(days=1))
        assert empty["leaders"] == empty["rows"] == []
        assert empty["me"] == {"reason": "NO_SCORE", "row": None}


def test_only_public_equipped_profile_and_owned_title_are_visible(community):
    factory, player = community
    mine, client = player("Agent", public=True)
    with factory.begin() as db:
        user = db.get(User, mine)
        user.avatar_url = "https://example.org/hidden.png"
        user.public_badges = ["STREAMER", "ADMIN"]
        user.access_role = "MODERATOR"
        profile = db.scalar(select(PublicProfile).filter_by(user_id=mine))
        profile.design = {"appearance": {"avatar": "initials", "frame": "rays", "cover": "upload"},
                          "cover": True, "avatar": True, "looks": [{"name": "private-look"}]}
        profile.headline = "Night shift"
        profile.design_revision = 7
        db.add(JourneyPreference(user_id=mine, title_id="completed.25", publish=True))
        _award(db, mine, 80)

    def row():
        return client.get("/api/public/leaderboard").json()["leaders"][0]

    entry = row()
    assert entry["avatar_url"] is None and entry["title"] is None
    assert entry["badges"] == ["STREAMER"] and entry["headline"] == "Night shift"
    assert entry["appearance"]["frame"] == "rays"
    assert entry["cover_url"] == f"/api/public/profiles/{profile.slug}/media/cover?r=7"
    assert not any(key in str(entry) for key in ("hidden.png", "private-look", "MODERATOR", "user_id"))
    with factory.begin() as db:
        db.add(JourneyAward(user_id=mine, achievement_id="completed.25", earned_at=datetime.now(timezone.utc)))
    assert row()["title"]["en"] == "Trusted Agent"
    with factory.begin() as db:
        db.get(JourneyPreference, mine).publish = False
    assert row()["title"] is None
    with factory.begin() as db:
        db.get(JourneyPreference, mine).publish = True
        db.get(PublicProfile, profile.id).show_achievements = False
    assert row()["title"] is None
    with factory.begin() as db:
        db.get(PublicProfile, profile.id).show_achievements = True
        db.add(JourneyPolicy(achievement_id="completed.25", reward_enabled=False))
    assert row()["title"] is None
    with factory.begin() as db:
        db.get(PublicProfile, profile.id).design = {"appearance": {"avatar": "obsolete"}}
    stale = row()
    assert stale["appearance"]["avatar"] == "initials" and stale["avatar_url"] is None


def test_card_art_is_public_owned_and_loaded_in_batches(community):
    factory, player = community
    _, client = player()
    with factory.begin() as db:
        hidden, shared = [ArchiveCard(hero="abrams", title=name, rank="F", image_data=b"art")
                          for name in ("test", "shared")]
        db.add_all([hidden, shared])
        db.flush()
        for i in range(9):
            user = _player(db, f"Agent {i:02}")
            profile = db.scalar(select(PublicProfile).filter_by(user_id=user.id))
            profile.design = {"appearance": {"avatar": "card", "cover": "card"}}
            db.add(ArchiveShowcase(user_id=user.id, is_public=i != 0, card_ids=[hidden.id, shared.id]))
            operation = ArchiveOperation(user_id=user.id, kind="GIFT", request_key=str(uuid.uuid4()), signature="gift")
            db.add(operation)
            db.flush()
            db.add(ArchiveItem(user_id=user.id, operation_id=operation.id, card_id=hidden.id, scope="SANDBOX"))
            db.add(ArchiveItem(user_id=user.id, operation_id=operation.id, card_id=shared.id,
                               state="CONSUMED" if i == 1 else "OWNED"))
            _award(db, user.id, 20 - i)
    queries = []

    @event.listens_for(factory.kw["bind"], "before_cursor_execute")
    def count(conn, cursor, statement, params, context, many):
        if statement.startswith("SELECT"):
            queries.append(statement)

    client.get("/api/public/leaderboard?limit=3").raise_for_status()
    first_count = len(queries)
    queries.clear()
    board = client.get("/api/public/leaderboard?limit=9").json()
    assert 0 < len(queries) == first_count
    rows = board["rows"]
    assert all(r["avatar_url"] is None and r["cover_url"] is None for r in rows[:2])
    assert hidden.id not in str(board)
    for r in rows[2:]:
        assert r["cover_url"] == r["avatar_url"] == f"/api/public/players/{r['slug']}/archive/cards/{shared.id}/image"

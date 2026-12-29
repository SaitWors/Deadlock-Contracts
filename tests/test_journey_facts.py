"""The full SQLite evidence path. No OpenID, client input or live provider."""
from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest
from sqlalchemy import create_engine, event
from sqlalchemy.orm import Session

from app.db import Base
from app.models import (
    ArchiveCard,
    ArchiveItem,
    ArchiveOperation,
    BoardOption,
    ContractBoard,
    Evaluation,
    Match,
    MatchParticipant,
    MissionDefinition,
    RewardLedgerEntry,
    User,
)
from app.services.achievements import CATALOG
from app.services.hero_catalog import HERO_NAMES
from app.services.journey_catalog import (
    BY_METRIC,
    DEFINITIONS,
    MASTERY,
    RANKS_V1,
    ROSTER_V1,
    THEMES,
    _hero,
    active_seasons,
)
from app.services.journey_facts import build_facts, periods_from_calendar
from app.services.winter import defaults
from app.winter_models import WINTER_SEASON, WinterContribution, WinterEvent

NOW = datetime(2026, 12, 21, 21, tzinfo=timezone.utc)
DAY = timedelta(days=1)


@pytest.fixture()
def data():
    engine = create_engine("sqlite+pysqlite://")
    Base.metadata.create_all(engine)
    with Session(engine, autoflush=False, expire_on_commit=False) as db:
        user = User(account_id=1483, created_at=NOW - 365 * DAY)
        db.add(user)
        db.flush()
        yield db, user
    engine.dispose()


def game(db, user, index, hero=65, **fields):
    end = NOW - (index + 1) * DAY
    row = Match(
        external_match_id=10001 + index, provider="deadlock_api", settlement_source="DEADLOCK_API",
        integrity_status="SERVER_VERIFIED", game_match_mode="STANDARD", mode_confidence="HIGH",
        mode_classifier_version="test", started_at=end - timedelta(minutes=30), ended_at=end,
    )
    db.add(row)
    db.flush()
    fields.setdefault("assists", 10)
    db.add(MatchParticipant(match_id=row.id, account_id=user.account_id, hero_id=hero, **fields))
    db.flush()
    return row


def add_case(db, user, match, *, board=None, category="COMBAT", status="COMPLETED", reward=100):
    at = match.ended_at + timedelta(minutes=1)
    if board is None:
        board = ContractBoard(user_id=user.id, board_date=at.date(), seed="test",
                              expires_at=at + DAY, game_match_mode=match.game_match_mode)
        db.add(board)
    mission = MissionDefinition(key=str(uuid4()), title="Test", description="", metric="player.assists",
                                operator="gte", target=10, reward_xp=reward)
    db.add(mission)
    db.flush()
    row = BoardOption(
        board_id=board.id, mission_definition_id=mission.id, category=category, difficulty="HARD",
        rendered_title="Contract", rendered_description="", metric=mission.metric,
        operator="gte", target=10, reward_xp=reward, locked_at=match.started_at - timedelta(seconds=1),
        settled_at=at, selected=True, status=status, required_game_match_mode=match.game_match_mode,
        bound_match_id=match.id,
    )
    db.add(row)
    db.flush()
    decision = Evaluation(assignment_id=row.id, match_id=match.id, status=status,
                          evaluator_version="test", explanation="test")
    db.add(decision)
    db.flush()
    row.final_evaluation_id = decision.id
    if status == "COMPLETED" and reward:
        db.add(RewardLedgerEntry(user_id=user.id, source_type="assignment", source_id=row.id,
                                 created_at=at, delta=reward, balance_after=reward))
    db.flush()
    return row


def pack(db, user, at=NOW, scope="REAL", kind="DAILY_PACK"):
    op = ArchiveOperation(user_id=user.id, request_key=str(uuid4()), signature="test", kind=kind,
                          scope=scope, created_at=at)
    db.add(op)
    db.flush()
    return op


def issue(db, user, op, *, card=None, rank="F", scope="REAL", test=False, at=NOW, hero="abrams"):
    if card is None:
        card = ArchiveCard(hero=hero, title="Example", image_digest="digest", rank=rank, status="PUBLISHED")
        db.add(card)
        db.flush()
    db.add(ArchiveItem(user_id=user.id, operation_id=op.id, card_id=card.id, scope=scope,
                       test_grant=test, created_at=at))
    db.flush()
    return card


def test_catalog_is_typed_localized_and_cannot_reissue_original_contract_milestones(monkeypatch):
    legacy = {(metric, n) for _, _, _, _, _, n, metric in CATALOG}
    assert not legacy.intersection({(r.metric, r.target) for r in DEFINITIONS.values()})
    assert len(DEFINITIONS) >= 800
    assert {rule.metric for rule in DEFINITIONS.values() if not rule.enabled} == {"first_blood", "reversal"}
    assert set(THEMES) == set(ROSTER_V1)
    for rule in DEFINITIONS.values():
        assert rule.target > 0 and rule.version == 1 and len(rule.id) <= 128
        assert rule in BY_METRIC[rule.metric]
        assert all(rule.title[k] and rule.description[k] for k in ("ru", "en"))
    for hero in ROSTER_V1:
        items = list(_hero(hero))
        assert len(items) == 20
        assert len({(i.metric, i.target) for i in items}) == 20
    # A roster expansion gives a hero the universal path without moving any
    # previous goalpost or inventing a personal story for the newcomer.
    monkeypatch.setitem(HERO_NAMES, 999, {"ru": "Новый", "en": "New"})
    assert len(list(_hero(999))) == 15
    assert 999 not in ROSTER_V1


def test_boundaries_same_match_replay_and_corrected_ledger(data):
    db, user = data
    match = game(db, user, 0, assists=10, kills=0, deaths=0, won=True)
    opt = add_case(db, user, match, reward=1000)
    board = db.get(ContractBoard, opt.board_id)
    add_case(db, user, match, board=board, category="SUPPORT")
    add_case(db, user, match, board=board, category="ECONOMY")
    # Older moderation paths may have credited the same assignment too.
    db.add(RewardLedgerEntry(user_id=user.id, source_type="AUTO_REVIEW", source_id=opt.id,
                             created_at=NOW, delta=2000, balance_after=3000))
    db.flush()
    a = build_facts(db, user.id, now=NOW)
    b = build_facts(db, user.id, now=NOW)
    assert a == b and not db.dirty and not db.new
    assert a.values["completed"] == 3 and a.values["xp"] == 1200
    assert a.summary["verified_matches"] == a.values["wins"] == 1
    assert a.values["assists"] == 10
    assert a.dates["best_assists.10"] == a.dates["hero.65.win_clean.1"] == match.ended_at
    assert a.dates["xp.1000"] == a.dates["triple.1"] == opt.settled_at
    assert a.summary["levels"][0]["level"] == a.values["level"]
    assert a.summary["heroes"][0]["points"] == 12
    record = next(r for r in a.summary["records"] if r["id"] == "best_mastery")
    assert record["value"] == 12 and HERO_NAMES[65]["en"] in record["title"]["en"]
    assert a.summary["heroes"][0]["level"] == 3
    assert len(a.summary["heroes"][0]["history"]) == 3
    assert "first_blood.1" not in a.dates
    opt.status = "VOID"
    db.flush()
    revised = build_facts(db, user.id, now=NOW)
    assert revised.values["completed"] == 2 and revised.values["xp"] == 200
    assert "triple.1" not in revised.dates and "xp.1000" not in revised.dates
    assert revised.values["wins"] == 1 and user.xp == 0


@pytest.mark.parametrize("change", [
    {"provider": "mock"}, {"provider": "deadlock_api+companion"}, {"integrity_status": "CLIENT_ATTESTED_GEP"},
    {"settlement_source": "LEGACY"}, {"mode_confidence": "LOW"}, {"scoring_status": "PENALIZED"},
    {"is_final": False}, {"provider_mode_raw": "private"}, {"game_version": "local-fixture-v3"},
    {"duration_s": 1}, {"audit_status": "PENDING"}, {"ended_at": NOW + DAY},
])
def test_untrusted_or_unconfirmed_never_scores_even_with_xp(data, change):
    db, user = data
    row = game(db, user, 0, won=True, assists=30)
    add_case(db, user, row)
    for k, v in change.items():
        setattr(row, k, v)
    db.flush()
    facts = build_facts(db, user.id, now=NOW)
    assert not facts.dates and not facts.summary["verified_matches"]
    assert facts.summary["calendar"] == [] and facts.summary["records"] == []


def test_the_closing_match_belongs_to_the_player_and_has_a_valid_verdict(data):
    db, user = data
    other = User(account_id=999)
    db.add(other)
    db.flush()
    add_case(db, user, game(db, other, 0, won=True))
    add_case(db, user, game(db, user, 1, scoring_status="INVALID", won=True))
    add_case(db, user, game(db, user, 2), reward=0)
    mismatch = add_case(db, user, game(db, user, 3))
    mismatch.final_evaluation_id = None
    late = add_case(db, user, game(db, user, 4))
    late.locked_at = NOW
    db.flush()
    facts = build_facts(db, user.id, now=NOW)
    assert facts.summary["pending"] and facts.summary["verified_matches"] == 3
    assert "wins" not in facts.values and "completed" not in facts.values
    assert all(DEFINITIONS[key].source == "matches" for key in facts.dates)


def test_card_provenance_v1_slots_rarity_duplicates_and_catalog_expansion(data):
    db, user = data
    op = pack(db, user, at=NOW - DAY)
    for rank in RANKS_V1:
        card = issue(db, user, op, rank=rank, at=NOW - DAY)
    issue(db, user, op, card=card)
    issue(db, user, pack(db, user, scope="SANDBOX"), rank="SSS")
    issue(db, user, op, scope="SANDBOX", rank="SSS")
    issue(db, user, op, test=True, rank="SSS")
    issue(db, user, pack(db, user, kind="DAILY_PACK_REPLAY"), rank="SSS")
    other = User()
    db.add(other)
    db.flush()
    issue(db, user, pack(db, other), rank="SSS")
    f = build_facts(db, user.id, now=NOW)
    assert f.values["cards"] == 9 and f.values["packs"] == f.values["duplicates"] == 1
    assert f.values["rank.SSS"] == 1
    assert f.dates["sets.1"] == f.dates["hero.6.ranks.9"] == NOW - DAY
    assert f.summary["heroes"][0]["missing_card"] is None
    issue(db, user, pack(db, user), rank="SSS")
    g = build_facts(db, user.id, now=NOW)
    assert g.values["cards"] == 10 and g.values["hero.6.ranks"] == 9
    assert g.dates["cards.10"] == NOW and g.dates["hero.6.ranks.9"] == NOW - DAY
    assert g.dates["day_cards.3"] == NOW - DAY
    assert g.values["rank.SSS"] == 2 and g.values["slots"] == 9
    rarest = next(r for r in g.summary["records"] if r["id"] == "best_rank")
    assert rarest["caption"]["en"] == "SSS" and rarest["at"] == (NOW - DAY).isoformat()
    limits = g.summary["archive_limits"]
    assert limits["sets"] == limits["card_heroes"] == 1
    assert limits["slots"] == limits["ranks"] == 9
    card.status = "ARCHIVED"
    db.flush()
    assert build_facts(db, user.id, now=NOW).summary["archive_limits"] == limits


def test_multi_stage_mastery_is_bounded_and_only_trusted_failures_break_streaks(data):
    db, user = data
    for i in range(101):
        status = "VOID" if i == 30 else "COMPLETED"
        add_case(db, user, game(db, user, i, hero_damage=32000, assists=10, kills=4, won=True, deaths=0), status=status)
    f = build_facts(db, user.id, now=NOW)
    assert f.values["streak"] == 100
    assert f.values["hero.65.level"] == len(MASTERY)
    assert f.values["hero.65.chapter"] == 4
    assert f.dates["hero.65.chapter.4"] == NOW - 96 * DAY
    assert f.dates["hero.65.contracts.100"] == NOW - DAY + timedelta(minutes=1)
    assert f.dates["hero.65.contracts.5"] < f.dates["hero.65.contracts.25"]
    assert f.values["hero.65.contracts"] == f.values["completed"] == 100
    assert f.values["mastered"] == 1 and f.values["days"] == 100
    first = f.summary["heroes"][0]
    assert first["next_points"] is None and len(first["history"]) == 10
    assert first["best_assists"] == 10 and first["matches"] == 101


def test_season_uses_real_contributions_and_half_open_match_windows(data):
    db, user = data
    match = game(db, user, 0)
    opt = add_case(db, user, match)
    settings = defaults()
    settings.update(tree_enabled=True, windows=[{"start": match.started_at.isoformat(),
                                                  "end": match.ended_at.isoformat()}])
    winter = WinterEvent(**settings)
    db.add(winter)
    db.flush()
    db.add(WinterContribution(user_id=user.id, option_id=opt.id, event_id=winter.id, played_at=match.ended_at))
    db.flush()
    before = build_facts(db, user.id, now=NOW)
    assert "winter_contracts.1" not in before.dates and active_seasons(db, NOW) == set()
    winter.windows = [{"start": match.started_at.isoformat(), "end": None}]
    db.flush()
    assert active_seasons(db, NOW) == {WINTER_SEASON}
    assert active_seasons(db, winter.ends_at) == set()
    archived = build_facts(db, user.id, now=winter.ends_at + DAY)
    assert archived.dates["winter_contracts.1"] == opt.settled_at


def test_periods_roll_over_at_utc_midnight_without_another_event():
    calendar = [{"date": d, "xp": 80, "contracts": 1, "cards": 1} for d in
                ("2025-12-31", "2026-01-01", "2026-12-27", "2026-12-31", "2027-01-01")]
    before = periods_from_calendar(calendar, datetime.fromisoformat("2027-01-01T02:59:00+03:00"))
    after = periods_from_calendar(calendar, datetime.fromisoformat("2027-01-01T03:00:00+03:00"))
    assert before["year"]["current"]["contracts"] == after["year"]["previous"]["contracts"] == 3
    assert before["month"]["current"]["cards"] == after["month"]["previous"]["cards"] == 2
    assert after["week"]["current"]["xp"] == 160
    assert after["week"]["previous"]["xp"] == 80


def test_query_count_is_independent_of_roster_and_history_size(data):
    db, user = data
    calls = []

    @event.listens_for(db.get_bind(), "before_cursor_execute")
    def capture(conn, cursor, statement, params, context, many):
        calls.append(statement)

    build_facts(db, user.id, now=NOW)
    baseline = len(calls)
    for i, hero in enumerate(HERO_NAMES):
        add_case(db, user, game(db, user, i, hero=hero, assists=12, won=True))
    calls.clear()
    result = build_facts(db, user.id, now=NOW)
    assert result.values["contract_heroes"] == len(HERO_NAMES)
    assert result.values["winning_heroes"] == len(ROSTER_V1)
    assert len(calls) == baseline <= 9
    assert all(s.startswith("SELECT") for s in calls)
    assert not any("image_data" in s or "raw_summary" in s for s in calls)


@pytest.mark.parametrize(("match_mode", "game_mode", "mode"), [
    (1, 1, "STANDARD"), (4, 1, "RANKED"), (1, 4, "STREET_BRAWL"),
])
def test_real_normalizer_and_worker_supply_required_trust_flags(data, match_mode, game_mode, mode):
    from app.services.normalization import normalize_deadlock_match
    from app.worker import store_normalized_match

    db, user = data
    history = {
        "match_id": 30001, "start_time": int((NOW - DAY).timestamp()), "duration_s": 1800,
        "match_mode": match_mode, "game_mode": game_mode, "player_match_outcome": 1,
        "hero_id": 65, "player_kills": 4, "player_deaths": 0, "player_assists": 10,
    }
    normalized = normalize_deadlock_match(user.account_id, history, None)
    match = store_normalized_match(db, normalized)
    assert match.game_match_mode == mode and match.mode_confidence == "HIGH"
    assert match.settlement_source == "DEADLOCK_API" and match.integrity_status == "SERVER_VERIFIED"
    assert match.audit_status == "NOT_REQUESTED"
    add_case(db, user, match)
    # A provider retry upserts the same match and cannot double the counters.
    store_normalized_match(db, normalized)
    f = build_facts(db, user.id, now=NOW)
    assert f.summary["verified_matches"] == f.values["wins"] == f.values["completed"] == 1
    assert f.values["hero.65.contracts"] == f.values["mode." + mode] == 1
    assert f.values["assists"] == 10 and "hero.65.win_clean.1" in f.dates
    assert f.values.get("damage") is None


def test_old_settlement_cannot_outlive_a_corrected_provider_result(data):
    db, user = data
    match = game(db, user, 0, assists=20)
    add_case(db, user, match)
    assert build_facts(db, user.id, now=NOW).values["completed"] == 1
    # Simulate the independent provider replacing a stale summary before the
    # historical assignment itself has been reexamined.
    participant = db.query(MatchParticipant).filter_by(match_id=match.id).one()
    for corrected in (None, 4):
        participant.assists = corrected
        db.flush()
        facts = build_facts(db, user.id, now=NOW)
        assert facts.values.get("completed", 0) == 0
        assert facts.values.get("xp", 0) == 0
        assert facts.summary["verified_matches"] == 1

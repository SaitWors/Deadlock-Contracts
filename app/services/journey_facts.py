"""Replay a player's durable evidence without side effects or external calls.

Each stream has a stable, chronological order. Rebuilds can therefore retract
or redate a milestone after a verdict correction, including a broken streak.
Never treat an unscored game, a timed-out board or a missing value as a loss.
"""
from __future__ import annotations

from bisect import bisect_right
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone

from sqlalchemy import and_, case, func, select
from sqlalchemy.orm import Session

from ..config import settings
from ..models import (
    ArchiveCard,
    ArchiveItem,
    ArchiveOperation,
    BoardOption,
    ContractBoard,
    Evaluation,
    Match,
    MatchParticipant,
    RewardLedgerEntry,
    User,
    utcnow,
)
from ..winter_models import WINTER_SEASON, WinterContribution, WinterEvent
from .archive import aware
from .boards import GAME_MODES
from .evaluator import _result
from .hero_catalog import HERO_KEYS, HERO_NAMES
from .journey_catalog import BY_METRIC, MASTERY, RANKS_V1, ROSTER_V1
from .journey_themes import THEMES
from .progression import TRUSTED_REWARD_SOURCES, level_cost, progression_from_xp
from .soul_extraction import PACK_SOURCES
from .winter import _windows

HERO_BY_KEY = {slug: key for key, slug in HERO_KEYS.items()}
CATEGORIES = ("combat", "support", "economy", "survival")
RECORDS = {
    "day_contracts": ("Контракты за день", "Contracts in a day"),
    "week_contracts": ("Контракты за неделю", "Contracts in a week"),
    "month_contracts": ("Контракты за месяц", "Contracts in a month"),
    "streak": ("Серия выполненных контрактов", "Contract streak"),
    "day_xp": ("XP за день", "XP in a day"),
    "week_xp": ("XP за неделю", "XP in a week"),
    "month_xp": ("XP за месяц", "XP in a month"),
    "day_cards": ("Новые карточки за день", "New cards in a day"),
    "week_cards": ("Новые карточки за неделю", "New cards in a week"),
    "month_cards": ("Новые карточки за месяц", "New cards in a month"),
    "best_assists": ("Ассисты за матч", "Assists in a match"),
    "best_damage": ("Урон героям за матч", "Hero damage in a match"),
    "best_object_damage": ("Урон объектам за матч", "Objective damage in a match"),
    "best_healing": ("Лечение вне уличных драк", "Healing outside Street Brawl"),
    "best_worth": ("Итоговая стоимость", "Final net worth"),
    "best_mastery": ("Очки мастерства", "Mastery points"),
    "best_rank": ("Самая редкая карточка", "Rarest card"),
}


def _utc(at: datetime) -> datetime:
    return aware(at).astimezone(timezone.utc)


def _week(day: date) -> date:
    return day - timedelta(days=day.weekday())


def _totals():
    return {"contracts": 0, "xp": 0, "cards": 0}


def periods_from_calendar(calendar: list[dict], now: datetime | None = None) -> dict:
    """Rebase cached active UTC dates at read time, even across New Year."""
    today = _utc(now or utcnow()).date()
    first = today.replace(day=1)
    bounds = {
        "week": (_week(today) - timedelta(weeks=1), _week(today)),
        "month": ((first - timedelta(days=1)).replace(day=1), first),
        "year": (date(today.year - 1, 1, 1), date(today.year, 1, 1)),
    }
    result = {k: {"previous": _totals(), "current": _totals()} for k in bounds}
    for day in calendar:
        at = date.fromisoformat(day["date"])
        for key, (previous, current) in bounds.items():
            if previous <= at <= today:
                totals = result[key]["previous" if at < current else "current"]
                for metric in totals:
                    totals[metric] += day[metric]
    return result


@dataclass
class Facts:
    values: dict[str, int] = field(default_factory=dict)
    dates: dict[str, datetime] = field(default_factory=dict)
    summary: dict = field(default_factory=dict)
    _best_at: dict[str, datetime] = field(default_factory=dict)
    _best_labels: dict[str, dict[str, str]] = field(default_factory=dict)
    _days: dict[date, dict] = field(default_factory=lambda: defaultdict(_totals))
    _buckets: Counter = field(default_factory=Counter)

    def peak(self, key: str, value: int, at: datetime):
        before = self.values.get(key, 0)
        if value <= before:
            return
        self.values[key] = value
        if key in RECORDS:
            self._best_at[key] = at
        for rule in BY_METRIC.get(key, ()):
            if rule.enabled and before < rule.target <= value:
                self.dates[rule.id] = at

    def add(self, key: str, at: datetime, amount: int = 1):
        self.peak(key, self.values.get(key, 0) + amount, at)

    def activity(self, at: datetime, metric: str, amount: int = 1):
        day = at.date()
        self._days[day][metric] += amount
        for period, start in (("day", day), ("week", _week(day)), ("month", day.replace(day=1))):
            key = f"{period}_{metric}"
            self._buckets[key, start] += amount
            self.peak(key, self._buckets[key, start], at)


def _verified_games(db: Session, user: User, now: datetime, f: Facts) -> dict:
    """The participant identity, provider and trust flags must all agree.

    Never use a raw GEP signal, legacy merged summary, local fixture or board
    hint as match evidence. Only project normalized columns, never raw_summary.
    """
    games, winning = {}, set()
    if not user.account_id:
        return games
    rows = db.execute(select(
        Match.id, Match.started_at, Match.ended_at, Match.duration_s, Match.game_match_mode, Match.provider_mode_raw,
        Match.provider, Match.is_final, Match.capabilities, Match.integrity_status, Match.settlement_source,
        func.coalesce(MatchParticipant.scoring_status, Match.scoring_status).label("scoring_status"),
        MatchParticipant.hero_id, MatchParticipant.won, MatchParticipant.kills,
        MatchParticipant.deaths, MatchParticipant.assists, MatchParticipant.hero_damage,
        MatchParticipant.object_damage, MatchParticipant.net_worth, MatchParticipant.healing,
    ).join(MatchParticipant, MatchParticipant.match_id == Match.id).where(
        MatchParticipant.account_id == user.account_id,
        Match.provider == "deadlock_api", Match.integrity_status == "SERVER_VERIFIED",
        Match.settlement_source == "DEADLOCK_API", Match.audit_status == "NOT_REQUESTED",
        Match.is_final.is_(True), Match.external_match_id > 0,
        Match.mode_confidence == "HIGH", Match.game_match_mode.in_(GAME_MODES),
        Match.scoring_status == "SCORED", func.coalesce(MatchParticipant.scoring_status, "SCORED") == "SCORED",
        ~func.coalesce(Match.game_version, "").startswith("local-fixture"),
        Match.started_at < Match.ended_at, Match.ended_at <= now,
    ).order_by(Match.ended_at, Match.id))
    for game in rows:
        mode = (game.provider_mode_raw or "").lower()
        if any(s in mode for s in ("bot", "private", "custom", "sandbox", "practice")):
            continue
        minimum = 180 if game.game_match_mode == "STREET_BRAWL" else settings.min_match_duration_seconds
        duration = (_utc(game.ended_at) - _utc(game.started_at)).total_seconds()
        if duration < minimum or (game.duration_s is not None and game.duration_s < minimum):
            continue
        games[game.id] = game
        at = _utc(game.ended_at)
        hero = game.hero_id
        if game.won and hero in ROSTER_V1:
            winning.add(hero)
            f.peak("winning_heroes", len(winning), at)
        for prefix in (["", f"hero.{hero}."] if hero in HERO_NAMES else [""]):
            f.add(prefix + "matches", at)
            if game.won:
                f.add(prefix + "wins", at)
                if (game.deaths == 0 and game.kills is not None and game.assists is not None
                        and game.kills + game.assists >= 10):
                    f.add(prefix + "win_clean", at)
                if game.net_worth is not None:
                    f.peak(prefix + "win_worth", game.net_worth, at)
            for key, n in (
                ("assists", game.assists), ("damage", game.hero_damage),
                ("object_damage", game.object_damage), ("worth", game.net_worth),
                ("healing", game.healing if game.game_match_mode != "STREET_BRAWL" else None),
            ):
                if n is not None and n >= 0:
                    f.add(prefix + key, at, n)
                    metric = prefix + "best_" + key
                    f.peak(metric, n, at)
                    # A recorded zero is different from an unavailable statistic.
                    f.values.setdefault(metric, 0)
    return games


def _winter(db: Session, user_id: str):
    event = db.get(WinterEvent, WINTER_SEASON)
    if not event:
        return set(), (), None
    ids = set(db.scalars(select(WinterContribution.option_id).where(
        WinterContribution.user_id == user_id, WinterContribution.event_id == event.id,
    )))
    return ids, _windows(event), _utc(event.claims_end_at)


def _supported(option, game) -> bool:
    # Provider repair can replace a GEP match in place. Its earlier verdict
    # alone cannot prove the original goal under the corrected facts.
    if option.evidence_level == "INTERNAL_REVIEW":
        return option.status == "COMPLETED" and any(
            isinstance(fact, dict) and fact.get("source") == "internal_review"
            and all(fact.get(k) for k in ("review_id", "decision_key", "decision_source", "reason_code"))
            for fact in (option.facts or [])
        )
    if option.evidence_level != "VERIFIED_SUMMARY":
        return False
    # The joined row holds both the normalized match and its owner's fields.
    try:
        return _result(option, game, game).status == option.status
    except (TypeError, ValueError):
        # Historic operators can be unsupported by the current evaluator.
        return False


def _cases(db: Session, user_id: str, games: dict, now: datetime, f: Facts, heroes: dict):
    # Use the first eligible receipt, including its actual amount. Never
    # combine the earliest date with a later, conflicting duplicate credit.
    receipts = select(
        RewardLedgerEntry.source_id, RewardLedgerEntry.created_at.label("paid_at"),
        RewardLedgerEntry.delta.label("amount"),
        func.row_number().over(
            partition_by=RewardLedgerEntry.source_id,
            order_by=(RewardLedgerEntry.created_at, RewardLedgerEntry.id),
        ).label("position"),
    ).where(
        RewardLedgerEntry.user_id == user_id,
        RewardLedgerEntry.source_type.in_(TRUSTED_REWARD_SOURCES),
        RewardLedgerEntry.asset == "XP", RewardLedgerEntry.delta > 0,
        RewardLedgerEntry.created_at <= now,
    ).subquery()
    paid = select(receipts).where(receipts.c.position == 1).subquery()
    confirmed = case(
        (paid.c.paid_at > BoardOption.settled_at, paid.c.paid_at),
        else_=BoardOption.settled_at,
    )
    rows = db.execute(select(
        BoardOption.id, BoardOption.status, BoardOption.rendered_title, BoardOption.category,
        BoardOption.difficulty, BoardOption.rarity, BoardOption.required_game_match_mode,
        BoardOption.bound_match_id, BoardOption.locked_at, BoardOption.settled_at,
        BoardOption.conditions, BoardOption.metric, BoardOption.operator, BoardOption.target,
        BoardOption.required_capabilities, Evaluation.facts, Evaluation.evidence_level,
        ContractBoard.game_match_mode, ContractBoard.expires_at,
        paid.c.paid_at, paid.c.amount,
    ).join(ContractBoard, ContractBoard.id == BoardOption.board_id).join(
        Evaluation, and_(Evaluation.id == BoardOption.final_evaluation_id,
                         Evaluation.assignment_id == BoardOption.id,
                         Evaluation.match_id == BoardOption.bound_match_id,
                         Evaluation.status == BoardOption.status),
    ).outerjoin(paid, paid.c.source_id == BoardOption.id).where(
        ContractBoard.user_id == user_id, BoardOption.selected.is_(True),
        BoardOption.status.in_(("COMPLETED", "FAILED")),
        BoardOption.locked_at.is_not(None), BoardOption.settled_at <= now,
    ).order_by(confirmed, BoardOption.id))

    active = set()
    hero_set = set()
    category_sets, daily_modes, game_categories = defaultdict(set), defaultdict(set), defaultdict(set)
    winter_ids, windows, deadline = _winter(db, user_id)
    streak = failures = 0
    level, threshold = 1, level_cost(1)
    levels = []
    previous = None
    for option in rows:
        game = games.get(option.bound_match_id)
        if not game or not (game.game_match_mode == option.game_match_mode == option.required_game_match_mode):
            continue
        start, end = _utc(game.started_at), _utc(game.ended_at)
        if not (_utc(option.locked_at) <= start < end <= _utc(option.expires_at)):
            continue
        if _utc(option.settled_at) < end or not _supported(option, game):
            continue
        if option.status == "FAILED":
            streak = 0
            failures += 1
            continue
        if not option.paid_at:
            f.summary["pending"] = True
            continue
        at = max(_utc(option.paid_at), _utc(option.settled_at))
        if failures >= 2:
            f.peak("recovery", 1, at)
        if previous is not None and at - previous >= timedelta(days=30):
            f.peak("comeback", 1, at)
        previous = at
        streak += 1
        failures = 0
        f.peak("streak", streak, at)
        f.add("completed", at)
        f.activity(at, "contracts")
        f.add("xp", at, option.amount)
        f.activity(at, "xp", option.amount)
        while level < 500 and f.values["xp"] >= threshold:
            level += 1
            threshold += level_cost(level)
            levels.append({"level": level, "at": at.isoformat()})
            f.peak("level", level, at)
        day = at.date()
        active.add(day)
        f.peak("days", len(active), at)
        daily_modes[day].add(game.game_match_mode)
        f.peak("day_modes", len(daily_modes[day]), at)
        f.add("mode." + game.game_match_mode, at)
        mode_counts = [f.values.get("mode." + mode, 0) for mode in GAME_MODES]
        f.peak("all_modes", min(mode_counts), at)
        f.peak("modes", sum(n > 0 for n in mode_counts), at)
        if (option.id in winter_ids and at < deadline
                and any(played_from <= start and end < until for played_from, until in windows)):
            f.add("winter_contracts", at)
        if option.difficulty == "EXTREME":
            f.add("extreme", at)
        if option.rarity in {"RARE", "EPIC"}:
            f.add("rare", at)
        hard = option.difficulty in {"HARD", "EXTREME"}
        category = option.category.lower()
        hero = heroes.get(game.hero_id)
        prefix = f"hero.{game.hero_id}."
        points = 3 if hard else 1
        if category in CATEGORIES:
            game_categories[game.id].add(category)
            if len(game_categories[game.id]) >= 3:
                f.peak("triple", 1, at)
            if category not in category_sets[prefix]:
                points += 1
        for scope in (["", prefix] if hero else [""]):
            if category in CATEGORIES:
                category_sets[scope].add(category)
                f.peak(scope + "categories", len(category_sets[scope]), at)
                f.add(scope + category, at)
                if hard:
                    f.add(scope + "hard_" + category, at)
            if hard:
                f.add(scope + "hard", at)
            if game.won:
                f.add(scope + "winning_contracts", at)
        if hero:
            hero_set.add(game.hero_id)
            f.peak("contract_heroes", len(hero_set), at)
            f.add(prefix + "contracts", at)
            hero["points"] += points
            if hero["points"] > f.values.get("best_mastery", 0):
                f.peak("best_mastery", hero["points"], at)
                f._best_labels["best_mastery"] = hero["name"]
            f.peak(prefix + "level", bisect_right(MASTERY, hero["points"]), at)
            hero["history"].append({"at": at.isoformat(), "title": option.rendered_title,
                                    "mode": game.game_match_mode})
    f.summary["levels"] = levels[::-1]


def _archive(db: Session, user_id: str, now: datetime, f: Facts, heroes: dict):
    # V1 freezes nine *rank slots* per hero. A second illustration of the
    # same rank counts as a new card but never expands an existing set.
    offers = defaultdict(dict)
    supply = Counter()
    for slug, rank, title, count in db.execute(select(
        ArchiveCard.hero, ArchiveCard.rank, func.min(ArchiveCard.title), func.count(),
    ).where(
        ArchiveCard.status == "PUBLISHED", ArchiveCard.season.is_(None),
        ArchiveCard.rank.in_(RANKS_V1), ArchiveCard.image_digest.is_not(None),
    ).group_by(ArchiveCard.hero, ArchiveCard.rank)):
        offers[HERO_BY_KEY.get(slug)][rank] = title
        supply[rank] += count

    items = db.execute(select(
        ArchiveItem.card_id, ArchiveItem.operation_id, ArchiveItem.created_at,
        ArchiveCard.hero, ArchiveCard.rank, ArchiveCard.season, ArchiveOperation.kind,
        ArchiveCard.status, ArchiveCard.title, ArchiveCard.image_digest.is_not(None).label("has_image"),
    ).join(ArchiveOperation, ArchiveOperation.id == ArchiveItem.operation_id)
        .join(ArchiveCard, ArchiveCard.id == ArchiveItem.card_id)
        .where(
            ArchiveItem.user_id == user_id, ArchiveOperation.user_id == user_id,
            ArchiveItem.scope == "REAL", ArchiveOperation.scope == "REAL",
            ArchiveItem.test_grant.is_(False), ArchiveItem.state.in_(("OWNED", "RECYCLED")),
            ArchiveOperation.kind.in_(PACK_SOURCES | {"DIRECT_CARD", "OWNER_CARD_GIFT"}),
            ArchiveCard.status.in_(("PUBLISHED", "ARCHIVED")),
            ArchiveCard.rank.in_(RANKS_V1), ArchiveItem.created_at <= now,
        ).order_by(ArchiveItem.created_at, ArchiveItem.id))
    packs, cards, ranks, represented = set(), set(), set(), set()
    collected = defaultdict(set)
    for item in items:
        at = _utc(item.created_at)
        if item.operation_id not in packs and item.kind in PACK_SOURCES:
            packs.add(item.operation_id)
            f.add("packs", at)
        if item.card_id in cards:
            f.add("duplicates", at)
            continue
        cards.add(item.card_id)
        # Owned seasonal or retired editions count once, even though no longer
        # offered in the permanent pool above.
        if item.season is not None or item.status != "PUBLISHED" or not item.has_image:
            supply[item.rank] += 1
        f.add("cards", at)
        f.activity(at, "cards")
        ranks.add(item.rank)
        f.peak("ranks", len(ranks), at)
        grade = RANKS_V1.index(item.rank) + 1
        if grade > f.values.get("best_rank", 0):
            f.peak("best_rank", grade, at)
            f._best_labels["best_rank"] = dict.fromkeys(("ru", "en"), item.title)
        if item.rank in ("S", "SS", "SSS"):
            f.add("rank." + item.rank, at)
            f.add("high_cards", at)
        hero_id = HERO_BY_KEY.get(item.hero)
        if hero_id not in heroes:
            continue
        f.add(f"hero.{hero_id}.cards", at)
        if hero_id in ROSTER_V1:
            represented.add(hero_id)
            f.peak("card_heroes", len(represented), at)
        if item.season or item.rank in collected[hero_id]:
            continue
        collected[hero_id].add(item.rank)
        f.add(f"hero.{hero_id}.ranks", at)
        if hero_id in ROSTER_V1:
            f.add("slots", at)
        if len(collected[hero_id]) == len(RANKS_V1):
            f.add("sets", at)

    for hero_id, hero in heroes.items():
        owned, available = collected[hero_id], offers[hero_id]
        missing = next((f"{available[r]} · {r}" for r in RANKS_V1 if r in available and r not in owned), None)
        hero.update(cards=len(owned), card_total=len(RANKS_V1), missing_card=missing,
                    available_card_ranks=len(owned.union(available)),
                    any_card_available=bool(available or f.values.get(f"hero.{hero_id}.cards")))

    roster = [h for key, h in heroes.items() if key in ROSTER_V1]
    f.summary["archive_limits"] = {
        "cards": sum(supply.values()), "ranks": len(supply),
        **{f"rank.{rank}": supply[rank] for rank in ("S", "SS", "SSS")},
        "high_cards": sum(supply[rank] for rank in ("S", "SS", "SSS")),
        "sets": sum(h["available_card_ranks"] == len(RANKS_V1) for h in heroes.values()),
        "slots": sum(h["available_card_ranks"] for h in roster),
        "card_heroes": sum(h["any_card_available"] for h in roster),
    }

    published = db.scalars(select(ArchiveCard.published_at).where(
        ArchiveCard.creator_id == user_id, ArchiveCard.reviewed_by != user_id,
        ArchiveCard.published_at <= now, ArchiveCard.status.in_(("PUBLISHED", "ARCHIVED")),
    ).order_by(ArchiveCard.published_at, ArchiveCard.id))
    for at in published:
        f.add("published", _utc(at))


def chapter_trials(hero_id: int) -> tuple[str, ...]:
    return tuple(f"hero.{hero_id}.{key}.{target}" for key, target, *_ in THEMES.get(hero_id, ())[:-1])


def _mastery(heroes: dict, f: Facts, blocked_trials: set[str] | frozenset[str]):
    mastered = []
    for hero_id, hero in heroes.items():
        prefix = f"hero.{hero_id}."
        level = bisect_right(MASTERY, hero["points"])
        f.values[prefix + "level"] = level
        hero.update(
            level=level, next_points=MASTERY[level] if level < len(MASTERY) else None,
            contracts=f.values.get(prefix + "contracts", 0), hard=f.values.get(prefix + "hard", 0),
            wins=f.values.get(prefix + "wins", 0), matches=f.values.get(prefix + "matches", 0),
            best_assists=f.values.get(prefix + "best_assists"),
            history=hero["history"][:-11:-1],
        )
        if level == len(MASTERY) and hero_id in ROSTER_V1:
            mastered.append(f.dates[prefix + f"level.{level}"])
        if hero_id in THEMES and (hero["contracts"] or hero["matches"]):
            trial_dates = (f.dates[k] for k in chapter_trials(hero_id) if k in f.dates and k not in blocked_trials)
            for at in sorted(trial_dates):
                f.add(prefix + "chapter", at)
    for at in sorted(mastered):
        f.add("mastered", at)
    f.summary["heroes"] = sorted(heroes.values(), key=lambda h: (-h["points"], -h["matches"], -h["cards"], h["hero_id"]))


def build_facts(db: Session, user_id: str, *, now: datetime | None = None,
                blocked_trials: set[str] | frozenset[str] = frozenset()) -> Facts:
    now = _utc(now or utcnow())
    user = db.get(User, user_id)
    if user is None:
        raise ValueError("Unknown Journey player")
    f = Facts()
    heroes = {key: {"hero_id": key, "name": name, "points": 0, "history": []}
              for key, name in HERO_NAMES.items()}
    f.summary["pending"] = bool(db.scalar(select(ContractBoard.id).where(
        ContractBoard.user_id == user_id, ContractBoard.status.in_(("VERIFYING", "REVIEW_REQUIRED")),
    ).limit(1)))
    games = _verified_games(db, user, now, f)
    _cases(db, user_id, games, now, f, heroes)
    _archive(db, user_id, now, f, heroes)
    _mastery(heroes, f, blocked_trials)
    f.values.setdefault("level", 1)
    calendar = [{"date": d.isoformat(), **f._days[d]} for d in sorted(f._days) if d.year >= now.year - 1]
    records = [
        {"id": key, "title": {"ru": ru, "en": en}, "value": f.values[key], "at": f._best_at[key].isoformat()}
        for key, (ru, en) in RECORDS.items() if key in f._best_at
    ]
    for record in records:
        label = f._best_labels.get(record["id"])
        if label:
            record["title"] = {lang: f"{title} · {label[lang]}" for lang, title in record["title"].items()}
        if record["id"] == "best_rank":
            record["caption"] = dict.fromkeys(("ru", "en"), RANKS_V1[record["value"] - 1])
    f.summary.update(
        calendar=calendar, periods=periods_from_calendar(calendar, now),
        progression=progression_from_xp(user.xp), verified_matches=len(games), records=records,
    )
    return f

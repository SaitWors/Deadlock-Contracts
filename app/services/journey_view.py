"""Private read model. No card scans, provider calls, event evaluation or writes here."""
from __future__ import annotations

from collections import defaultdict
from datetime import datetime, timedelta, timezone

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..journey_models import JourneyAward, JourneyPolicy, JourneyPreference, JourneyQueue, JourneyRank, JourneyState
from ..models import PublicProfile, User, utcnow
from .achievements import CATALOG, achievement_collection
from .archive import aware
from .bureau_operations import TEMPLATES
from .hero_catalog import HERO_NAMES
from .journey_catalog import DEFINITIONS, RARITIES, Definition, active_seasons
from .journey_facts import chapter_trials, periods_from_calendar
from .progression import progression_from_xp

SLOTS = ("title", "frame", "background")
LIMITS = {"completed": 1_000_000, "hard": 1_000_000, "xp": 1_000_000, "level": 500,
          "cards": 10_000, "packs": 1_000_000, "days": 1_000_000, "streak": 1_000_000,
          "week_contracts": 1_000_000, "month_contracts": 1_000_000, "best_assists": 1_000_000}
for hero_id in HERO_NAMES:
    LIMITS[f"hero.{hero_id}.level"] = 10
    LIMITS[f"hero.{hero_id}.contracts"] = 1_000_000


def iso(date: datetime | None) -> str | None:
    if date is None:
        return None
    return (date if date.tzinfo else date.replace(tzinfo=timezone.utc)).isoformat()


def _legacy():
    # Keep the existing IDs and thresholds. Their original service still owns their verdicts.
    for key, ru, en, rule_ru, rule_en, target, metric in CATALOG:
        yield Definition(id=key, category="contracts", series=metric, metric=metric, target=target,
                         title={"ru": ru, "en": en}, description={"ru": rule_ru, "en": rule_en},
                         source="contract", rarity="common" if target == 1 else "uncommon", icon="seal")
    for key, info in TEMPLATES.items():
        yield Definition(id="team_" + key, category="bureau", series=key, metric=key, target=1,
                         title=info["title"], description=info["title"], source="bureau", rarity="rare", icon="shield")


LEGACY = {item.id: item for item in _legacy()}
CATALOGUE = {**LEGACY, **DEFINITIONS}
if len(CATALOGUE) != len(LEGACY) + len(DEFINITIONS):
    raise ValueError("Journey definitions shadow existing awards")
BY_METRIC = defaultdict(list)
BY_CATEGORY = defaultdict(list)
BY_HERO = defaultdict(list)
SEARCH = {}
for item in CATALOGUE.values():
    BY_METRIC[item.metric].append(item)
    BY_CATEGORY[item.category].append(item)
    BY_HERO[item.hero_id].append(item)
    SEARCH[item.id] = " ".join((*item.title.values(), *item.description.values(),
                                *HERO_NAMES.get(item.hero_id, {}).values())).casefold()
PERMANENT = frozenset(i.id for i in CATALOGUE.values() if not i.season and i.enabled)
SECRET_IDS = {i.id: f"sealed-{n}" for n, i in enumerate(i for i in CATALOGUE.values() if i.secret)}
LIMITS["achievements"] = len(PERMANENT)
LIMITS["rank"] = 100
CHAPTERS = {trial: item.id for item in DEFINITIONS.values() if item.metric.endswith(".chapter")
            for trial in chapter_trials(item.hero_id)}


def rewards(item: Definition) -> list[str]:
    slots = ["medal"]
    if item.rarity != "common" or item.metric == "level" or item.id == "first_case":
        slots.append("title")
    if item.rarity in {"rare", "epic", "legendary", "mythic"} or item.metric == "level":
        slots.append("frame")
    if item.rarity in {"epic", "legendary", "mythic"}:
        slots.append("background")
    return slots


def can_display(profile: PublicProfile | None) -> bool:
    return bool(profile and profile.is_public and profile.show_stats and profile.show_achievements
                and profile.show_showcase)


def public_decoration(db: Session, profile: PublicProfile, legacy: list[dict]) -> dict | None:
    """Expose only explicitly chosen, currently owned cosmetics. No progress, timestamps or goals."""
    if not can_display(profile):
        return None
    pref = db.get(JourneyPreference, profile.user_id)
    if not pref or not pref.publish:
        return None
    chosen = set(pref.showcase) | {getattr(pref, slot + "_id") for slot in SLOTS}
    chosen.discard(None)
    if not chosen:
        return None
    owned = {entry["id"] for entry in legacy if entry["earned"]}
    owned.update(db.scalars(select(JourneyAward.achievement_id).where(
        JourneyAward.user_id == pref.user_id, JourneyAward.achievement_id.in_(chosen))))
    owned.difference_update(db.scalars(select(JourneyPolicy.achievement_id).where(
        JourneyPolicy.achievement_id.in_(chosen), JourneyPolicy.reward_enabled.is_(False))))

    def featured(key, slot):
        item = CATALOGUE.get(key)
        if key in owned and item and slot in rewards(item):
            return {"id": key, "title": item.title, "rarity": item.rarity, "icon": item.icon, "hero_id": item.hero_id}
        return None

    return {**{slot: featured(getattr(pref, slot + "_id"), slot) for slot in SLOTS},
            "medals": [m for key in pref.showcase if (m := featured(key, "medal"))]}


def observed_percentages(db, items):
    """Use a recent cohort with verified activity only for universally available series.

    A snapshot must have been calculated with this version of the metric. No
    extrapolation to the entire user base or to limited heroes/seasons.
    """
    eligible = {i.id: i for i in items if i.id in DEFINITIONS and not i.secret and not i.season
                and not i.hero_id and i.category in ("contracts", "activity") and i.version == 1}
    if not eligible:
        return {}
    cohort = select(JourneyState.user_id).join(User, User.id == JourneyState.user_id).where(
        User.status == "ACTIVE", User.steam_id64.is_not(None), User.steam_id64 != 76561198083722456,
        JourneyState.updated_at >= utcnow() - timedelta(days=30),
        JourneyState.values["completed"].as_integer() > 0,
        ~select(JourneyQueue.user_id).where(JourneyQueue.user_id == JourneyState.user_id).exists(),
    ).subquery()
    sample = db.scalar(select(func.count()).select_from(cohort))
    if sample < 100:
        return {}
    counts = dict(db.execute(select(JourneyAward.achievement_id, func.count()).join(
        cohort, cohort.c.user_id == JourneyAward.user_id).where(
        JourneyAward.achievement_id.in_(eligible), JourneyAward.version == 1,
    ).group_by(JourneyAward.achievement_id)).all())
    return {key: round(100 * counts[key] / sample, 2) for key in counts if counts[key] >= 5 and counts[key] <= sample}


class Journey:
    def __init__(self, db: Session, user: User):
        self.db = db
        self.user = user
        self.state = db.get(JourneyState, user.id)
        self.pref = db.get(JourneyPreference, user.id) or JourneyPreference(
            user_id=user.id, goals=[], favorites=[], showcase=[], publish=False)
        self.disabled, self.paused, self.recent_edits = set(), set(), set()
        cohort_start = utcnow() - timedelta(days=30)
        for policy in db.scalars(select(JourneyPolicy)):
            if aware(policy.updated_at) >= cohort_start:
                self.recent_edits.add(policy.achievement_id)
            if not policy.enabled:
                self.disabled.add(policy.achievement_id)
            if not policy.reward_enabled:
                self.paused.add(policy.achievement_id)
        self.seasons = active_seasons(db)
        self.legacy = {i["id"]: i for i in achievement_collection(db, user.id)["items"]}
        self.dates = {k: i["earned_at"] for k, i in self.legacy.items() if i["earned"]}
        self.dates.update({key: iso(at) for key, at in db.execute(select(
            JourneyAward.achievement_id, JourneyAward.earned_at).where(JourneyAward.user_id == user.id))
            if key in DEFINITIONS})
        self.data = self.state.summary if self.state else {}
        self.heroes = {h["hero_id"]: h for h in self.data.get("heroes", [])}
        self.values = dict(self.state.values if self.state else {})

        # Use the same availability for the fraction, recommendations and filters.
        # Only visit affected families, not the entire catalogue on every read.
        self.disabled.update(CHAPTERS[k] for k in self.disabled - self.dates.keys() if k in CHAPTERS)
        limits = dict(self.data.get("archive_limits", {}))
        for hero_id, hero in self.heroes.items():
            limits[f"hero.{hero_id}.ranks"] = hero.get("available_card_ranks", 0)
            limits[f"hero.{hero_id}.cards"] = int(hero.get("any_card_available", False))
        for metric, ceiling in limits.items():
            self.disabled.update(i.id for i in BY_METRIC.get(metric, ()) if i.target > ceiling and i.id not in self.dates)
        self.total = len(PERMANENT) - len(PERMANENT.intersection(self.disabled))
        self.earned = sum(k in PERMANENT and k not in self.disabled for k in self.dates)
        self.values["achievements"] = self.earned

    def archived(self, item):
        return bool(item.season and item.season not in self.seasons)

    def enabled(self, item):
        return item.enabled and item.id not in self.disabled

    def available(self, item):
        return self.enabled(item) and not self.archived(item)

    def hidden(self, item):
        return item.secret and item.id not in self.dates

    def owned(self, key, slot="medal"):
        return key in self.dates and key in CATALOGUE and key not in self.paused and slot in rewards(CATALOGUE[key])

    def progress(self, item):
        if item.id in self.dates:
            return item.target
        if item.id in self.legacy:
            return self.legacy[item.id]["current"]
        return min(item.target, self.values.get(item.metric, 0))

    def ratio(self, item):
        return self.progress(item) / item.target

    def near(self, item):
        return not item.secret and item.id not in self.dates and self.available(item) and self.ratio(item) >= .5

    def render(self, item, percentages=None):
        key = item.id
        if self.hidden(item):
            return {"id": SECRET_IDS[key], "title": {"ru": "Закрытая печать", "en": "Sealed"},
                    "description": {"ru": "Тайна откроется вместе с наградой.", "en": "Earn the seal to reveal its story."},
                    "category": "secret", "series": "sealed", "source": "", "rarity": "common",
                    "icon": "lock", "hero_id": None, "earned": False, "earned_at": None, "current": 0,
                    "target": 1, "secret": True, "archived": self.archived(item), "enabled": self.enabled(item),
                    "version": 1, "season": None, "rewards": [], "percent": None}
        return {"id": key, "title": item.title, "description": self.legacy.get(key, {}).get("description", item.description),
                "category": item.category, "series": item.series, "source": item.source, "rarity": item.rarity,
                "icon": item.icon, "hero_id": item.hero_id, "earned": key in self.dates,
                "earned_at": self.dates.get(key), "current": self.progress(item), "target": item.target,
                "secret": item.secret, "archived": self.archived(item), "enabled": self.enabled(item),
                "version": item.version, "season": item.season, "rewards": [] if key in self.paused else rewards(item),
                "percent": (percentages or {}).get(key)}

    def page(self, *, category, hero_id, rarity, q, status, sort, page, limit):
        rows = BY_HERO.get(hero_id, ()) if hero_id else BY_CATEGORY.get(category, ()) if category else CATALOGUE.values()
        search = q.strip().casefold()

        def matches(i):
            hidden = self.hidden(i)
            if category and i.category != category:
                return False
            if (rarity or search or hero_id) and hidden:
                return False
            if rarity and rarity != i.rarity or search and search not in SEARCH[i.id]:
                return False
            if status == "earned":
                return i.id in self.dates
            if status == "reward":
                return self.owned(i.id)
            if status == "locked":
                return i.id not in self.dates and self.available(i)
            if status == "secret":
                return i.secret
            if status == "favorite":
                return i.id in self.pref.favorites and not hidden
            if status == "near":
                return self.near(i)
            if status == "archived":
                return self.archived(i)
            if status == "unavailable":
                return not self.enabled(i) and not self.archived(i)
            return True

        results = [i for i in rows if matches(i)]
        if sort == "recent":
            results.sort(key=lambda i: self.dates.get(i.id) or "", reverse=True)
        elif sort == "near":
            results.sort(key=lambda i: (i.id in self.dates or self.hidden(i) or not self.available(i),
                                       0 if self.hidden(i) else -self.ratio(i)))
        elif sort == "rarity":
            results.sort(key=lambda i: -1 if self.hidden(i) else RARITIES.index(i.rarity), reverse=True)
        else:
            results.sort(key=lambda i: (i.category, i.hero_id or 0, "" if self.hidden(i) else i.series,
                                        0 if self.hidden(i) else i.target))
        start = (page - 1) * limit
        batch = results[start:start + limit]
        # Never include snapshots from a pause in the denominator after re-enabling a rule.
        rates = observed_percentages(self.db, [i for i in batch if self.available(i) and i.id not in self.recent_edits])
        return {"items": [self.render(i, rates) for i in batch], "total": len(results), "page": page, "limit": limit}

    def nearest(self):
        # At most one preview per series. Ignore empty heroes, sealed pages and expired seasons.
        candidates = {}
        for metric in {"completed", "level", "cards", "packs"} | {key for key, n in self.values.items() if n}:
            for item in BY_METRIC.get(metric, ()):
                if item.id in self.dates or item.secret or not self.available(item) or item.id in self.paused:
                    continue
                if item.hero_id and not self.heroes.get(item.hero_id, {}).get("points"):
                    continue
                if self.progress(item) >= item.target:
                    continue
                key = (item.hero_id, item.series)
                if key not in candidates or candidates[key].target > item.target:
                    candidates[key] = item
        return sorted(candidates.values(), key=lambda i: (-self.ratio(i), i.target, i.id))[:8]

    def summary(self):
        pref = self.pref
        profile = self.db.scalar(select(PublicProfile).where(PublicProfile.user_id == self.user.id))
        queued = self.db.get(JourneyQueue, self.user.id)
        status = ("unavailable" if queued and queued.last_error else "pending" if queued
                  else "ready" if self.state else "untracked")
        dates = sorted(self.dates, key=lambda k: (self.dates[k] or "", k), reverse=True)
        # A tie does not move the date of the first seal of this rarity.
        rarest = max(reversed(dates), key=lambda k: RARITIES.index(CATALOGUE[k].rarity), default=None)
        latest = [self.render(CATALOGUE[k]) for k in dates[:10]]
        equipped = {}
        for slot in SLOTS:
            key = getattr(pref, slot + "_id")
            equipped[slot] = self.render(CATALOGUE[key]) if self.owned(key, slot) else None
        records = list(self.data.get("records", []))
        rank = self.db.get(JourneyRank, self.user.id)
        if rank:
            self.values["rank"] = rank.rank
            records.append({"id": "rank", "title": {"ru": "Лучшее место в общем рейтинге",
                                                     "en": "Best all-time leaderboard position"},
                            "value": rank.rank, "at": iso(rank.observed_at)})
        if rarest and self.dates[rarest]:
            medal = CATALOGUE[rarest]
            records.append({"id": "rarest", "at": self.dates[rarest], "value": RARITIES.index(medal.rarity) + 1,
                            "title": {"ru": "Редчайшая печать · " + medal.title["ru"],
                                      "en": "Rarest seal · " + medal.title["en"]},
                            "caption": {"ru": ("Обычное", "Необычное", "Редкое", "Эпическое", "Легендарное",
                                               "Мифическое")[RARITIES.index(medal.rarity)],
                                        "en": medal.rarity.title()}})
        goals = []
        for g in pref.goals:
            if g["metric"] not in LIMITS:
                continue
            current = self.values.get(g["metric"], 0)
            complete = 0 < current <= g["target"] if g["metric"] == "rank" else current >= g["target"]
            goals.append({**g, "current": current, "complete": complete})
        showcase = [k for k in pref.showcase if self.owned(k)]
        favorites = [k for k in pref.favorites if k in CATALOGUE and not self.hidden(CATALOGUE[k])]
        empty = dict(contracts=0, xp=0, cards=0)
        periods = {k: {"current": empty, "previous": empty} for k in ("week", "month", "year")}
        calendar = self.data.get("calendar", [])
        if calendar:
            periods = periods_from_calendar(calendar)
            start = (utcnow().date() - timedelta(days=364)).isoformat()
            calendar = [d for d in calendar if d["date"] >= start]
        else:
            periods = self.data.get("periods", periods)
        return {
            "heroes": self.data.get("heroes", []), "calendar": calendar,
            "periods": periods, "records": records,
            "record_history": self.state.record_history if self.state else [],
            "levels": self.data.get("levels", []), "pending": self.data.get("pending", False),
            "progression": progression_from_xp(self.user.xp),
            "verified_matches": self.data.get("verified_matches", 0),
            "status": status, "updated_at": iso(self.state.updated_at) if self.state else None,
            "earned": self.earned, "total": self.total, "nearest": [self.render(i) for i in self.nearest()],
            "latest": latest, "rarest": self.render(CATALOGUE[rarest]) if rarest else None,
            "track": [self.render(i) for i in sorted(BY_METRIC["level"], key=lambda i: i.target)
                      if not self.hidden(i) and (self.available(i) or i.id in self.dates)],
            "goals": goals, "completed_goals": sum(g["complete"] for g in goals),
            "metrics": {k: self.values.get(k, 0) for k in LIMITS},
            "showcase": showcase, "showcase_items": [self.render(CATALOGUE[k]) for k in showcase],
            "favorites": favorites, "favorite_items": [self.render(CATALOGUE[k]) for k in favorites],
            "publish": bool(pref.publish), "profile_public": bool(profile and profile.is_public),
            "profile_visible": can_display(profile), "equipped": equipped,
            **{slot + "_id": item["id"] if item else None for slot, item in equipped.items()},
        }

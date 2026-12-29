"""Journey v1. The existing contract and bureau awards keep their original IDs.

Each new condition is one threshold on an observed server metric. Families
are expanded once at import. Replaying a fact only visits its own family.
"""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Literal

from .hero_catalog import HERO_NAMES
from .journey_themes import THEMES

# V1 completion denominators are frozen. New heroes get their own journey
# without retroactively changing the city-wide feats.
ROSTER_V1 = frozenset({
    1, 2, 3, 4, 6, 7, 8, 10, 11, 12, 13, 14, 15, 16, 17, 18, 19, 20, 25, 27,
    31, 35, 50, 52, 58, 60, 63, 64, 65, 66, 67, 69, 72, 76, 77, 78, 79, 80,
    81, 84, 85, 86, 87, 88,
})
RANKS_V1 = ("F", "E", "D", "C", "B", "A", "S", "SS", "SSS")
MASTERY = (0, 3, 8, 15, 30, 50, 80, 120, 180, 300)
RARITIES = ("common", "uncommon", "rare", "epic", "legendary", "mythic")
Source = Literal["contract", "bureau", "contracts", "archive", "matches", "profile", "xp", "winter"]
Category = Literal["bureau", "contracts", "collection", "activity", "gameplay", "community",
                   "secret", "legendary", "mastery", "seasonal"]


@dataclass(frozen=True)
class Definition:
    id: str
    category: Category
    series: str
    metric: str
    target: int
    title: dict[str, str]
    description: dict[str, str]
    source: Source
    rarity: str
    icon: str
    hero_id: int | None = None
    secret: bool = False
    season: str | None = None
    version: int = 1
    enabled: bool = True


def active_seasons(db, now: datetime | None = None) -> set[str]:
    from ..winter_models import WINTER_SEASON, WinterEvent
    from .archive import aware
    from .winter import _windows

    event = db.get(WinterEvent, WINTER_SEASON)
    now = aware(now or datetime.now(timezone.utc))
    if (event and event.tree_enabled and aware(event.starts_at) <= now < aware(event.ends_at)
            and any(start <= now < end for start, end in _windows(event))):
        return {WINTER_SEASON}
    return set()


def _series(category: Category, source: Source, icon: str, metric: str, targets: tuple[int, ...],
            names: tuple[str, str], ru: str, en: str, *, grade=0, hero=None, enabled=True):
    key = f"hero.{hero}.{metric}" if hero is not None else metric
    for i, n in enumerate(targets):
        title, description = {}, {}
        for lang, name, rule in zip(("ru", "en"), names, (ru, en)):
            prefix = f"{HERO_NAMES[hero][lang]} · " if hero is not None else ""
            labels = name.split("|")
            label = labels[i] if len(labels) > 1 else name + (f" · {n}" if len(targets) > 1 else "")
            title[lang] = prefix + label
            description[lang] = prefix + rule.format(n)
        yield Definition(
            id=f"{key}.{n}", category=category, series=key, metric=key,
            target=n, title=title, description=description, source=source,
            rarity=RARITIES[min(5, grade + i)], icon=icon, hero_id=hero, enabled=enabled,
            secret=category == "secret", season="winter-2026" if source == "winter" else None,
        )


def _contracts():
    def cases(*args, **kw):
        return _series("contracts", "contracts", *args, **kw)

    # Counts of 1, 10, 50, hard 3, extreme 1 and rare 3 are existing awards.
    yield from cases("scroll", "completed", (25, 100, 250, 500, 1000),
                     ("Проверенный исполнитель|Ветеран контрактов|Человек дела|Контрактная машина|Тысяча обязательств",
                      "Trusted Agent|Contract Veteran|Agent of Action|Contract Machine|A Thousand Promises"),
                     "Выполните контрактов — {0}", "Complete {0} contracts", grade=1)
    yield from cases("seal", "hard", (1, 10, 25, 50, 100),
                     ("Испытание принято|Тяжёлое дело|Охотник за трудностями|Особый отдел|Невозможное возможно",
                      "Challenge Accepted|Tough Case|Challenge Hunter|Special Unit|Against All Odds"),
                     "Выполните сложных или экстремальных контрактов — {0}",
                     "Complete {0} hard or extreme contracts")
    yield from cases("seal", "extreme", (5, 25, 50), ("Высший допуск", "Top Clearance"),
                     "Выполните экстремальных контрактов — {0}", "Complete {0} extreme contracts", grade=2)
    yield from cases("gem", "rare", (10, 50, 100), ("Особая примета", "Distinguishing Mark"),
                     "Выполните редких или эпических контрактов — {0}", "Complete {0} rare or epic contracts", grade=2)
    for mode, ru, en in (("STANDARD", "Обычный", "Standard"), ("RANKED", "Рейтинговый", "Ranked"),
                         ("STREET_BRAWL", "Уличная драка", "Street Brawl")):
        yield from cases("scroll", f"mode.{mode}", (5, 25, 100), (ru, en),
                         f"Выполните контрактов в режиме «{ru}» — {{0}}", f"Complete {{0}} {en} contracts", grade=1)
    for key, icon, ru, en in (("combat", "swords", "Бой", "Combat"), ("support", "heart", "Поддержка", "Support"),
                              ("economy", "coin", "Экономика", "Economy"), ("survival", "shield", "Выживание", "Survival")):
        yield from cases(icon, key, (5, 25, 100), (ru, en),
                         f"Выполните контрактов категории «{ru}» — {{0}}", f"Complete {{0}} {en} contracts", grade=1)
    yield from cases("star", "all_modes", (25,), ("Универсальный агент", "Universal Agent"),
                     "Выполните по 25 контрактов в каждом из трёх режимов", "Complete 25 contracts in each of the three modes", grade=3)
    yield from cases("hero", "contract_heroes", (10, 20), ("Незнакомая территория|Мастер на все руки", "Unfamiliar Ground|All-Rounder"),
                     "Выполните контракты за разных героев — {0}", "Complete contracts as {0} different heroes", grade=2)
    yield from cases("shield", "streak", (5, 10, 25), ("Без права на ошибку|Холодный расчёт|Безупречный исполнитель",
                                                        "No Room for Error|Cold Calculation|Flawless Agent"),
                     "Выполните подряд подтверждённых контрактов — {0}", "Complete {0} verified contracts in a row", grade=2)
    yield from cases("calendar", "week_contracts", (25,), ("Контрактный марафон", "Contract Marathon"),
                     "Выполните 25 контрактов за календарную неделю UTC", "Complete 25 contracts in a calendar week (UTC)", grade=3)
    yield from cases("calendar", "month_contracts", (100,), ("Месяц работы", "A Month's Work"),
                     "Выполните 100 контрактов за календарный месяц UTC", "Complete 100 contracts in a calendar month (UTC)", grade=4)


def _archive():
    def cards(*args, **kw):
        return _series("collection", "archive", *args, **kw)

    yield from cards("card", "cards", (1, 10, 25, 50, 100, 200, 300),
                     ("Первая находка|Начало коллекции|Коллекционер|Архив оккультиста|Частный музей|Хранитель истории|Великое собрание",
                      "First Find|The Collection Begins|Collector|Occultist's Archive|Private Museum|History Keeper|Grand Collection"),
                     "Получите разных карточек героев — {0}", "Obtain {0} distinct hero cards")
    yield from cards("pack", "packs", (1, 10, 25, 50, 100),
                     ("Первый конверт|Распаковщик|Открытая почта|Охотник за сокровищами|Почтмейстер",
                      "First Pack|Unsealer|Open Mail|Treasure Hunter|Postmaster"),
                     "Откройте конвертов в основной коллекции — {0}", "Open {0} packs in the real collection")
    for grade, rank, ru, en in ((2, "S", "Редкий экземпляр", "Rare Specimen"),
                                (3, "SS", "Почти невозможное", "Nearly Impossible"),
                                (4, "SSS", "Святой Грааль", "Holy Grail")):
        yield from cards("gem", f"rank.{rank}", (1, 5, 10), (ru, en),
                         f"Получите разных карточек ранга {rank} — {{0}}", f"Obtain {{0}} distinct {rank} cards", grade=grade)
    yield from cards("gem", "high_cards", (10, 25, 50), ("Золотой фонд|Сокровищница|Королевская казна",
                                                          "Gold Reserve|Treasury|Royal Vault"),
                     "Получите разных карточек S, SS или SSS — {0}", "Obtain {0} distinct S, SS or SSS cards", grade=2)
    yield from cards("archive", "sets", (1, 5, 10, 20), ("Полное досье|Галерея героев|Великий куратор|Городской музей",
                                                            "Complete File|Hero Gallery|Grand Curator|City Museum"),
                     "Соберите все 9 постоянных рангов F–SSS для героев — {0}", "Collect all nine permanent F–SSS ranks for {0} heroes", grade=2)
    yield from cards("hero", "card_heroes", (5, 10, 20, len(ROSTER_V1)), ("Лица Нью-Йорка", "Faces of New York"),
                     "Получите карточки разных героев состава I — {0}", "Obtain cards of {0} different roster I heroes", grade=1)
    yield from cards("gem", "ranks", (9,), ("Радуга редкостей", "Rainbow of Rarities"),
                     "Получите каждый из девяти рангов F–SSS", "Obtain every rank from F through SSS", grade=3)
    yield from _series("legendary", "archive", "crown", "slots", (377, 396), ("Великий коллекционер|Музей Нью-Йорка",
                      "Grand Collector|Museum of New York"),
                      "Заполните {0} из 396 ячеек серии I (44 героя × 9 постоянных рангов)",
                      "Fill {0} of 396 series I slots (44 heroes × 9 permanent ranks)", grade=4)


def _activities():
    yield from _series("activity", "xp", "star", "xp", (1000, 5000, 10000, 50000, 100000, 1000000),
                       ("Первые шаги|Уверенный шаг|На пути к вершине|Большая дистанция|Неостановимый|Долгая дорога",
                        "First Steps|Steady Pace|On the Rise|Long Distance|Unstoppable|The Long Road"),
                       "Наберите {0} подтверждённого XP за контракты", "Earn {0} verified XP from contracts")
    yield from _series("activity", "xp", "medal", "level", (5, 10, 15, 20, 25, 30, 40, 50, 75, 100),
                       ("Новое лицо|Свой человек|На хорошем счету|Проверен временем|Опытный агент|Уполномоченный|Советник|Авторитет|Патриарх|Легенда города",
                        "New Face|One of Us|In Good Standing|Time-Tested|Experienced Agent|Commissioner|Advisor|Authority|Patriarch|City Legend"),
                       "Достигните уровня {0} за счёт подтверждённого XP контрактов", "Reach level {0} with verified contract XP")
    yield from _series("activity", "contracts", "calendar", "days", (7, 14, 30, 60, 100, 180, 365),
                       ("Постоянный гость|Узнаваемое лицо|Человек привычки|Стаж|Часть города|Местный житель|Старожил",
                        "Regular Visitor|Familiar Face|Habit Maker|Tenure|Part of the City|Local Resident|Old-Timer"),
                       "Выполняйте контракты в {0} разных дней UTC, перерывы допустимы",
                       "Complete contracts on {0} distinct UTC days, breaks allowed")
    yield from _series("community", "profile", "feather", "published", (1, 5, 10),
                       ("Художник города|Признанный автор|Куратор сообщества", "City Artist|Recognized Artist|Community Curator"),
                       "Добейтесь публикации своих карточек через модерацию — {0}",
                       "Have {0} of your cards published through moderation", grade=2)
    yield from _series("seasonal", "winter", "snow", "winter_contracts", (1, 3, 7, 12, 25),
                       ("Зимний контракт|Морозная печать|Звезда на ёлке|Двенадцать ночей|Северное сияние",
                        "Winter Contract|Frost Seal|Tree Topper|Twelve Nights|Northern Lights"),
                       "Внесите вклад в «Зимний ритуал 2026» — {0} контрактов",
                       "Contribute {0} contracts to Winter Ritual 2026")
    yield from _series("secret", "archive", "lock", "day_cards", (3,), ("Коллекционная лихорадка", "Collection Fever"),
                       "Получите три разные новые карточки за день UTC", "Obtain three distinct new cards in a UTC day", grade=2)
    yield from _series("secret", "contracts", "lock", "triple", (1,), ("Всё сходится", "It All Adds Up"),
                       "Выполните три контракта разных категорий в одном матче",
                       "Complete three contracts from different categories in one match", grade=3)
    yield from _series("secret", "contracts", "lock", "day_modes", (3,), ("По всему городу", "All Over Town"),
                       "Выполните контракт в каждом режиме в один день UTC",
                       "Complete a contract in each mode in the same UTC day", grade=3)
    yield from _series("secret", "contracts", "lock", "comeback", (1,), ("С возвращением", "Welcome Back"),
                       "Выполните контракт после перерыва в выполнении на 30 дней",
                       "Complete a contract after a 30-day break between completions", grade=2)
    yield from _series("secret", "contracts", "lock", "recovery", (1,), ("Поворот судьбы", "Turn of Fate"),
                       "Выполните контракт после двух подряд проверенных провалов",
                       "Complete a contract after two consecutive verified failures", grade=2)
    yield from _series("legendary", "contracts", "crown", "mastered", (10, len(ROSTER_V1)),
                       ("Мастер города|Грандмастер", "Master of the City|Grandmaster"),
                       "Достигните десятой ступени мастерства у героев состава I — {0}",
                       "Reach mastery tier 10 with {0} heroes from roster I", grade=4)


# Rule text and icon shared by the city and its hero-specific chapters.
MATCH_RULES = {
    "wins": ("Победите в матчах — {0}", "Win {0} matches", "medal"),
    "win_clean": ("Победите без смертей, набрав не менее 10 убийств и ассистов в сумме",
                  "Win without dying with at least 10 kills and assists combined", "shield"),
    "best_assists": ("Сделайте не менее {0} ассистов за матч", "Make at least {0} assists in a match", "heart"),
    "assists": ("Сделайте суммарно {0} ассистов", "Make {0} assists in total", "heart"),
    "damage": ("Нанесите суммарно {0} урона героям", "Deal {0} total hero damage", "swords"),
    "best_damage": ("Нанесите {0} урона героям за матч", "Deal {0} hero damage in one match", "swords"),
    "object_damage": ("Нанесите суммарно {0} урона объектам", "Deal {0} total objective damage", "seal"),
    "win_worth": ("Победите с итоговой стоимостью от {0}", "Win with at least {0} net worth", "coin"),
    "healing": ("Наберите {0} лечения по итогам матчей вне уличных драк",
                "Record {0} total healing outside Street Brawl", "heart"),
}

CONTRACT_RULES = {
    "combat": ("Выполните боевых контрактов — {0}", "Complete {0} combat contracts", "swords"),
    "support": ("Выполните контрактов поддержки — {0}", "Complete {0} support contracts", "heart"),
    "economy": ("Выполните экономических контрактов — {0}", "Complete {0} economy contracts", "coin"),
    "survival": ("Выполните контрактов на выживание — {0}", "Complete {0} survival contracts", "shield"),
    "winning_contracts": ("Выполните контрактов в победных матчах — {0}", "Complete {0} contracts in matches you win", "star"),
    "categories": ("Выполните контракт каждой из четырёх категорий", "Complete a contract in all four categories", "feather"),
}
for _key in ("combat", "support", "economy", "survival"):
    _ru, _en, _icon = CONTRACT_RULES[_key]
    CONTRACT_RULES["hard_" + _key] = (_ru + " (сложные или экстремальные)", _en + " (hard or extreme)", _icon)


def _gameplay():
    for key, targets, ru, en, grade in (
        ("wins", (1, 10, 50, 100, 500, 1000), "Победная поступь", "Victory March", 0),
        ("win_clean", (1,), "Идеальная работа", "Perfect Job", 3),
        ("best_assists", (10, 15, 20, 25), "Командный игрок", "Team Player", 1),
        ("assists", (50, 250, 1000), "Надёжное плечо", "Dependable Ally", 1),
        ("damage", (100000, 500000, 1000000), "Разрушитель", "Demolisher", 1),
        ("best_damage", (25000, 50000), "Залп", "Volley", 2),
        ("object_damage", (10000, 50000, 100000), "Осада", "Siege", 1),
        ("win_worth", (30000, 40000, 50000), "Душа команды", "Soul of the Team", 1),
        ("healing", (10000, 50000, 100000), "Ангел-хранитель", "Guardian Angel", 1),
    ):
        rule_ru, rule_en, icon = MATCH_RULES[key]
        yield from _series("gameplay", "matches", icon, key, targets, (ru, en), rule_ru, rule_en, grade=grade)
    yield from _series("gameplay", "matches", "hero", "winning_heroes", (10, 20, len(ROSTER_V1)),
                       ("Универсальный боец|Мастер адаптации|Весь город", "Versatile Fighter|Master of Adaptation|The Whole City"),
                       "Победите за разных героев состава I — {0}", "Win with {0} different heroes from roster I", grade=2)
    # No ordered kill events or team economy snapshots in normalized facts.
    yield from _series("gameplay", "matches", "swords", "first_blood", (1, 10), ("Первая кровь", "First Blood"),
                       "Первое убийство матча в {0} играх. Отключено до появления проверяемой последовательности убийств.",
                       "First Blood in {0} games. Disabled until verified kill order is available.", enabled=False)
    yield from _series("gameplay", "matches", "shield", "reversal", (1,), ("Возвращение из ада", "Back from Hell"),
                       "Победите после отставания на 10 000 душ. Отключено до появления истории командной экономики.",
                       "Win after a 10,000-soul deficit. Disabled until team economy history is available.", enabled=False)


def _hero(hero: int):
    def badge(*args, **kw):
        return _series("mastery", *args, hero=hero, **kw)

    yield from badge("contracts", "hero", "contracts", (1, 5, 10, 25, 50, 100, 250),
                     ("Знакомство|Первые уроки|Уверенная рука|Специалист|Мастер своего дела|Ветеран|Преданность",
                      "Introduction|First Lessons|Steady Hand|Specialist|Master of the Craft|Veteran|Devotion"),
                     "Выполните контрактов за героя — {0}", "Complete {0} contracts as this hero")
    yield from badge("contracts", "seal", "hard", (1, 10, 50),
                     ("Первое испытание|Безупречное мастерство|Высшая школа", "First Trial|Flawless Mastery|Higher Calling"),
                     "Выполните сложных или экстремальных контрактов за героя — {0}",
                     "Complete {0} hard or extreme contracts as this hero", grade=2)
    yield from badge("archive", "card", "cards", (1,), ("Первая иллюстрация", "First Illustration"),
                     "Получите карточку героя", "Obtain a card of this hero")
    yield from badge("archive", "archive", "ranks", (5, 9), ("Хранитель образа|Полное досье", "Portrait Keeper|Full File"),
                     "Соберите {0} из 9 постоянных рангов героя F–SSS", "Collect {0} of this hero’s 9 permanent F–SSS ranks", grade=2)
    yield from badge("contracts", "crown", "level", (9, 10), ("Истинный мастер|Воплощение героя", "True Master|Avatar"),
                     "Достигните ступени мастерства {0}", "Reach mastery tier {0}", grade=4)
    if hero in THEMES:
        *trials, capstone = THEMES[hero]
        for index, (key, n, ru, en) in enumerate(trials):
            source = "matches" if key in MATCH_RULES else "contracts"
            rule_ru, rule_en, icon = (MATCH_RULES if source == "matches" else CONTRACT_RULES)[key]
            yield from badge(source, icon, key, (n,), (ru, en), rule_ru, rule_en, grade=2 + index // 2)
        yield from badge("contracts", "medal", "chapter", (4,), capstone,
                         "Пройдите четыре личных испытания героя — " + ", ".join(t[2] for t in trials),
                         "Complete this hero’s four trials — " + ", ".join(t[3] for t in trials), grade=4)


def _catalog():
    yield from _contracts()
    yield from _archive()
    yield from _activities()
    yield from _gameplay()
    for hero in HERO_NAMES:
        yield from _hero(hero)


DEFINITIONS: dict[str, Definition] = {}
BY_METRIC: dict[str, list[Definition]] = defaultdict(list)
for _definition in _catalog():
    if _definition.id in DEFINITIONS:
        raise ValueError(f"Duplicate Journey achievement {_definition.id}")
    DEFINITIONS[_definition.id] = _definition
    BY_METRIC[_definition.metric].append(_definition)

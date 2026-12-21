"""Local display names and stable archive keys for the supported Deadlock roster.

Source: https://api.deadlock-api.com/v1/assets/heroes?language=english and
?language=russian, 2026-12-21. Corresponding Valve minimap_image_webp portraits
are compressed locally in frontend/public/assets/heroes/<id>.webp. No requests
to the provider are made when a player opens a private dossier.
"""

HERO_NAMES = {
    1: {"en": "Infernus", "ru": "Инфернус"},
    2: {"en": "Seven", "ru": "Семь"},
    3: {"en": "Vindicta", "ru": "Виндикта"},
    4: {"en": "Lady Geist", "ru": "Леди Гайст"},
    6: {"en": "Abrams", "ru": "Абрамс"},
    7: {"en": "Wraith", "ru": "Тень"},
    8: {"en": "McGinnis", "ru": "Макгиннис"},
    10: {"en": "Paradox", "ru": "Парадокс"},
    11: {"en": "Dynamo", "ru": "Динамо"},
    12: {"en": "Kelvin", "ru": "Кельвин"},
    13: {"en": "Haze", "ru": "Пелена"},
    14: {"en": "Holliday", "ru": "Холлидей"},
    15: {"en": "Bebop", "ru": "Бибоп"},
    16: {"en": "Calico", "ru": "Калико"},
    17: {"en": "Grey Talon", "ru": "Серый Коготь"},
    18: {"en": "Mo & Krill", "ru": "Мо и Мелкий"},
    19: {"en": "Shiv", "ru": "Заточка"},
    20: {"en": "Ivy", "ru": "Плющик"},
    25: {"en": "Warden", "ru": "Дозорный"},
    27: {"en": "Yamato", "ru": "Ямато"},
    31: {"en": "Lash", "ru": "Хлыст"},
    35: {"en": "Viscous", "ru": "Вязкус"},
    50: {"en": "Pocket", "ru": "Карман"},
    52: {"en": "Mirage", "ru": "Мираж"},
    58: {"en": "Vyper", "ru": "Гадюка"},
    60: {"en": "Sinclair", "ru": "Синклер"},
    63: {"en": "Mina", "ru": "Мина"},
    64: {"en": "Drifter", "ru": "Скиталец"},
    65: {"en": "Venator", "ru": "Венатор"},
    66: {"en": "Victor", "ru": "Виктор"},
    67: {"en": "Paige", "ru": "Пейдж"},
    69: {"en": "The Doorman", "ru": "Швейцар"},
    72: {"en": "Billy", "ru": "Билли"},
    76: {"en": "Graves", "ru": "Грейвс"},
    77: {"en": "Apollo", "ru": "Аполлон"},
    78: {"en": "Deadman Danny", "ru": "Дохлый Дэнни"},
    79: {"en": "Rem", "ru": "Дрём"},
    80: {"en": "Silver", "ru": "Сильвер"},
    81: {"en": "Celeste", "ru": "Селеста"},
    84: {"en": "Rat King", "ru": "Крысиный король"},
    85: {"en": "Solomon", "ru": "Соломон"},
    86: {"en": "Violet", "ru": "Виолетта"},
    87: {"en": "Nurse Harrow", "ru": "Сестра Хэрроу"},
    88: {"en": "Baba", "ru": "Буся"},
}

# Archive slugs are persisted. A future display-name change must preserve these keys.
HERO_KEYS = {
    hero_id: names["en"].lower().replace(" & ", "-").replace(" ", "-")
    for hero_id, names in HERO_NAMES.items()
}
HEROES = {
    HERO_KEYS[hero_id]: names["en"]
    for hero_id, names in sorted(HERO_NAMES.items(), key=lambda item: item[1]["en"])
}

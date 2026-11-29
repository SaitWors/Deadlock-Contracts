"""Seeded Soul Archive simulation against the repository's default daily pool."""
from argparse import ArgumentParser
from collections import Counter, defaultdict
from fractions import Fraction
import json
from pathlib import Path
from random import Random
from statistics import mean

from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.db import Base
from app.services import archive_packs, pack_rules, souls
from app.services.archive_seed import seed_archive_cards
from app.services.arena_catalog_repair import retire_arena_placeholders
from app.services.battle_catalog import seed_battle_catalogue
from scripts.ci_original_archive_fixture import seed_original_archive_fixture


HORIZONS = (7, 30, 90, 365)
# Starting share of the pool by rank, chance of a daily successful case, old copies.
PROFILES = {
    "new": (0.00, 0.25, 0),
    "beginner": (0.15, 0.30, 0),
    "active": (0.45, 0.65, 0),
    "veteran": (0.82, 0.75, 0),
    "common_complete": (0.35, 0.60, 0),
    "complete": (1.00, 0.75, 0),
    "historical_duplicates": (0.60, 0.50, 117),
    "free_only": (0.00, 0.00, 0),
    "daily_case": (0.00, 1.00, 0),
}


def default_pool():
    engine = create_engine("sqlite+pysqlite://")
    Base.metadata.create_all(engine)
    with Session(engine) as db:
        seed_archive_cards(db)
        seed_battle_catalogue(db)
        retire_arena_placeholders(db)
        seed_original_archive_fixture(db)
        archive_packs.seed_pack_v2(db)
        db.flush()
        pool = archive_packs._daily_pool(db, metadata_only=True)
        if not pool:
            raise RuntimeError("No seeded daily pool. Supply a validated pool with --pack-config.")
        return pool[1].config


def rank_odds(config):
    if config.get("rule_version") == pack_rules.RULE_VERSION:
        return [pack_rules.slot_odds(slot) for slot in config["slots"]]
    return [archive_packs.rank_odds(config["entries"])] * config["draws"]


def fully_duplicate_return(config, values, price):
    distribution = {0: Fraction(1)}
    for slot in rank_odds(config):
        next_distribution = defaultdict(Fraction)
        for total, probability in distribution.items():
            for row in slot:
                next_distribution[total + values[row["rank"]]] += probability * Fraction(row["weight"], row["total_weight"])
        distribution = next_distribution
    return float(sum(total * p for total, p in distribution.items())), float(sum(
        chance for total, chance in distribution.items() if total > price
    ))


def simulate(config, profile, rng):
    price, case_reward, values = souls.POLICIES[souls.DEFAULT_VERSION]
    coverage, activity, historical = PROFILES[profile]
    ranks = {row["card_id"]: row["rank"] for row in config["entries"]}
    seen = {card_id for card_id, rank in ranks.items()
            if rng.random() < (1 if profile == "common_complete" and rank in pack_rules.RANKS[:6] else coverage)}
    wallet = 0
    if historical:
        available = [card_id for card_id in ranks if card_id in seen]
        if available:
            wallet = sum(values[ranks[rng.choice(available)]] for _ in range(historical))
    issued, spent, paid, duplicate, drawn, profitable, limit_days = wallet, 0, 0, 0, 0, 0, 0

    def open_pack():
        nonlocal duplicate, drawn
        compensation = 0
        for card_id, _ in pack_rules.draw_free_pack(config, seen, rng.randrange):
            drawn += 1
            if card_id in seen:
                duplicate += 1
                compensation += values[ranks[card_id]]
            seen.add(card_id)
        return compensation

    for day in range(1, HORIZONS[-1] + 1):
        daily = open_pack() + (case_reward if rng.random() < activity else 0)
        wallet += daily
        issued += daily
        if wallet >= price:
            wallet -= price
            spent += price
            paid += 1
            refund = open_pack()
            issued += refund
            wallet += refund
            profitable += int(refund > price)
            limit_days += int(wallet >= price)
        if day in HORIZONS:
            yield {
                "day": day, "issued": issued, "spent": spent, "paid": paid, "balance": wallet,
                "coverage_pct": 100 * len(seen) / len(ranks), "duplicate_pct": 100 * duplicate / drawn,
                "profitable": profitable, "limit_days": limit_days,
            }


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--seed", type=int, default=20261129)
    parser.add_argument("--players", type=int, default=128)
    parser.add_argument("--pack-config", type=Path, help="Optional sanitized archive_pack_versions.config JSON")
    args = parser.parse_args()
    if args.players < 1:
        parser.error("--players must be positive")
    config = json.loads(args.pack_config.read_text()) if args.pack_config else default_pool()
    price, _, values = souls.POLICIES[souls.DEFAULT_VERSION]
    expected, chance = fully_duplicate_return(config, values, price)
    print("Pool source: " + ("supplied configuration" if args.pack_config else "CI artwork fixtures with the repository's default daily preset"))
    print(f'{config["title"]} | {config["draws"]} slots | {len(config["entries"])} designs | seed={args.seed}')
    print(f"Fully duplicated pack: {expected:.3f} Souls ({100 * expected / price:.2f}% of price), P(return > price)={100 * chance:.3f}%")
    for name, slots in (("ordinary", ["ORDINARY"]), ("5 ordinary", ["ORDINARY"] * 5),
                        ("4 ordinary + B+", ["ORDINARY"] * 4 + ["B_PLUS"])):
        expected, chance = fully_duplicate_return({"rule_version": pack_rules.RULE_VERSION, "slots": slots}, values, price)
        print(f"{name}: {expected:.3f} Souls, P(return > price)={100 * chance:.3f}%")
    print("profile,day,players,mean_issued,mean_paid,mean_balance,coverage_pct,duplicate_pct,total_issued,total_spent,profitable_paid_pct,mean_days_wallet_still_afforded_after_buy")
    totals = Counter()
    for index, profile in enumerate(PROFILES):
        groups = defaultdict(list)
        for player in range(args.players):
            rng = Random(args.seed + index * args.players + player)
            for row in simulate(config, profile, rng):
                groups[row["day"]].append(row)
        for day, rows in groups.items():
            measures = [mean(row[key] for row in rows) for key in
                        ("issued", "paid", "balance", "coverage_pct", "duplicate_pct")]
            issued, spent, paid, profitable = [sum(row[key] for row in rows) for key in
                                             ("issued", "spent", "paid", "profitable")]
            totals[day, "issued"] += issued
            totals[day, "spent"] += spent
            totals[day, "paid"] += paid
            values_csv = ",".join(f"{measure:.2f}" for measure in measures)
            limit_days = mean(row["limit_days"] for row in rows)
            print(f"{profile},{day},{len(rows)},{values_csv},{issued},{spent},{100 * profitable / max(1, paid):.3f},{limit_days:.2f}")
    for day in HORIZONS:
        print(f"Total day {day}: issued={totals[day, 'issued']} spent={totals[day, 'spent']} paid={totals[day, 'paid']}")


if __name__ == "__main__":
    main()

from collections import Counter

import pytest

from app.services import pack_rules


def test_protected_legacy_keeps_rank_weights_and_tries_each_design():
    config = {"draws": 4, "entries": [
        {"card_id": "f-old", "rank": "F", "weight": 2},
        {"card_id": "f-new", "rank": "F", "weight": 1},
        {"card_id": "a-new", "rank": "A", "weight": 7},
    ]}

    def pick(rank_ticket):
        return lambda size: rank_ticket if size == 10 else 0

    # Exhaustively check each ticket even though filtering removes weight from F.
    assert Counter(pack_rules.draw_free_pack(config, {"f-old"}, pick(ticket))[0][0]
                   for ticket in range(10)) == {"f-new": 3, "a-new": 7}
    assert [card_id for card_id, _ in pack_rules.draw_free_pack(config, {"f-old"}, pick(0))] == [
        "f-new", "f-old", "f-old", "f-old",
    ]
    assert [card_id for card_id, _ in pack_rules.draw_free_pack(config, set(), pick(0))] == [
        "f-old", "f-new", "f-old", "f-old",
    ]


@pytest.mark.parametrize("rank", pack_rules.RANKS)
def test_protected_v2_never_promotes_and_preserves_hero_weights(rank):
    entries = [
        {"card_id": "left-old", "hero": "a", "rank": rank, "weight": 3},
        {"card_id": "left-new-1", "hero": "a", "rank": rank, "weight": 3},
        {"card_id": "left-new-2", "hero": "a", "rank": rank, "weight": 3},
        {"card_id": "right-new", "hero": "b", "rank": rank, "weight": 1},
    ]
    config = {"rule_version": pack_rules.RULE_VERSION, "slots": ["ORDINARY"], "entries": entries}
    rank_ticket = sum(pack_rules.SLOT_WEIGHTS["ORDINARY"][:pack_rules.RANKS.index(rank)])

    def pick(hero_ticket):
        return lambda size: rank_ticket if size == 10_000 else hero_ticket if size == 4 else 0

    for ticket in range(4):
        chosen, draw = pack_rules.draw_free_pack(config, {"left-old"}, pick(ticket))[0]
        assert draw["rank"] == rank
        assert chosen == ("right-new" if ticket == 3 else "left-new-1")


def test_protected_v2_preserves_special_slots_and_avoids_in_pack_duplicates():
    config = {"rule_version": pack_rules.RULE_VERSION, "slots": ["B_PLUS"] * 3, "entries": [
        {"card_id": "f", "hero": "a", "rank": "F", "weight": 1},
        {"card_id": "b1", "hero": "a", "rank": "B", "weight": 1},
        {"card_id": "b2", "hero": "a", "rank": "B", "weight": 1},
    ]}
    draws = pack_rules.draw_free_pack(config, {"b1", "b2"}, lambda size: 0)
    assert [card_id for card_id, _ in draws] == ["b1", "b2", "b1"]
    assert all(draw["rank"] == "B" for _, draw in draws)
    assert [card_id for card_id, _ in pack_rules.draw_free_pack(config, None, lambda size: 0)] == ["b1"] * 3

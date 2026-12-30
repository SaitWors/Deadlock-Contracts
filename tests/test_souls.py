from datetime import datetime, timezone
from uuid import uuid4

from sqlalchemy import select

from app.models import ArchiveCard, ArchiveItem, ArchiveLedger, ArchiveOperation
from app.services import archive_packs
from test_archive_packs import owner, pack, published
from test_daily_pack import claim
from test_player_community import community


URL = "/api/archive/souls"
ADMIN = "/api/owner/archive/souls"


def flags(client, **changes):
    state = client.get(ADMIN).json()["policy"]
    result = client.patch(ADMIN + "/policy", json={"revision": state["revision"], **changes})
    assert result.status_code == 200, result.text
    return result.json()


def quote(client, **selection):
    return client.post(URL + "/extract/preview", json=selection)


def extract(client, preview, request_key=None, **selection):
    return client.post(URL + "/extract", json={
        **selection, "quote": preview, "request_key": request_key or str(uuid4()),
    })


def wallet(client):
    return client.get(URL).json()


def buy(client, request_key=None, **changes):
    offer = client.get(URL + "/envelope").json()
    return client.post(URL + "/envelope", json={
        "request_key": request_key or str(uuid4()), "expected_price": offer["price"],
        "policy_revision": offer["policy_revision"], "pack_version": offer["pack_version"] or str(uuid4()),
        "claim_day": offer["claim_day"], **changes,
    })


def test_wallet_defaults_to_zero_and_owner_controls_are_protected(community, owner):
    factory, player = community
    uid, client = player()
    with factory() as db:
        db.add(ArchiveLedger(user_id=uid, reason="CIPHER", source="old", delta=900))
        db.commit()
    assert wallet(client)["balance"] == 0
    assert not any(wallet(client)["features"].values())
    assert client.get(ADMIN).status_code == 403
    assert client.patch(ADMIN + "/policy", json={"revision": 1, "extraction_enabled": True}).status_code == 403
    assert quote(client).status_code == 409
    flags(owner[1], extraction_enabled=True)
    assert wallet(client)["features"] == {"extraction": True, "envelopes": False, "rewards": False}


def test_historical_daily_copies_use_receipt_rank_and_are_idempotent(community, owner):
    factory, player = community
    uid, client = player()
    card = published(factory, "F")
    pack(owner[1], card, draws=4)
    receipt = claim(client).json()
    flags(owner[1], extraction_enabled=True)
    with factory() as db:
        db.get(ArchiveCard, card).rank = "B"
        db.commit()
    selection = {"design_id": card, "quantity": 2}
    preview = quote(client, **selection).json()
    assert preview["amount"] == 10 and preview["count"] == 2
    key = str(uuid4())
    result = extract(client, preview["quote"], key, **selection)
    assert result.status_code == 200, result.text
    assert result.json()["balance_after"] == 10
    assert extract(client, preview["quote"], key, **selection).json() == result.json()
    assert extract(client, preview["quote"], key, design_id=card, quantity=1).status_code == 409
    assert extract(client, preview["quote"], **selection).status_code == 409
    assert wallet(client)["balance"] == 10
    assert client.get(URL + "/history").json()["items"][0]["delta"] == 10
    assert client.get("/api/archive/requests/" + key).json()["operation"] == result.json()
    with factory() as db:
        assert sorted(db.scalars(select(ArchiveItem.state).where(ArchiveItem.user_id == uid))) == [
            "OWNED", "OWNED", "RECYCLED", "RECYCLED",
        ]
        assert db.get(ArchiveOperation, receipt["id"]).result["items"] == receipt["items"]
    final = quote(client, design_id=card).json()
    assert final["count"] == 1
    assert extract(client, final["quote"], design_id=card).status_code == 200
    assert quote(client, design_id=card).status_code == 409


def test_rare_selection_and_extra_envelope_are_separate_from_daily(community, owner, monkeypatch):
    factory, player = community
    _, client = player()
    card = published(factory, "SSS")
    pack(owner[1], card, draws=2)
    flags(owner[1], extraction_enabled=True, envelopes_enabled=True)
    monkeypatch.setattr(archive_packs, "utcnow", lambda: datetime(2026, 11, 29, 23, 59, tzinfo=timezone.utc))
    first = claim(client).json()
    assert quote(client).status_code == 409
    assert quote(client, include_rare=True, exclude_design_ids=[card]).status_code == 409
    preview = quote(client, include_rare=True).json()
    assert preview["amount"] == 250
    assert buy(client).status_code == 409
    assert extract(client, preview["quote"], include_rare=True).status_code == 200
    offer = client.get(URL + "/envelope").json()
    assert offer["available"] and offer["price"] == 200
    assert buy(client, expected_price=199).status_code == 409
    payload = {"request_key": str(uuid4()), "expected_price": offer["price"],
               "policy_revision": offer["policy_revision"], "pack_version": offer["pack_version"],
               "claim_day": offer["claim_day"]}
    second = client.post(URL + "/envelope", json=payload).json()
    assert second["kind"] == "SOULS_PACK"
    assert second["collection"] == {"before": 1, "after": 1}
    assert client.get(f"/api/archive/openings/{second['id']}").json() == {"operation": second}
    assert second["id"] != first["id"] and second["balance_after"] == 50
    assert len(second["items"]) == len(first["items"])
    assert buy(client).status_code == 409
    monkeypatch.setattr(archive_packs, "utcnow", lambda: datetime(2026, 11, 30, tzinfo=timezone.utc))
    assert client.post(URL + "/envelope", json=payload).json() == second
    assert client.get("/api/archive/daily-pack").json()["available"]
    assert client.get(URL + "/envelope").json()["operation_id"] is None


def _confirmed_case(factory, user_id, stamp, *, mode="STANDARD", outcome="COMPLETED", provider="deadlock_api", final=True):
    from app.models import Evaluation, Match
    from test_player_community import contract

    with factory() as db:
        option = contract(db, user_id, mode=mode, status=outcome, reward=False)
        option.board.board_date = stamp.date()
        option.board.attempts_used = 3
        option.settled_at = stamp
        match = Match(external_match_id=uuid4().int % (1 << 60), provider=provider,
                      mode_classifier_version="fixture", is_final=final)
        db.add(match)
        db.flush()
        evaluation = Evaluation(assignment_id=option.id, match_id=match.id, revision=1,
                                status=outcome, evaluator_version="fixture", explanation="fixture")
        db.add(evaluation)
        db.flush()
        option.final_evaluation_id = evaluation.id
        db.commit()
        return option.board_id, option.id


def test_case_reward_uses_confirmed_utc_day_and_can_be_reversed(community, owner, monkeypatch):
    from datetime import timedelta
    from app.models import OutboxEvent
    from app.services import souls
    from app.worker import dispatch_outbox

    factory, player = community
    uid, client = player()
    start = datetime(2026, 11, 29, 23, 45, tzinfo=timezone.utc)
    monkeypatch.setattr(souls, "utcnow", lambda: start)
    flags(owner[1], rewards_enabled=True)
    previous = _confirmed_case(factory, uid, start - timedelta(days=1))
    earliest = _confirmed_case(factory, uid, start + timedelta(minutes=1))
    later = _confirmed_case(factory, uid, start + timedelta(minutes=2), mode="RANKED")
    mock = _confirmed_case(factory, uid, start + timedelta(days=1), mode="RANKED", provider="mock")
    provisional = _confirmed_case(factory, uid, start + timedelta(days=1), final=False)
    next_day = _confirmed_case(factory, uid, start + timedelta(days=1), mode="STREET_BRAWL")
    with factory() as db:
        for board_id, option_id in (previous, later, earliest, mock, provisional, next_day):
            db.add(OutboxEvent(event_type="assignment.settled", aggregate_id=option_id, payload={
                "assignment_id": option_id, "user_id": uid, "board_id": board_id,
                "status": "COMPLETED", "reward_xp": 50,
            }))
        db.commit()
        while dispatch_outbox(db):
            pass
    assert wallet(client)["balance"] == 30
    assert client.get(f"/api/boards/{earliest[0]}/completion").json()["souls_reward"] == 15
    assert "souls_reward" not in client.get(f"/api/boards/{later[0]}/completion").json()
    correction = ADMIN + f"/cases/{earliest[0]}/correct"
    assert client.post(correction, json={"reason": "Cancelled match result"}).status_code == 403
    first = owner[1].post(correction, json={"reason": "Cancelled match result"}).json()
    assert first["delta"] == -15
    assert owner[1].post(correction, json={"reason": "Cancelled match result"}).json() == first
    assert wallet(client)["balance"] == 15
    assert "souls_reward" not in client.get(f"/api/boards/{earliest[0]}/completion").json()


def test_extraction_rejects_stale_previews_and_untrusted_provenance(community, owner):
    from app.models import ArchiveFavorite, ArchiveShowcase

    factory, player = community
    uid, client = player()
    _, stranger = player()
    design = published(factory, "C")
    pack(owner[1], design, draws=2)
    flags(owner[1], extraction_enabled=True)
    receipt = claim(client).json()
    item_id = receipt["items"][0]["id"]
    assert quote(stranger, item_id=item_id).status_code == 409
    assert quote(client, item_id=item_id, scope="SANDBOX").status_code == 422
    assert quote(client, item_id=item_id, amount=90).status_code == 422
    first = quote(client, item_id=item_id).json()
    assert first["amount"] == 15
    with factory() as db:
        db.add(ArchiveFavorite(user_id=uid, card_id=design))
        db.add(ArchiveShowcase(user_id=uid, card_ids=[design]))
        operation, _ = archive_packs.begin(db, uid, "OWNER_CARD", uuid4(), {}, scope="REAL")
        manual = archive_packs.finish(db, operation, items=archive_packs.issue(db, operation, [db.get(ArchiveCard, design)]))
    assert quote(client, item_id=manual["items"][0]["id"]).status_code == 409
    assert extract(client, first["quote"], item_id=item_id).status_code == 409
    fresh = quote(client, item_id=item_id).json()
    token = client.headers.pop("X-CSRF-Token")
    assert extract(client, fresh["quote"], item_id=item_id).status_code == 403
    client.headers["X-CSRF-Token"] = token
    flags(owner[1], duplicate_protection=False)
    assert extract(client, fresh["quote"], item_id=item_id).status_code == 409
    with factory() as db:
        db.get(ArchiveCard, design).status = "ARCHIVED"
        db.commit()
    assert quote(client, item_id=item_id).status_code == 409
    with factory() as db:
        assert db.get(ArchiveItem, item_id).state == "OWNED"
        assert db.get(ArchiveFavorite, (uid, design))
        assert db.get(ArchiveShowcase, uid).card_ids == [design]
        assert not db.scalars(select(ArchiveOperation).where(ArchiveOperation.kind == "SOUL_EXTRACTION")).all()


def test_envelope_rolls_back_debit_and_grant_before_commit(community, owner, monkeypatch):
    import pytest
    from app.services import souls
    from app.soul_models import SoulLedgerEntry

    factory, player = community
    uid, client = player()
    cid = published(factory, "F")
    pack(owner[1], cid)
    flags(owner[1], envelopes_enabled=True)
    with factory() as db:
        souls.add_entry(db, uid, "EXTRACTION", str(uuid4()), 199, "souls-v1", data={"ranks": {}})
        db.commit()
    assert buy(client).json()["detail"] == "SOUL_DAILY_REQUIRED"
    claim(client)
    assert buy(client).json()["detail"] == "SOUL_INSUFFICIENT_BALANCE"
    with factory() as db:
        souls.add_entry(db, uid, "EXTRACTION", str(uuid4()), 1, "souls-v1", data={"ranks": {}})
        db.commit()
    key = str(uuid4())
    with monkeypatch.context() as patch:
        def interrupt(*args, **kwargs):
            raise RuntimeError("test: delivery interrupted")
        patch.setattr(souls, "finish_receipt", interrupt)
        with pytest.raises(RuntimeError, match="delivery interrupted"):
            buy(client, key)
    with factory() as db:
        assert len(db.scalars(select(ArchiveItem).where(ArchiveItem.user_id == uid)).all()) == 2
        assert db.scalar(select(SoulLedgerEntry.id).where(SoulLedgerEntry.kind == "ENVELOPE")) is None
        assert db.scalar(select(ArchiveOperation.id).where(ArchiveOperation.kind == "SOULS_PACK")) is None
    assert wallet(client)["balance"] == 200
    paid = buy(client, key)
    assert paid.status_code == 200
    assert paid.json()["balance_after"] == 0
    assert len(paid.json()["items"]) == 2
    assert client.get(URL + "/envelope").json()["operation_id"] == paid.json()["id"]

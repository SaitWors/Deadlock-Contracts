from __future__ import annotations

import json
import os
from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session

from app import security
from app.db import SessionLocal
from app.main import app
from app.models import (
    BoardOption,
    CompanionDevice,
    CompanionMatchEvidence,
    Evaluation,
    Job,
    Match,
    MatchParticipant,
    OutboxEvent,
    RewardLedgerEntry,
    User,
)
from app.services.companion import create_pairing, match_resolver_key, record_snapshot
from app.services.gep_settlement import GEP_INTEGRITY_CLIENT_ATTESTED
from app.services.match_tracker import recent_tracked_matches, recover_tracked_match


@pytest.fixture
def client():
    with TestClient(app, client=("127.0.0.51", 50000)) as browser:
        yield browser


def paired(client, account_id, version="0.5.2-alpha.22"):
    steam_id64 = 76561197960265728 + account_id
    with SessionLocal() as db:
        user = User(
            steam_id64=steam_id64,
            account_id=account_id,
            display_name=f"Tracker QA {account_id}",
        )
        db.add(user)
        db.flush()
        user_id = user.id
        code, _ = create_pairing(db, user)

    origin = {"Origin": "www.overwolf.com://deadlockcontracts"}
    claim = client.post(
        "/api/companion/pairing/claim",
        headers=origin,
        json={
            "code": code,
            "device_id": f"tracker-qa-{account_id}",
            "version": version,
        },
    )
    assert claim.status_code == 200
    return (
        user_id,
        steam_id64,
        {**origin, "Authorization": "Bearer " + claim.json()["token"]},
    )


def tracker(client, headers):
    response = client.get("/api/desktop/v1/bootstrap", headers=headers)
    assert response.status_code == 200, response.json()
    assert response.headers["Cache-Control"] == "private, no-store"
    payload = response.json()
    assert "match_tracker_v1" in payload["desktop_features"]
    assert payload["match_tracker"]["request_id"] == response.headers["X-Request-ID"]
    return {entry["match_id"]: entry for entry in payload["match_tracker"]["items"]}


def heartbeat(client, headers, steam_id, match_id, event, *, clock=120, client_id=None):
    response = client.post(
        "/api/companion/heartbeat",
        headers=headers,
        json={
            "game_running": True,
            "game_mode": {"match_mode": "Street Brawl", "game_mode": "Brawl"},
            "match_id": match_id,
            "match_clock_s": clock,
            "steam_id64": str(steam_id),
            "version": "0.5.2-alpha.22",
            "event_type": event,
            "client_event_id": client_id or f"tracker-{event}-{match_id}",
        },
    )
    assert response.status_code == 200, response.json()
    return response.headers["X-Request-ID"]


def provider_match(db, match_id, account_id, *, mode="STREET_BRAWL"):
    now = datetime.now(timezone.utc)
    match = Match(
        external_match_id=match_id,
        provider="deadlock_api",
        game_match_mode=mode,
        scoring_status="SCORED",
        mode_classifier_version="test",
        integrity_status="SERVER_VERIFIED",
        settlement_source="DEADLOCK_API",
        is_final=True,
        started_at=now - timedelta(minutes=10),
        ended_at=now,
    )
    db.add(match)
    db.flush()
    db.add(
        MatchParticipant(match_id=match.id, account_id=account_id, hero_id=24, won=True)
    )
    return match.id


def test_tracker_reports_own_receipt_provider_outcome_and_credited_xp(client):
    owner_id, steam_id, headers = paired(client, 1905000)
    _, _, other_headers = paired(client, 1905001)
    match_id, other_id = 990009101, 990009102
    heartbeat(client, headers, steam_id, match_id, "match_started")
    received_request_id = heartbeat(client, headers, steam_id, match_id, "match_ended")
    entry = tracker(client, headers)[str(match_id)]
    assert entry["status"] == "PROCESSING"
    assert entry["source"] == "OVERWOLF_GEP"
    assert entry["detected_at"] and entry["accepted_at"] and entry["retry_at"]
    assert entry["request_id"] == received_request_id
    assert entry["xp"] is None and entry["outcome"] is None

    with SessionLocal() as db:
        internal_id = provider_match(db, match_id, 1905000)
        provider_match(db, other_id, 1905001)
        job = db.scalar(
            select(Job).where(
                Job.idempotency_key == match_resolver_key(owner_id, match_id)
            )
        )
        job.status = "DONE"
        job.last_error = "SENSITIVE_INTERNAL_TEXT_REDACTED"
        db.commit()

    entries = tracker(client, headers)
    verified = entries[str(match_id)]
    assert str(other_id) not in entries and str(match_id) not in tracker(
        client, other_headers
    )
    assert verified["status"] == "NO_CONTRACT"
    assert verified["source"] == "DEADLOCK_API"
    assert verified["hero_id"] == 24 and verified["outcome"] == "WIN"
    assert verified["started_at"] and verified["ended_at"]
    assert verified["accepted_at"] == entry["accepted_at"]
    exported = json.dumps(verified)
    assert "SENSITIVE_INTERNAL_TEXT_REDACTED" not in exported
    assert owner_id not in exported and str(steam_id) not in exported

    boot = client.get("/api/desktop/v1/bootstrap", headers=headers).json()
    board = next(
        item for item in boot["boards"] if item["game_match_mode"] == "STREET_BRAWL"
    )
    option_id = board["options"][0]["id"]
    lock = client.post(
        "/api/desktop/v1/boards/lock",
        headers=headers,
        json={"mode": "STREET_BRAWL", "option_ids": [option_id]},
    )
    assert lock.status_code == 200
    credit_time = datetime.now(timezone.utc) + timedelta(seconds=20)
    with SessionLocal() as db:
        option = db.get(BoardOption, option_id)
        evaluation = Evaluation(
            assignment_id=option_id,
            match_id=internal_id,
            status="COMPLETED",
            evaluator_version="test",
            explanation="verified",
        )
        db.add(evaluation)
        db.flush()
        option.final_evaluation_id = evaluation.id
        option.reward_xp = 80
        db.add(
            OutboxEvent(
                event_type="assignment.settled",
                aggregate_id=option_id,
                run_after=credit_time,
                payload={
                    "user_id": owner_id,
                    "assignment_id": option_id,
                    "match_id": internal_id,
                },
            )
        )
        db.commit()

    pending = tracker(client, headers)[str(match_id)]
    assert pending["contract_result"] == {
        "completed": 1,
        "failed": 0,
        "under_review": 0,
        "pending": 0,
    }
    assert pending["diagnostics"]["status_code"] == "REWARDS_PENDING"
    assert pending["retry_at"] == credit_time.isoformat()
    assert pending["xp"] is None

    with SessionLocal() as db:
        db.add(
            RewardLedgerEntry(
                user_id=owner_id,
                source_type="assignment",
                source_id=option_id,
                delta=80,
                balance_after=80,
            )
        )
        db.commit()

    credited = tracker(client, headers)[str(match_id)]
    assert credited["status"] == "REWARDED"
    assert credited["xp"] == 80 and credited["retry_at"] is None


def test_recovery_requires_accepted_owner_proof_and_preserves_a_single_resolver(client):
    owner_id, steam_id, headers = paired(client, 1905002)
    _, _, other_headers = paired(client, 1905003)
    valid, incomplete = 990009201, 990009202
    heartbeat(client, headers, steam_id, valid, "match_ended")
    heartbeat(client, headers, steam_id, incomplete, "match_ended", clock=0)

    with SessionLocal() as db:
        exact_key = match_resolver_key(owner_id, valid)
        db.delete(db.scalar(select(Job).where(Job.idempotency_key == exact_key)))
        db.commit()

    entries = tracker(client, headers)
    assert entries[str(valid)]["can_recover"] is True
    assert entries[str(incomplete)]["can_recover"] is False
    assert (
        entries[str(incomplete)]["diagnostics"]["status_code"]
        == "INSUFFICIENT_TERMINAL_PROOF"
    )
    route = f"/api/desktop/v1/matches/{valid}/recover"
    assert client.post(route).status_code == 401
    assert client.post(route, headers=other_headers).status_code == 404
    assert (
        client.post(
            f"/api/desktop/v1/matches/{incomplete}/recover", headers=headers
        ).status_code
        == 404
    )
    assert (
        client.post(
            "/api/desktop/v1/matches/9223372036854775808/recover", headers=headers
        ).status_code
        == 422
    )

    queued = client.post(route, headers=headers)
    assert queued.status_code == 200 and queued.json()["queued"] is True
    assert queued.json()["request_id"] == queued.headers["X-Request-ID"]
    repeated = client.post(route, headers=headers)
    assert repeated.json()["queued"] is False
    assert repeated.json()["retry_at"] == queued.json()["retry_at"]
    assert tracker(client, headers)[str(valid)]["can_recover"] is False

    with SessionLocal() as db:
        jobs = list(db.scalars(select(Job).where(Job.idempotency_key == exact_key)))
        assert len(jobs) == 1
        jobs[0].status = "FAILED"
        jobs[0].attempts = jobs[0].max_attempts
        db.commit()

    heartbeat(
        client, headers, steam_id, valid, "match_ended", client_id="replayed-terminal"
    )
    assert client.post(route, headers=headers).json()["queued"] is False
    exhausted = tracker(client, headers)[str(valid)]
    assert exhausted["status"] == "FAILED"
    assert exhausted["diagnostics"]["provider_attempts"] == 144
    assert exhausted["diagnostics"]["status_code"] == "PROVIDER_ATTEMPTS_EXHAUSTED"
    assert exhausted["retry_at"] is None


def test_tracker_recovery_uses_valid_receipt_after_device_change(client):
    owner_id, steam_id, headers = paired(client, 1905006)
    match_id = 990009401
    with SessionLocal() as db:
        owner = db.get(User, owner_id)
        old_device = CompanionDevice(
            user_id=owner_id,
            device_id="tracker-old-device",
            token_hash=uuid4().hex,
            version="0.5.2-alpha.22",
        )
        db.add(old_device)
        db.commit()
        record_snapshot(
            db,
            old_device,
            owner,
            game_running=True,
            steam_id64=steam_id,
            phase="PostGame",
            game_mode_raw="Standard",
            match_id=match_id,
            gep_version=None,
            version=old_device.version,
            session_ended_at=datetime.now(timezone.utc).isoformat(),
            session_end_reason=" Phase_PostGame ",
            match_clock_s=240,
        )
        old_device.revoked_at = datetime.now(timezone.utc)
        resolver = select(Job).where(
            Job.idempotency_key == match_resolver_key(owner_id, match_id)
        )
        db.delete(db.scalars(resolver).one())
        db.commit()
        old_id = old_device.id

    route = f"/api/desktop/v1/matches/{match_id}/recover"
    original = tracker(client, headers)[str(match_id)]
    assert original["accepted_at"]
    assert original["can_recover"] is False
    assert client.post(route, headers=headers).status_code == 404

    heartbeat(client, headers, steam_id, match_id, "match_ended")
    with SessionLocal() as db:
        db.delete(db.scalars(resolver).one())
        db.commit()

    current = tracker(client, headers)[str(match_id)]
    assert current["accepted_at"] == original["accepted_at"]
    assert current["can_recover"] is True
    assert client.post(route, headers=headers).json()["queued"] is True
    with SessionLocal() as db:
        assert db.scalars(resolver).one().payload["device_id"] != old_id


def test_heartbeat_match_id_must_fit_storage(client):
    _, steam_id, headers = paired(client, 1905007)
    payload = {"steam_id64": str(steam_id), "match_id": str(2**63)}
    response = client.post("/api/companion/heartbeat", headers=headers, json=payload)
    assert response.status_code == 422
    heartbeat(client, headers, steam_id, 2**63 - 1, "match_started")
    assert str(2**63 - 1) in tracker(client, headers)


def test_pending_gep_finalization_has_no_provider_wait_or_reward(client):
    owner_id, steam_id, headers = paired(client, 1905004)
    match_id = 990009301
    now = datetime.now(timezone.utc)
    with SessionLocal() as db:
        device = db.scalar(
            select(CompanionDevice).where(CompanionDevice.user_id == owner_id)
        )
        evidence = CompanionMatchEvidence(
            user_id=owner_id,
            device_id=device.id,
            external_match_id=match_id,
            game_match_mode="STANDARD",
            steam_id64=steam_id,
            hero_id=6,
            evidence_schema_version=9,
            integrity_status=GEP_INTEGRITY_CLIENT_ATTESTED,
            server_finalized_at=now,
        )
        db.add(evidence)
        db.flush()
        db.add(
            Job(
                type="settle_gep_match",
                user_id=owner_id,
                idempotency_key="tracker-isolated-accepted-gep",
                payload={"evidence_id": evidence.id, "external_match_id": match_id},
                run_after=now + timedelta(seconds=20),
            )
        )
        db.commit()
    pending = tracker(client, headers)[str(match_id)]
    assert pending["source"] == "OVERWOLF_GEP" and pending["status"] == "PROCESSING"
    assert pending["hero_id"] == 6 and pending["mode"] == "STANDARD"
    assert pending["accepted_at"] == now.isoformat()
    assert pending["diagnostics"]["status_code"] == "VERIFYING_CONTRACTS"
    assert pending["retry_at"] and pending["xp"] is None and pending["outcome"] is None


def test_legacy_bootstrap_never_queries_match_tracker(client, monkeypatch):
    rate_ips = []
    rate_identities = security._rate_identities

    def track_rate_identities(bucket, ip, headers):
        rate_ips.append(ip)
        return rate_identities(bucket, ip, headers)

    monkeypatch.setattr(security, "_rate_identities", track_rate_identities)
    _, _, headers = paired(client, 1905005, version="0.5.2-alpha.21")

    def unexpected_tracker_query(*args, **kwargs):
        pytest.fail("Legacy client should skip tracker queries")

    monkeypatch.setattr("app.main.recent_tracked_matches", unexpected_tracker_query)
    response = client.get("/api/desktop/v1/bootstrap", headers=headers)
    assert response.status_code == 200
    assert "match_tracker" not in response.json()
    assert "match_tracker_v1" not in response.json()["desktop_features"]

    assert set(rate_ips) == {"127.0.0.51"}


def test_postgres_match_tracker_scopes_receipts_and_recovers_exactly_once():
    url = os.getenv("MATCH_VERIFICATION_TEST_DATABASE_URL")
    if not url:
        pytest.skip("Set MATCH_VERIFICATION_TEST_DATABASE_URL for the PostgreSQL test")
    assert make_url(url).get_backend_name() == "postgresql"

    first_account = 1_000_000_000 + uuid4().int % 500_000_000
    match_id = 1_000_000_000 + uuid4().int % 500_000_000
    now = datetime.now(timezone.utc)
    engine = create_engine(url)
    try:
        with engine.connect() as connection:
            transaction = connection.begin()
            try:
                # The service commits normally; the enclosing transaction keeps
                # those commits confined to a savepoint in the migrated test DB.
                with Session(
                    bind=connection, join_transaction_mode="create_savepoint"
                ) as db:
                    owner = User(
                        account_id=first_account,
                        steam_id64=76561197960265728 + first_account,
                        display_name="PostgreSQL tracker owner",
                    )
                    other = User(
                        account_id=first_account + 1,
                        steam_id64=76561197960265729 + first_account,
                        display_name="PostgreSQL tracker other account",
                    )
                    db.add_all((owner, other))
                    db.flush()
                    device = CompanionDevice(
                        user_id=owner.id,
                        device_id=f"pg-tracker-{uuid4().hex}",
                        token_hash=uuid4().hex,
                        version="0.5.2-alpha.22",
                    )
                    db.add(device)
                    db.commit()

                    payload = {
                        "game_running": True,
                        "steam_id64": owner.steam_id64,
                        "phase": "PostGame",
                        "game_mode_raw": {
                            "match_mode": "Street Brawl",
                            "game_mode": "Brawl",
                        },
                        "match_id": match_id,
                        "gep_version": "311.0.0",
                        "version": device.version,
                        "event_type": "heartbeat",
                        "match_clock_s": 120,
                        "session_ended_at": now.isoformat(),
                        "session_end_reason": "phase_postgame",
                        "request_id": "a" * 24,
                        "client_event_id": "pg-tracker-terminal-receipt",
                    }
                    record_snapshot(db, device, owner, **payload)
                    record_snapshot(
                        db,
                        device,
                        owner,
                        **{
                            **payload,
                            "match_id": match_id + 1,
                            "steam_id64": other.steam_id64,
                            "client_event_id": "pg-tracker-mismatched-steam",
                        },
                    )
                    resolver_key = match_resolver_key(owner.id, match_id)
                    original = db.scalars(
                        select(Job).where(Job.idempotency_key == resolver_key)
                    ).one()
                    db.delete(original)
                    db.commit()

                    (receipt,) = recent_tracked_matches(db, owner, now)["items"]
                    assert (
                        receipt["match_id"] == str(match_id)
                        and receipt["can_recover"] is True
                    )
                    assert receipt["request_id"] == payload["request_id"]
                    assert recent_tracked_matches(db, other, now)["items"] == []
                    for account, requested_id in (
                        (other, match_id),
                        (owner, match_id + 1),
                    ):
                        with pytest.raises(HTTPException) as denied:
                            recover_tracked_match(db, account, requested_id, now)
                        assert denied.value.status_code == 404

                    queued = recover_tracked_match(db, owner, match_id, now)
                    assert queued["queued"] is True and queued["retry_at"]
                    resolver = db.scalars(
                        select(Job).where(Job.idempotency_key == resolver_key)
                    ).one()
                    assert resolver.type == "resolve_companion_match_auto"
                    assert resolver.payload["external_match_id"] == match_id
                    resolver.attempts = 4
                    db.commit()

                    record_snapshot(db, device, owner, **payload)
                    repeated = recover_tracked_match(db, owner, match_id, now)
                    assert repeated == {**queued, "queued": False}
                    resolver = db.scalars(
                        select(Job).where(Job.idempotency_key == resolver_key)
                    ).one()
                    assert resolver.attempts == 4
                    owner_ids = (owner.id, other.id)
            finally:
                transaction.rollback()
            assert (
                connection.scalars(select(User.id).where(User.id.in_(owner_ids))).all()
                == []
            )
    finally:
        engine.dispose()

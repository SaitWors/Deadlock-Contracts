from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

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
from app.services.companion import create_pairing, match_resolver_key
from app.services.gep_settlement import GEP_INTEGRITY_CLIENT_ATTESTED


@pytest.fixture
def client():
    with TestClient(app) as browser:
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
    _, _, headers = paired(client, 1905005, version="0.5.2-alpha.21")

    def unexpected_tracker_query(*args, **kwargs):
        pytest.fail("Legacy client should skip tracker queries")

    monkeypatch.setattr("app.main.recent_tracked_matches", unexpected_tracker_query)
    response = client.get("/api/desktop/v1/bootstrap", headers=headers)
    assert response.status_code == 200
    assert "match_tracker" not in response.json()
    assert "match_tracker_v1" not in response.json()["desktop_features"]

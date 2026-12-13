from __future__ import annotations

import re
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from typing import Any

from fastapi import HTTPException
from sqlalchemy import and_, func, or_, select
from sqlalchemy.orm import Session, load_only

from ..config import settings
from ..models import (
    BoardMatchCandidate,
    BoardOption,
    CompanionDevice,
    CompanionEvent,
    CompanionMatchEvidence,
    ContractBoard,
    Evaluation,
    Job,
    Match,
    MatchParticipant,
    OutboxEvent,
    RewardLedgerEntry,
    User,
)
from .boards import GAME_MODES
from .companion import (
    _gep_managed_direct_settlement,
    _register_direct_match_job,
    aware,
    match_resolver_key,
    terminal_snapshot,
)
from .gep_settlement import GEP_INTEGRITY_CLIENT_ATTESTED, GEP_SETTLEMENT_SOURCE
from .progression import TRUSTED_REWARD_SOURCES

MATCH_TRACKER_MIN_VERSION = "0.5.2-alpha.22"
MATCH_TRACKER_LIMIT = 12


def tracker_request_id(value: str | None) -> str | None:
    return (
        value
        if isinstance(value, str) and re.fullmatch(r"[a-f0-9]{24}", value)
        else None
    )


def _iso(value: datetime | None) -> str | None:
    value = aware(value)
    return value.astimezone(timezone.utc).isoformat() if value else None


def _receipt_time(value: Any) -> datetime | None:
    if not isinstance(value, str):
        return None
    try:
        timestamp = datetime.fromisoformat(value)
    except ValueError:
        return None
    return timestamp if timestamp.tzinfo else None


def _receipt_filter(owner: User):
    return and_(
        CompanionEvent.user_id == owner.id,
        CompanionEvent.external_match_id > 0,
        CompanionEvent.payload["identity_ok"].as_boolean().is_(True),
        or_(
            CompanionEvent.event_type.in_(("match_started", "match_ended")),
            CompanionEvent.payload["session"]["end_reason"]
            .as_string()
            .in_(("match_end", "phase_postgame")),
        ),
    )


def _terminal_receipt(receipt: CompanionEvent) -> bool:
    session = receipt.payload.get("session") or {}
    return terminal_snapshot(
        event_type=receipt.event_type,
        match_clock_s=session.get("match_clock_s"),
        session_ended_at=session.get("ended_at"),
        session_end_reason=session.get("end_reason"),
    )


def _trusted_match_source(match: Match | None) -> str | None:
    if match is None or not match.is_final:
        return None
    if match.provider == "deadlock_api" and match.integrity_status == "SERVER_VERIFIED":
        return "DEADLOCK_API"
    if (
        settings.client_match_settlement_enabled
        and match.settlement_source == GEP_SETTLEMENT_SOURCE
        and match.integrity_status == GEP_INTEGRITY_CLIENT_ATTESTED
    ):
        return "OVERWOLF_GEP"
    return None


def _participant_scope(owner: User):
    filters = [MatchParticipant.account_id == owner.account_id]
    if owner.steam_id64 is not None:
        filters.append(
            or_(
                MatchParticipant.steam_id64 == owner.steam_id64,
                MatchParticipant.steam_id64.is_(None),
            )
        )
    return and_(*filters)


def _recoverable_receipt(
    receipt: CompanionEvent | None,
    origin: CompanionDevice | None,
    owner: User,
    match: Match | None,
    job: Job | None,
    now: datetime,
) -> bool:
    return bool(
        settings.companion_ingest_enabled
        and receipt is not None
        and origin is not None
        and origin.revoked_at is None
        and origin.user_id == owner.id
        and aware(receipt.created_at)
        >= now - timedelta(days=settings.companion_event_retention_days)
        and _terminal_receipt(receipt)
        and _trusted_match_source(match) is None
        and job is None
        and not _gep_managed_direct_settlement(origin, owner)
    )


def recover_tracked_match(
    db: Session, owner: User, match_id: int, now: datetime
) -> dict[str, Any]:
    # The normal heartbeat locks the same owner before checking evidence and
    # inserting the same resolver key. Recovery and lost-ACK replays serialize.
    db.execute(
        select(User.id).where(User.id == owner.id).with_for_update()
    ).scalar_one()
    receipts = db.scalars(
        select(CompanionEvent)
        .join(CompanionDevice, CompanionDevice.id == CompanionEvent.device_id)
        .where(
            _receipt_filter(owner),
            CompanionEvent.external_match_id == match_id,
            CompanionEvent.created_at
            >= now - timedelta(days=settings.companion_event_retention_days),
            CompanionDevice.user_id == owner.id,
            CompanionDevice.revoked_at.is_(None),
        )
        .order_by(CompanionEvent.created_at, CompanionEvent.id)
    )
    receipt = next((event for event in receipts if _terminal_receipt(event)), None)
    if receipt is None:
        raise HTTPException(404, "Accepted terminal event not found")
    job = db.scalar(
        select(Job).where(Job.idempotency_key == match_resolver_key(owner.id, match_id))
    )
    if job is not None:
        return {
            "match_id": str(match_id),
            "queued": False,
            "retry_at": _iso(job.run_after) if job.status == "PENDING" else None,
        }
    match = db.scalar(
        select(Match)
        .join(MatchParticipant)
        .where(Match.external_match_id == match_id, _participant_scope(owner))
    )
    gep_already_accepted = db.scalar(
        select(CompanionMatchEvidence.id).where(
            CompanionMatchEvidence.user_id == owner.id,
            CompanionMatchEvidence.external_match_id == match_id,
            CompanionMatchEvidence.integrity_status == GEP_INTEGRITY_CLIENT_ATTESTED,
            CompanionMatchEvidence.server_finalized_at.is_not(None),
        )
    )
    origin = db.get(
        CompanionDevice, receipt.device_id, with_for_update=True, populate_existing=True
    )
    if gep_already_accepted or not _recoverable_receipt(
        receipt, origin, owner, match, job, now
    ):
        raise HTTPException(409, "Match is not eligible for recovery")
    job = _register_direct_match_job(
        db,
        device=origin,
        user=owner,
        mode=receipt.game_match_mode,
        match_id=match_id,
        identity_ok=True,
    )
    if job is None:
        raise HTTPException(409, "Match is not eligible for recovery")
    db.commit()
    return {"match_id": str(match_id), "queued": True, "retry_at": _iso(job.run_after)}


def _contract_facts(
    db: Session, owner: User, matches: list[str]
) -> dict[str, dict[str, Any]]:
    if not matches:
        return {}
    candidates = db.execute(
        select(BoardMatchCandidate.match_id, BoardMatchCandidate.status)
        .join(ContractBoard)
        .where(
            ContractBoard.user_id == owner.id, BoardMatchCandidate.match_id.in_(matches)
        )
    )
    by_match = defaultdict(
        lambda: {
            "statuses": {},
            "captured": False,
            "pending_options": set(),
            "review_options": set(),
            "credited": {},
            "expected": set(),
            "outbox": [],
            "evaluation_job": None,
        }
    )
    for match_id, candidate_status in candidates:
        if candidate_status == "CAPTURED":
            by_match[match_id]["captured"] = True

    bound_options = db.execute(
        select(BoardOption.bound_match_id, BoardOption.id, BoardOption.status)
        .join(ContractBoard)
        .where(
            ContractBoard.user_id == owner.id,
            BoardOption.bound_match_id.in_(matches),
            BoardOption.selected.is_(True),
            BoardOption.status.in_(("VERIFYING", "REVIEW_REQUIRED")),
        )
    )
    for match_id, assignment_id, status in bound_options:
        key = "review_options" if status == "REVIEW_REQUIRED" else "pending_options"
        by_match[match_id][key].add(assignment_id)

    evaluators = db.scalars(
        select(Job)
        .options(load_only(Job.match_id, Job.status, Job.run_after, Job.updated_at))
        .join(ContractBoard, ContractBoard.id == Job.board_id)
        .where(
            ContractBoard.user_id == owner.id,
            Job.match_id.in_(matches),
            Job.type == "evaluate_match",
            Job.status.in_(("PENDING", "RUNNING")),
        )
        .order_by(Job.updated_at.desc())
    )
    for evaluator in evaluators:
        facts = by_match[evaluator.match_id]
        if facts["evaluation_job"] is None:
            facts["evaluation_job"] = evaluator

    attempts = db.execute(
        select(Evaluation, BoardOption)
        .options(
            load_only(
                Evaluation.id,
                Evaluation.match_id,
                Evaluation.assignment_id,
                Evaluation.revision,
                Evaluation.status,
                Evaluation.created_at,
            ),
            load_only(
                BoardOption.id, BoardOption.final_evaluation_id, BoardOption.reward_xp
            ),
        )
        .join(BoardOption, BoardOption.id == Evaluation.assignment_id)
        .join(ContractBoard, ContractBoard.id == BoardOption.board_id)
        .where(
            ContractBoard.user_id == owner.id,
            Evaluation.match_id.in_(matches),
            BoardOption.selected.is_(True),
        )
        .order_by(Evaluation.revision.desc())
    ).all()
    granted_assignments = {}
    seen = set()
    for evaluation, assignment in attempts:
        key = (evaluation.match_id, assignment.id)
        if key in seen:
            continue
        seen.add(key)
        facts = by_match[evaluation.match_id]
        facts["statuses"][assignment.id] = (evaluation.status, evaluation.created_at)
        if (
            evaluation.status == "COMPLETED"
            and assignment.final_evaluation_id == evaluation.id
            and assignment.reward_xp > 0
        ):
            facts["expected"].add(assignment.id)
            granted_assignments[assignment.id] = evaluation.match_id

    if granted_assignments:
        credits = db.scalars(
            select(RewardLedgerEntry).where(
                RewardLedgerEntry.user_id == owner.id,
                RewardLedgerEntry.source_id.in_(granted_assignments),
                RewardLedgerEntry.source_type.in_(TRUSTED_REWARD_SOURCES),
                RewardLedgerEntry.asset == "XP",
                RewardLedgerEntry.delta > 0,
            )
        )
        for credit in credits:
            facts = by_match[granted_assignments[credit.source_id]]
            facts["credited"].setdefault(credit.source_id, []).append(
                (credit.delta, credit.created_at)
            )
        deliveries = db.scalars(
            select(OutboxEvent).where(
                OutboxEvent.aggregate_id.in_(granted_assignments),
                OutboxEvent.event_type == "assignment.settled",
                OutboxEvent.payload["user_id"].as_string() == owner.id,
                OutboxEvent.published_at.is_(None),
            )
        )
        for delivery in deliveries:
            facts = by_match[granted_assignments[delivery.aggregate_id]]
            if delivery.aggregate_id not in facts["credited"]:
                facts["outbox"].append(delivery)
    return by_match


def _contract_result(
    facts: dict[str, Any], *, trusted: bool
) -> dict[str, int] | None:
    if not facts:
        return None
    statuses = [status for status, _ in facts["statuses"].values()]
    reviewed = {
        assignment
        for assignment, (status, _) in facts["statuses"].items()
        if status in ("UNVERIFIABLE", "REVIEW_REQUIRED")
    }
    under_review = len(reviewed | facts["review_options"])
    pending = max(len(facts["pending_options"]), int(facts["captured"]))
    # Historical evaluations can outlive a change of trusted match provider.
    if not trusted and not (under_review or pending):
        return None
    return {
        "completed": statuses.count("COMPLETED") if trusted else 0,
        "failed": statuses.count("FAILED") if trusted else 0,
        "under_review": under_review,
        "pending": pending,
    }


def _status(
    match,
    source,
    participant,
    terminal,
    receipt,
    job,
    gep_evidence,
    gep_job,
    facts,
    result,
    can_recover,
    eligible_board,
):
    if result and result["under_review"]:
        return "REVIEW_REQUIRED", "VERIFYING_CONTRACTS", None
    if source and participant:
        if match.game_match_mode not in GAME_MODES:
            return "FAILED", "UNSUPPORTED_MODE", None
        if match.scoring_status != "SCORED" or participant.scoring_status not in (
            None,
            "SCORED",
        ):
            return "FAILED", "MATCH_NOT_SCORED", None
        evaluator = facts.get("evaluation_job")
        if (result and result["pending"]) or evaluator:
            return (
                "PROCESSING",
                "VERIFYING_CONTRACTS",
                evaluator.run_after
                if evaluator and evaluator.status == "PENDING"
                else None,
            )
        if facts and facts["expected"] - facts["credited"].keys():
            if any(delivery.dead_lettered_at for delivery in facts["outbox"]):
                return "FAILED", "REWARD_DELIVERY_FAILED", None
            upcoming = min(
                (delivery.run_after for delivery in facts["outbox"]), default=None
            )
            return "PROVIDER_VERIFIED", "REWARDS_PENDING", upcoming
        if facts and facts["credited"]:
            return "REWARDED", None, None
        if facts and facts["statuses"]:
            return "PROVIDER_VERIFIED", None, None
        if job is not None and job.status in ("PENDING", "RUNNING"):
            return (
                "PROCESSING",
                "VERIFYING_CONTRACTS",
                job.run_after if job.status == "PENDING" else None,
            )
        if eligible_board or match.started_at is None:
            return "PROVIDER_VERIFIED", None, None
        return "NO_CONTRACT", "NO_ELIGIBLE_CONTRACT", None
    if job is not None:
        if job.status in ("PENDING", "RUNNING"):
            return (
                "PROCESSING",
                "WAITING_FOR_PROVIDER",
                job.run_after if job.status == "PENDING" else None,
            )
        if job.status == "FAILED":
            return "FAILED", "PROVIDER_ATTEMPTS_EXHAUSTED", None
    if gep_evidence:
        if gep_job and gep_job.status == "FAILED":
            return "FAILED", "SETTLEMENT_ATTEMPTS_EXHAUSTED", None
        if not gep_job or gep_job.status == "DONE":
            return "RECORDED", "NO_VERIFIABLE_DATA", None
        return (
            "PROCESSING",
            "WAITING_FOR_PROVIDER"
            if settings.provider == "deadlock_api"
            else "VERIFYING_CONTRACTS",
            gep_job.run_after if gep_job.status == "PENDING" else None,
        )
    if match is not None and match.game_match_mode not in GAME_MODES and match.is_final:
        return "FAILED", "UNSUPPORTED_MODE", None
    if terminal:
        return "MATCH_ENDED", "RECOVERY_AVAILABLE" if can_recover else None, None
    if receipt and receipt.event_type != "match_started":
        return "RECORDED", "INSUFFICIENT_TERMINAL_PROOF", None
    return (
        "RECORDED",
        "WAITING_FOR_TERMINAL_EVENT" if receipt else "NO_VERIFIABLE_DATA",
        None,
    )


def recent_tracked_matches(
    db: Session,
    owner: User,
    now: datetime,
    request_id: str | None = None,
) -> dict[str, Any]:
    recent_receipts = db.scalars(
        select(CompanionEvent.external_match_id)
        .where(_receipt_filter(owner))
        .group_by(CompanionEvent.external_match_id)
        .order_by(
            func.max(CompanionEvent.created_at).desc(),
            CompanionEvent.external_match_id.desc(),
        )
        .limit(MATCH_TRACKER_LIMIT)
    ).all()
    match_order = func.coalesce(Match.ended_at, Match.started_at, Match.created_at)
    recent_provider_matches = db.scalars(
        select(Match.external_match_id)
        .join(MatchParticipant)
        .where(Match.external_match_id > 0, _participant_scope(owner))
        .order_by(match_order.desc(), Match.external_match_id.desc())
        .limit(MATCH_TRACKER_LIMIT)
    ).all()
    recent_final_evidence = db.scalars(
        select(CompanionMatchEvidence.external_match_id)
        .where(
            CompanionMatchEvidence.user_id == owner.id,
            CompanionMatchEvidence.steam_id64 == owner.steam_id64,
            CompanionMatchEvidence.integrity_status == GEP_INTEGRITY_CLIENT_ATTESTED,
            CompanionMatchEvidence.server_finalized_at.is_not(None),
        )
        .order_by(
            CompanionMatchEvidence.server_finalized_at.desc(),
            CompanionMatchEvidence.external_match_id.desc(),
        )
        .limit(MATCH_TRACKER_LIMIT)
    ).all()
    external_ids = (
        set(recent_receipts) | set(recent_provider_matches) | set(recent_final_evidence)
    )
    tracker = {
        "updated_at": _iso(now),
        "request_id": tracker_request_id(request_id),
        "items": [],
    }
    if not external_ids:
        return tracker

    receipts = defaultdict(list)
    for event in db.scalars(
        select(CompanionEvent)
        .where(
            _receipt_filter(owner), CompanionEvent.external_match_id.in_(external_ids)
        )
        .order_by(CompanionEvent.created_at, CompanionEvent.id)
    ):
        receipts[event.external_match_id].append(event)
    origin_ids = {event.device_id for rows in receipts.values() for event in rows}
    origins = {
        device.id: device
        for device in db.scalars(
            select(CompanionDevice)
            .where(
                CompanionDevice.user_id == owner.id,
                CompanionDevice.id.in_(origin_ids),
                CompanionDevice.revoked_at.is_(None),
            )
            .execution_options(populate_existing=True)
        )
    }
    matches = {
        match.external_match_id: (match, participant)
        for match, participant in db.execute(
            select(Match, MatchParticipant)
            .join(MatchParticipant)
            .options(
                load_only(
                    Match.id,
                    Match.external_match_id,
                    Match.provider,
                    Match.integrity_status,
                    Match.settlement_source,
                    Match.is_final,
                    Match.scoring_status,
                    Match.game_match_mode,
                    Match.started_at,
                    Match.ended_at,
                    Match.created_at,
                    Match.relay_provider_metadata_observed_at,
                ),
                load_only(
                    MatchParticipant.hero_id,
                    MatchParticipant.won,
                    MatchParticipant.scoring_status,
                ),
            )
            .where(Match.external_match_id.in_(external_ids), _participant_scope(owner))
        )
    }
    evidence = {
        item.external_match_id: item
        for item in db.scalars(
            select(CompanionMatchEvidence).where(
                CompanionMatchEvidence.user_id == owner.id,
                CompanionMatchEvidence.external_match_id.in_(external_ids),
                CompanionMatchEvidence.steam_id64 == owner.steam_id64,
            )
        )
    }
    by_key = {
        match_resolver_key(owner.id, match_id): match_id for match_id in external_ids
    }
    jobs = {
        by_key[job.idempotency_key]: job
        for job in db.scalars(
            select(Job)
            .options(
                load_only(
                    Job.idempotency_key,
                    Job.status,
                    Job.attempts,
                    Job.run_after,
                    Job.updated_at,
                )
            )
            .where(
                Job.type == "resolve_companion_match_auto",
                Job.idempotency_key.in_(by_key),
                or_(Job.user_id == owner.id, Job.user_id.is_(None)),
            )
        )
    }
    finalized_gep = {
        evidence.id: evidence.external_match_id
        for evidence in evidence.values()
        if evidence.integrity_status == GEP_INTEGRITY_CLIENT_ATTESTED
        and evidence.server_finalized_at
    }
    gep_jobs = {}
    if finalized_gep:
        for gep_job in db.scalars(
            select(Job)
            .where(
                Job.user_id == owner.id,
                Job.type == "settle_gep_match",
                Job.payload["evidence_id"].as_string().in_(finalized_gep),
            )
            .order_by(Job.updated_at.desc())
        ):
            gep_jobs.setdefault(finalized_gep[gep_job.payload["evidence_id"]], gep_job)
    contracts = _contract_facts(db, owner, [match.id for match, _ in matches.values()])
    active_boards = (
        {
            board.game_match_mode: board
            for board in db.scalars(
                select(ContractBoard)
                .options(
                    load_only(
                        ContractBoard.game_match_mode,
                        ContractBoard.locked_at,
                        ContractBoard.expires_at,
                        ContractBoard.baseline_match_id,
                    )
                )
                .where(
                    ContractBoard.user_id == owner.id,
                    ContractBoard.status.in_(
                        ("LOCKED", "VERIFYING", "REVIEW_REQUIRED")
                    ),
                    ContractBoard.locked_at.is_not(None),
                )
            )
        }
        if matches
        else {}
    )
    cutoff = now - timedelta(days=settings.companion_event_retention_days)
    rows = []
    for match_id in external_ids:
        match, participant = matches.get(match_id, (None, None))
        source = _trusted_match_source(match)
        match_receipts = receipts[match_id]
        receipt = match_receipts[-1] if match_receipts else None
        terminal = next(
            (event for event in match_receipts if _terminal_receipt(event)), None
        )
        first = next(
            (event for event in match_receipts if event.event_type == "match_started"),
            None,
        )
        details = terminal or receipt
        session = (details.payload.get("session") or {}) if details else {}
        match_evidence = evidence.get(match_id)
        job = jobs.get(match_id)
        gep_evidence = (
            match_evidence
            if match_evidence and match_evidence.id in finalized_gep
            else None
        )
        gep_job = gep_jobs.get(match_id)
        facts = contracts.get(match.id, {}) if match is not None else {}
        result = _contract_result(facts, trusted=source is not None)
        mode = (match.game_match_mode if match else None) or (
            details.game_match_mode if details else None
        )
        if gep_evidence and not mode:
            mode = gep_evidence.game_match_mode
        # Preserve the first acceptance time, but match the recovery endpoint's
        # choice of the earliest retained terminal receipt from an active device.
        recovery_receipt = next(
            (
                event
                for event in match_receipts
                if event.device_id in origins
                and aware(event.created_at) >= cutoff
                and _terminal_receipt(event)
            ),
            None,
        )
        can_recover = not gep_evidence and _recoverable_receipt(
            recovery_receipt,
            origins.get(recovery_receipt.device_id) if recovery_receipt else None,
            owner,
            match,
            job,
            now,
        )
        board = active_boards.get(mode)
        started_at = aware(match.started_at) if match else None
        eligible_board = bool(
            board
            and started_at
            and aware(board.locked_at) < started_at < aware(board.expires_at)
            and (board.baseline_match_id is None or match_id > board.baseline_match_id)
        )
        status, code, retry = _status(
            match,
            source,
            participant,
            terminal,
            receipt,
            job,
            gep_evidence,
            gep_job,
            facts,
            result,
            can_recover,
            eligible_board,
        )
        credits = [
            credit for items in facts.get("credited", {}).values() for credit in items
        ]
        activity = [
            match.created_at if match else None,
            receipt.created_at if receipt else None,
            job.updated_at if job else None,
            gep_job.updated_at if gep_job else None,
            gep_evidence.server_finalized_at if gep_evidence else None,
            *(at for _, at in facts.get("statuses", {}).values()),
            *(at for _, at in credits),
        ]
        observed = max((aware(at) for at in activity if at is not None), default=None)
        started = (match.started_at if match else None) or _receipt_time(
            session.get("started_at")
        )
        ended = (match.ended_at if match else None) or (
            _receipt_time(session.get("ended_at")) if terminal else None
        )
        hero_id = participant.hero_id if participant else None
        if hero_id is None and not source and match_evidence:
            hero_id = match_evidence.hero_id
        xp = sum(delta for delta, _ in credits) if credits and source else None
        if (
            xp is None
            and source
            and status == "PROVIDER_VERIFIED"
            and facts.get("statuses")
            and not facts["expected"]
        ):
            xp = 0
        outcome = None
        if (
            source
            and participant
            and participant.won is not None
            and match.game_match_mode in GAME_MODES
            and match.scoring_status == "SCORED"
            and participant.scoring_status in (None, "SCORED")
        ):
            outcome = "WIN" if participant.won else "LOSS"
        rows.append(
            (
                aware(ended or started or (terminal.created_at if terminal else None))
                or observed,
                {
                    "match_id": str(match_id),
                    "mode": mode,
                    "status": status,
                    "source": source
                    or ("OVERWOLF_GEP" if details or gep_evidence else "UNKNOWN"),
                    "hero_id": hero_id,
                    "started_at": _iso(started),
                    "ended_at": _iso(ended),
                    "detected_at": _iso(first.created_at) if first else None,
                    "accepted_at": _iso(
                        gep_evidence.server_finalized_at
                        if gep_evidence
                        else terminal.created_at
                        if terminal
                        else None
                    ),
                    "observed_at": _iso(observed),
                    "retry_at": _iso(retry),
                    "can_recover": can_recover,
                    "outcome": outcome,
                    "contract_result": result,
                    "xp": xp,
                    "request_id": tracker_request_id(terminal.payload.get("request_id"))
                    if terminal
                    else None,
                    "diagnostics": {
                        "status_code": code,
                        "provider_attempts": job.attempts if job else None,
                        "metadata_observed_at": _iso(
                            match.relay_provider_metadata_observed_at
                        )
                        if source == "DEADLOCK_API"
                        else None,
                    },
                },
            )
        )
    rows.sort(
        key=lambda item: (
            item[0] or datetime.min.replace(tzinfo=timezone.utc),
            int(item[1]["match_id"]),
        ),
        reverse=True,
    )
    tracker["items"] = [row for _, row in rows[:MATCH_TRACKER_LIMIT]]
    return tracker

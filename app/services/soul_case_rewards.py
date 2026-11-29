"""Credit Souls after case settlement without changing the XP delivery path."""
from datetime import datetime, time, timedelta, timezone

from fastapi import HTTPException
from sqlalchemy import func, or_, select

from ..models import BoardOption, ContractBoard, Evaluation, Match, OutboxEvent, User
from ..soul_models import SoulLedgerEntry
from . import souls
from .archive import MAX_BALANCE, aware
from .match_trust import provider_parts

EVENT_TYPE = "souls.case_ready"
MODES = ("STANDARD", "RANKED", "STREET_BRAWL")
FINAL = ("COMPLETED", "FAILED", "VOID", "EXPIRED")
FIXTURE_PROVIDERS = {"mock", "test", "demo", "sandbox"}


def _facts(db, board):
    rows = db.execute(select(BoardOption, Evaluation, Match)
                      .outerjoin(Evaluation, Evaluation.id == BoardOption.final_evaluation_id)
                      .outerjoin(Match, Match.id == Evaluation.match_id)
                      .where(BoardOption.board_id == board.id, BoardOption.selected.is_(True))).all()
    if board.status != "SETTLED" or board.game_match_mode not in MODES or not 1 <= len(rows) <= 3:
        return None
    if any(option.status not in FINAL for option, _, _ in rows):
        return None
    if board.attempts_used < board.max_attempts and any(option.status != "COMPLETED" for option, _, _ in rows):
        return None
    supporting = [
        evaluation.id for option, evaluation, match in rows
        if option.status == "COMPLETED" and option.settled_at and evaluation and
        evaluation.assignment_id == option.id and evaluation.status == "COMPLETED" and
        match and match.is_final and provider_parts(match.provider) and
        not FIXTURE_PROVIDERS.intersection(provider_parts(match.provider))
    ]
    if not supporting:
        return None
    confirmed = max(aware(option.settled_at) for option, _, _ in rows if option.settled_at)
    return confirmed.astimezone(timezone.utc), sorted(supporting)


def queue_after_capture(db, board, result):
    if not any(task["status"] == "COMPLETED" for task in result["tasks"]):
        return
    policy = souls.state(db)
    if not policy.rewards_enabled:
        return
    facts = _facts(db, board)
    if facts and facts[0] >= aware(policy.rewards_active_since):
        db.add(OutboxEvent(event_type=EVENT_TYPE, aggregate_id=board.id,
                           payload={"board_id": board.id, "confirmed_at": facts[0].isoformat()}))


def _earliest_case(db, user_id, day, active_since):
    start = max(datetime.combine(day, time.min, tzinfo=timezone.utc), active_since)
    end = datetime.combine(day + timedelta(days=1), time.min, tzinfo=timezone.utc)
    last_confirmation = func.max(BoardOption.settled_at)
    candidates = db.scalars(select(ContractBoard).join(BoardOption).where(
        ContractBoard.user_id == user_id, ContractBoard.status == "SETTLED",
        ContractBoard.game_match_mode.in_(MODES), BoardOption.selected.is_(True),
    ).group_by(ContractBoard.id).having(last_confirmation >= start, last_confirmation < end)
        .order_by(last_confirmation, ContractBoard.id))
    for candidate in candidates:
        if facts := _facts(db, candidate):
            return candidate, facts
    return None


def deliver(db, payload):
    board = db.get(ContractBoard, payload["board_id"])
    if not board:
        return
    # Separate outbox transaction: never take a case lock while holding the
    # inventory lock, and do not delay the XP and completion receipt commit.
    user = db.scalar(select(User).where(User.id == board.user_id).with_for_update())
    if not user or user.status != "ACTIVE":
        return
    policy = souls.state(db, lock="shared")
    if not policy.rewards_enabled:
        return
    confirmed = datetime.fromisoformat(payload["confirmed_at"]).astimezone(timezone.utc)
    eligible_since = aware(policy.rewards_active_since)
    if confirmed < eligible_since:
        return
    day = confirmed.date()
    if db.scalar(select(SoulLedgerEntry.id).where(
        SoulLedgerEntry.user_id == user.id, SoulLedgerEntry.kind == "CASE_REWARD",
        or_(SoulLedgerEntry.reward_day == day, SoulLedgerEntry.source_id == board.id),
    )):
        return
    chosen = _earliest_case(db, user.id, day, eligible_since)
    if not chosen:
        return
    winning, (stamp, evaluations) = chosen
    if db.scalar(select(SoulLedgerEntry.id).where(
        SoulLedgerEntry.kind == "CASE_REWARD", SoulLedgerEntry.user_id == user.id,
        SoulLedgerEntry.source_id == winning.id,
    )):
        return
    net = souls.net_balance(db, user.id)
    amount = souls.POLICIES[policy.policy_version][1]
    if net + amount > MAX_BALANCE:
        return
    souls.add_entry(db, user.id, "CASE_REWARD", winning.id, amount, policy.policy_version,
                    reward_day=day, net=net,
                    data={"confirmed_at": stamp.isoformat(), "evaluation_ids": evaluations})


def _case_entry(db, user_id, board_id, kind):
    return db.scalar(select(SoulLedgerEntry).where(
        SoulLedgerEntry.user_id == user_id, SoulLedgerEntry.source_id == board_id, SoulLedgerEntry.kind == kind,
    ))


def displayed_reward(db, user_id, board_id):
    reward = _case_entry(db, user_id, board_id, "CASE_REWARD")
    if reward is None or _case_entry(db, user_id, board_id, "CASE_CORRECTION"):
        return 0
    return reward.delta


def correct_reward(db, board_id, actor_id, reason):
    board = db.get(ContractBoard, board_id)
    if not board:
        raise HTTPException(404, "SOUL_REWARD_NOT_FOUND")
    if not db.scalar(select(User.id).where(User.id == board.user_id).with_for_update()):
        raise HTTPException(404, "SOUL_REWARD_NOT_FOUND")
    reward = _case_entry(db, board.user_id, board.id, "CASE_REWARD")
    if not reward:
        raise HTTPException(404, "SOUL_REWARD_NOT_FOUND")
    entry = _case_entry(db, board.user_id, board.id, "CASE_CORRECTION")
    if entry:
        if entry.data["reason"] != reason:
            raise HTTPException(409, "SOUL_REWARD_ALREADY_CORRECTED")
    else:
        entry = souls.add_entry(db, board.user_id, "CASE_CORRECTION", board.id, -reward.delta,
                               reward.policy_version, data={"reversal_of": reward.id, "actor_id": actor_id, "reason": reason})
        db.commit()
    return souls.entry_payload(entry, admin=True)

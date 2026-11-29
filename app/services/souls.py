"""Souls policy, wallet accounting and purchases against the free envelope."""
from types import MappingProxyType

from fastapi import HTTPException
from sqlalchemy import func, select
from sqlalchemy.orm import aliased

from ..models import ArchiveLedger, ArchivePack, ArchivePackVersion, AuditLog, utcnow
from ..soul_models import SoulEconomyState, SoulLedgerEntry
from . import archive_packs as packs
from .archive import MAX_BALANCE, aware, lock_user


DEFAULT_VERSION = "souls-v1"
POLICIES = {
    DEFAULT_VERSION: (200, 15, MappingProxyType({
        "F": 5, "E": 7, "D": 10, "C": 15, "B": 25, "A": 40, "S": 70, "SS": 120, "SSS": 250,
    })),
}
FLAGS = ("duplicate_protection", "extraction_enabled", "envelopes_enabled", "rewards_enabled")
ENVELOPE = "SOULS_PACK"


def state(db, *, lock=None):
    statement = select(SoulEconomyState).where(SoulEconomyState.id == 1)
    if lock:
        statement = statement.with_for_update(read=lock == "shared").execution_options(populate_existing=True)
    return db.scalar(statement) or SoulEconomyState(
        id=1, revision=1, policy_version=DEFAULT_VERSION, duplicate_protection=True,
        extraction_enabled=False, envelopes_enabled=False, rewards_enabled=False,
    )


def state_payload(row):
    price, reward, values = POLICIES[row.policy_version]
    return {
        "revision": row.revision, "version": row.policy_version, "price": price,
        "case_reward": reward, "extraction_values": dict(values),
        "rewards_active_since": aware(row.rewards_active_since).isoformat() if row.rewards_active_since else None,
        **{key: getattr(row, key) for key in FLAGS},
    }


def change_policy(db, actor_id, expected_revision, changes):
    row = state(db, lock="exclusive")
    if expected_revision != row.revision:
        raise HTTPException(409, "SOUL_POLICY_CHANGED")
    before = state_payload(row)
    for field, value in changes.items():
        setattr(row, field, value)
    if before["version"] != row.policy_version or before["rewards_enabled"] != row.rewards_enabled:
        row.rewards_active_since = utcnow() if row.rewards_enabled else None
    if before != state_payload(row):
        row.revision += 1
        db.add(row)
        db.add(AuditLog(user_id=actor_id, action="souls.policy_changed", entity_type="souls",
                        entity_id="policy", data={"before": before, "after": state_payload(row)}))
        db.commit()
    return state_payload(row)


def net_balance(db, user_id):
    return int(db.scalar(select(func.coalesce(func.sum(SoulLedgerEntry.delta), 0))
                         .where(SoulLedgerEntry.user_id == user_id)))


def wallet(db, user_id):
    row = state(db)
    net = net_balance(db, user_id)
    correction = aliased(SoulLedgerEntry)
    return {
        "asset": "SOULS", "balance": max(net, 0), "debt": max(-net, 0),
        "policy_version": row.policy_version, "case_reward": POLICIES[row.policy_version][1],
        "features": {"extraction": row.extraction_enabled, "envelopes": row.envelopes_enabled,
                     "rewards": row.rewards_enabled},
        "reward_today": bool(db.scalar(select(SoulLedgerEntry.id).where(
            SoulLedgerEntry.user_id == user_id, SoulLedgerEntry.reward_day == packs._daily_window("REAL")[0],
            ~select(correction.id).where(
                correction.kind == "CASE_CORRECTION", correction.source_id == SoulLedgerEntry.source_id,
                correction.user_id == user_id,
            ).exists(),
        ))) if row.rewards_enabled else False,
    }


def add_entry(db, user_id, kind, source_id, delta, version, *, reward_day=None, data=None, net=None):
    # All writers hold the same per-user inventory lock before reading net.
    net = (net_balance(db, user_id) if net is None else net) + delta
    if not -MAX_BALANCE <= net <= MAX_BALANCE:
        raise HTTPException(409, "SOUL_BALANCE_LIMIT")
    entry = SoulLedgerEntry(
        user_id=user_id, kind=kind, source_id=source_id, delta=delta, balance_after=net,
        policy_version=version, reward_day=reward_day, data=data or {},
    )
    db.add(entry)
    db.flush()
    return entry


def entry_payload(row, *, admin=False):
    data = row.data if admin else {key: row.data[key] for key in ("ranks", "confirmed_at") if key in row.data}
    return {
        "id": row.id, "kind": row.kind, "delta": row.delta, "balance_after": max(0, row.balance_after),
        "created_at": aware(row.created_at).isoformat(), "policy_version": row.policy_version,
        "source_id": row.source_id, "data": data,
    }


def history(db, user_id=None, *, offset=0, limit=20):
    query = select(SoulLedgerEntry)
    if user_id is not None:
        query = query.where(SoulLedgerEntry.user_id == user_id)
    rows = list(db.scalars(query.order_by(SoulLedgerEntry.created_at.desc(), SoulLedgerEntry.id.desc())
                           .offset(offset).limit(limit + 1)))
    return {
        "items": [entry_payload(row, admin=user_id is None) | ({"user_id": row.user_id} if user_id is None else {}) for row in rows[:limit]],
        "has_more": len(rows) > limit,
    }


def finish_receipt(db, operation, entry, **extra):
    operation.result = {
        "id": operation.id, "kind": operation.kind, "asset": "SOULS", "scope": operation.scope,
        "created_at": aware(operation.created_at).isoformat(),
        "policy_version": entry.policy_version, "delta": entry.delta,
        "balance_after": max(entry.balance_after, 0), "debt": max(-entry.balance_after, 0),
        "items": [], **extra,
    }
    db.commit()
    return operation.result


def daily_version(db, free, *, lock=False):
    version = db.get(ArchivePackVersion, free.pack_version_id) if free and free.pack_version_id else None
    if not version:
        return None
    stmt = select(ArchivePack).where(ArchivePack.id == version.pack_id, ArchivePack.active.is_(True))
    if lock:
        stmt = stmt.with_for_update(read=True).execution_options(populate_existing=True)
    if db.scalar(stmt) is None:
        return None
    return version


def _envelope_window(db, user_id):
    day, free_key, reset = packs._daily_window("REAL")
    key = f"souls:REAL:{day.isoformat()}"
    return day, key, reset, packs._daily_operation(db, user_id, free_key), packs._daily_operation(db, user_id, key)


def _playable(db, version, *, lock=False):
    if not version:
        return None
    entries = version.config["entries"]
    cards = packs.cards_for_pool(db, entries, lock=True) if lock else None
    return packs.free_pool_cards(db, version.config, cards)


def envelope_status(db, user_id):
    policy = state(db)
    _, _, reset, free, bought = _envelope_window(db, user_id)
    price = POLICIES[policy.policy_version][0]
    net = net_balance(db, user_id) if policy.envelopes_enabled else 0
    version = daily_version(db, free) if policy.envelopes_enabled and not bought else None
    reason = (
        "CLAIMED" if bought else "DISABLED" if not policy.envelopes_enabled else
        "DAILY_REQUIRED" if free is None else "INSUFFICIENT" if net < price else
        "POOL_UNAVAILABLE" if not _playable(db, version) else None
    )
    return {
        "available": reason is None, "reason": reason, "price": price, "policy_revision": policy.revision,
        "pack_version": version.id if version else None,
        "operation_id": bought.id if bought else None, "request_key": bought.request_key if bought else None,
        "next_reset_at": reset, "balance": max(0, net),
    }


def purchase(db, user_id, payload):
    operation, replay = packs.begin(db, user_id, ENVELOPE, payload.request_key, {
        "price": payload.expected_price, "policy_revision": payload.policy_revision,
        "pack_version": str(payload.pack_version),
    })
    if replay:
        return packs.receipt_payload(operation)
    policy = state(db, lock="shared")
    price = POLICIES[policy.policy_version][0]
    if not policy.envelopes_enabled:
        raise HTTPException(409, "SOUL_ENVELOPE_DISABLED")
    if policy.revision != payload.policy_revision or price != payload.expected_price:
        raise HTTPException(409, "SOUL_POLICY_CHANGED")
    day, key, reset, free, existing = _envelope_window(db, user_id)
    if free is None:
        raise HTTPException(409, "SOUL_DAILY_REQUIRED")
    if existing:
        raise HTTPException(409, "SOUL_DAILY_LIMIT")
    net = net_balance(db, user_id)
    if net < price:
        raise HTTPException(409, "SOUL_INSUFFICIENT_BALANCE")
    version = daily_version(db, free, lock=True)
    if version is None or version.id != str(payload.pack_version):
        raise HTTPException(409, "SOUL_PACK_CHANGED")
    cards = _playable(db, version, lock=True)
    if not cards:
        raise HTTPException(409, "SOUL_POOL_UNAVAILABLE")
    operation.benefit_key = key
    db.flush()
    items, pack = packs.free_pack_items(db, operation, version, cards, protect=policy.duplicate_protection)
    entry = add_entry(db, user_id, "ENVELOPE", operation.id, -price, policy.policy_version, net=net,
                      data={"pack_version_id": version.id})
    return finish_receipt(db, operation, entry, items=items, pack=pack | {"price": price},
                          claim_day=day.isoformat(), next_reset_at=reset)


def legacy_audit(db):
    balances = select(ArchiveLedger.scope, ArchiveLedger.user_id, func.sum(ArchiveLedger.delta).label("net")
                      ).group_by(ArchiveLedger.scope, ArchiveLedger.user_id).subquery()
    return {
        "balances": [{"scope": scope, "holders": count, "net": int(net), "anomalies": anomalies}
                     for scope, count, net, anomalies in db.execute(select(
                         balances.c.scope, func.count(), func.sum(balances.c.net),
                         func.count().filter((balances.c.net > MAX_BALANCE) | (balances.c.net < 0)),
                     ).where(balances.c.net != 0).group_by(balances.c.scope))],
        "sources": [{"scope": scope, "reason": reason, "count": count, "net": int(net)}
                    for scope, reason, count, net in db.execute(select(
                        ArchiveLedger.scope, ArchiveLedger.reason, func.count(), func.sum(ArchiveLedger.delta),
                    ).group_by(ArchiveLedger.scope, ArchiveLedger.reason))],
    }

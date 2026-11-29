"""Quote and atomically consume real, traceable duplicate card instances."""
from collections import Counter, defaultdict
import hashlib
import hmac
import json

from fastapi import HTTPException
from sqlalchemy import func, select

from ..battle_models import BattleItemReservation, BattleMatch, BattleShowcase, BattleSquad
from ..config import settings
from ..models import ArchiveCard, ArchiveItem, ArchiveOperation, ArchivePackVersion
from . import archive_packs as packs, souls
from .archive import aware, card_payload, lock_user

RARE = frozenset({"S", "SS", "SSS"})
PACK_SOURCES = frozenset({"DAILY_PACK", "SOULS_PACK", "STARTER_PACK", "PACK_OPEN", "GIFT_PACK_OPEN"})
SOURCES = PACK_SOURCES | {"DIRECT_CARD"}
MAX_BATCH = 1000


def _owned(db, user_id):
    return list(db.scalars(select(ArchiveItem).where(
        ArchiveItem.user_id == user_id, ArchiveItem.scope == "REAL", ArchiveItem.state == "OWNED",
        ArchiveItem.test_grant.is_(False),
    ).order_by(ArchiveItem.created_at.desc(), ArchiveItem.id)))


def _protected(db, user_id):
    # Old Arena snapshots may still reference a live inventory item.
    protected = set(db.scalars(select(BattleItemReservation.item_id).join(
        BattleMatch, BattleMatch.id == BattleItemReservation.match_id
    ).join(ArchiveItem, ArchiveItem.id == BattleItemReservation.item_id).where(
        ArchiveItem.user_id == user_id, BattleMatch.status == "ACTIVE",
    )))
    for model in (BattleSquad, BattleShowcase):
        for row in db.scalars(select(model).where(model.user_id == user_id)):
            protected.update(slot["item_id"] for slot in row.slots)
            protected.add(row.base_item_id)
    return protected


def _receipt_ranks(db, user_id, operation_ids):
    operations = list(db.scalars(select(ArchiveOperation).where(
        ArchiveOperation.id.in_(operation_ids), ArchiveOperation.user_id == user_id,
        ArchiveOperation.scope == "REAL", ArchiveOperation.kind.in_(SOURCES),
    )))
    versions = {row.id: {entry["card_id"]: entry["rank"] for entry in row.config.get("entries", [])}
                for row in db.scalars(select(ArchivePackVersion).where(
                    ArchivePackVersion.id.in_({op.pack_version_id for op in operations if op.pack_version_id})
                ))}
    result = {}
    for op in operations:
        pool = versions.get(op.pack_version_id)
        items = op.result.get("items") if isinstance(op.result, dict) else None
        for snapshot in items if isinstance(items, list) else []:
            card = snapshot.get("card") if isinstance(snapshot, dict) else None
            if not isinstance(card, dict) or snapshot.get("test_grant") or snapshot.get("scope", "REAL") != "REAL":
                continue
            item_id, card_id, rank = snapshot.get("id"), card.get("id"), card.get("rank")
            if not all(isinstance(value, str) for value in (item_id, card_id, rank)):
                continue
            if op.kind in PACK_SOURCES and (pool is None or pool.get(card_id) != rank):
                continue
            result[(op.id, item_id, card_id)] = rank
    return result


def _groups(db, user_id, owned, policy, design_id=None, *, lock=False):
    counts = Counter(item.card_id for item in owned)
    eligible = {card_id for card_id, count in counts.items() if count > 1 and
                (design_id is None or card_id == design_id)}
    if not eligible:
        return {}
    statement = select(ArchiveCard).where(ArchiveCard.id.in_(eligible), ArchiveCard.status == "PUBLISHED",
                                          ArchiveCard.rank != "EX").order_by(ArchiveCard.id)
    if lock:
        statement = statement.with_for_update(read=True).execution_options(populate_existing=True)
    cards = {card.id: card for card in db.scalars(statement)}
    protected = _protected(db, user_id)
    candidates = [item for item in owned if item.card_id in cards and item.id not in protected]
    ranks = _receipt_ranks(db, user_id, {item.operation_id for item in candidates})
    values = souls.POLICIES[policy.policy_version][2]
    groups = {}
    for item in candidates:
        rank = ranks.get((item.operation_id, item.id, item.card_id))
        if rank not in values:
            continue
        card = cards[item.card_id]
        group = groups.setdefault(item.card_id, {"card": card, "limit": counts[item.card_id] - 1, "copies": []})
        group["copies"].append({
            "id": item.id, "rank": rank, "amount": values[rank], "rare": rank in RARE or card.rank in RARE,
            "issued_at": aware(item.created_at).isoformat(),
        })
    return groups


def _group_totals(group, *, include_rare=False):
    selected = [item for item in group["copies"] if include_rare or not item["rare"]][:group["limit"]]
    return len(selected), sum(item["amount"] for item in selected)


def copies(db, user_id, design_id, *, offset=0):
    policy = souls.state(db)
    if not policy.extraction_enabled:
        raise HTTPException(409, "SOUL_EXTRACTION_DISABLED")
    group = _groups(db, user_id, _owned(db, user_id), policy, design_id).get(design_id)
    rows = group["copies"] if group else []
    return {
        "items": rows[offset:offset + 25], "total": len(rows),
        "limit": min(len(rows), group["limit"]) if group else 0,
        "common_limit": _group_totals(group)[0] if group else 0,
    }


def collection(db, user_id):
    policy = souls.state(db)
    owned = _owned(db, user_id)
    designs = {row.card_id for row in owned}
    published = list(db.execute(select(ArchiveCard.id, ArchiveCard.rank).where(
        ArchiveCard.status == "PUBLISHED", ArchiveCard.image_digest.is_not(None),
    )))
    ranks = defaultdict(lambda: {"owned": 0, "total": 0})
    for card_id, rank in published:
        ranks[rank]["total"] += 1
        ranks[rank]["owned"] += int(card_id in designs)
    groups = _groups(db, user_id, owned, policy) if policy.extraction_enabled else {}
    duplicates = {}
    for card_id, group in groups.items():
        count, amount = _group_totals(group, include_rare=True)
        common, common_amount = _group_totals(group)
        duplicates[card_id] = {"count": count, "amount": amount, "common": common, "common_amount": common_amount}
    return {
        "ranks": ranks, "owned": len(designs), "duplicates": len(owned) - len(designs),
        "total": len(published), "published_owned": sum(item["owned"] for item in ranks.values()),
        "extractable": sum(item["count"] for item in duplicates.values()),
        "potential": sum(item["amount"] for item in duplicates.values()),
        "designs": duplicates, "extraction_enabled": policy.extraction_enabled,
    }


def _calculate(db, user_id, selection, *, policy, lock=False):
    if not policy.extraction_enabled:
        raise HTTPException(409, "SOUL_EXTRACTION_DISABLED")
    owned = _owned(db, user_id)
    exact_id = selection["item_id"]
    design_id = selection["design_id"]
    if exact_id:
        design_id = next((item.card_id for item in owned if item.id == exact_id), None)
        if not design_id:
            raise HTTPException(409, "SOUL_COPIES_CHANGED")
    groups = _groups(db, user_id, owned, policy, design_id, lock=lock)
    excluded = set(selection["exclude_design_ids"])
    lines = []
    for card_id, group in sorted(groups.items()):
        if card_id in excluded:
            continue
        items = [item for item in group["copies"] if (selection["include_rare"] or not item["rare"])
                 and (not exact_id or item["id"] == exact_id)]
        limit = min(group["limit"], len(items))
        quantity = selection["quantity"] or limit
        if quantity > limit:
            raise HTTPException(409, "SOUL_COPIES_CHANGED")
        if quantity:
            lines.append((group["card"], items[:quantity]))
    count = sum(len(items) for _, items in lines)
    if not count:
        raise HTTPException(409, "SOUL_NO_DUPLICATES")
    remaining = max(count - MAX_BATCH, 0)
    if remaining:
        batch = []
        available = MAX_BATCH
        for card, items in lines:
            batch.append((card, items[:available]))
            available -= len(batch[-1][1])
            if not available:
                break
        lines = batch
    net = souls.net_balance(db, user_id)
    amount = sum(copy["amount"] for _, items in lines for copy in items)
    # Sign the exact selection, inventory and policy so a stale preview cannot
    # consume a replacement copy or an unexpected batch.
    scope = [user_id, policy.revision, policy.policy_version, net, selection, [item.id for item in owned],
             [(card.id, card.revision, card.rank, items) for card, items in lines]]
    token = hmac.new(settings.session_secret.encode(), json.dumps(scope, sort_keys=True).encode(), hashlib.sha256).hexdigest()
    return lines, net, amount, token, remaining


def preview(db, user_id, selection):
    lock_user(db, user_id)
    policy = souls.state(db)
    lines, net, amount, token, remaining = _calculate(db, user_id, selection, policy=policy)
    return {
        "quote": token, "amount": amount, "count": sum(len(items) for _, items in lines),
        "design_count": len(lines), "remaining": remaining, "balance": max(net, 0), "balance_after": max(net + amount, 0),
        "debt_after": max(-(net + amount), 0),
        "rare": [{"title": card.title, "rank": rank, "count": count}
                 for card, items in lines for rank, count in
                 Counter(item["rank"] for item in items if item["rare"]).items()],
    }


def confirm(db, user_id, request_key, selection, token):
    operation, replay = packs.begin(db, user_id, "SOUL_EXTRACTION", request_key, {"quote": token, **selection})
    if replay:
        return packs.receipt_payload(operation)
    policy = souls.state(db, lock="shared")
    lines, net, amount, current, _ = _calculate(db, user_id, selection, policy=policy, lock=True)
    if not hmac.compare_digest(token, current):
        raise HTTPException(409, "SOUL_PREVIEW_CHANGED")
    ranks = Counter(copy["rank"] for _, items in lines for copy in items)
    item_ids = [copy["id"] for _, items in lines for copy in items]
    items = list(db.scalars(select(ArchiveItem).where(
        ArchiveItem.id.in_(item_ids), ArchiveItem.user_id == user_id, ArchiveItem.scope == "REAL",
        ArchiveItem.state == "OWNED", ArchiveItem.test_grant.is_(False),
    ).with_for_update()))
    if len(items) != len(item_ids):
        raise HTTPException(409, "SOUL_COPIES_CHANGED")
    for item in items:
        item.state = "RECYCLED"
    entry = souls.add_entry(db, user_id, "EXTRACTION", operation.id, amount, policy.policy_version,
                            net=net, data={"ranks": dict(ranks)})
    visuals = sorted(((card, copy["rank"]) for card, items in lines for copy in items),
                     key=lambda entry: souls.POLICIES[policy.policy_version][2][entry[1]], reverse=True)[:3]
    return souls.finish_receipt(db, operation, entry, count=len(item_ids), ranks=dict(ranks), recycled_item_ids=item_ids,
                                designs=[{"card": card_payload(card), "rank": rank} for card, rank in visuals])

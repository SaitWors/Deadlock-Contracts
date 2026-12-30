from __future__ import annotations

from datetime import date
from typing import Literal
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from pydantic import Field, field_validator
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .archive import EconomyScope, Rank, Revision
from .community import Strict, no_store
from .db import get_db
from .models import (
    ArchiveCard,
    ArchiveOperation,
    ArchivePack,
    ArchivePackVersion,
    ArchiveShowcase,
    PublicProfile,
    User,
    utcnow,
)
from .services import archive_packs as service
from .services import owner_rewards
from .services.archive import lock_user
from .services.auth import require_csrf, require_user
from .services.retired_economy import retired_player_feature
from .services.soul_extraction import PACK_SOURCES
from .winter_models import WINTER_PACK_KIND, WINTER_SEASON


class Entry(Strict):
    card_id: UUID
    weight: int = Field(ge=1, le=10000, strict=True)


class PackDesign(Strict):
    kind: Literal["LEGACY", "NIGHT_ENVELOPE", "SPECIAL_FOLDER", "WINTER_RITUAL"] = "LEGACY"
    title: str = Field(min_length=2, max_length=80)
    description: str = Field(default="", max_length=600)
    price: int = Field(ge=0, le=100000, strict=True)
    draws: int = Field(ge=1, le=5, strict=True)
    entries: list[Entry] = Field(min_length=1, max_length=400)
    active: bool = False
    starter: bool = False

    @field_validator("entries")
    @classmethod
    def distinct_cards(cls, entries):
        if len({entry.card_id for entry in entries}) != len(entries):
            raise ValueError("Each card appears once in the pool; use its weight")
        return entries


class PackEdit(PackDesign):
    revision: int = Field(ge=1, strict=True)


class RequestKey(Strict):
    request_key: UUID
    scope: EconomyScope = "REAL"


class DailyPackClaim(Strict):
    idempotency_key: UUID
    scope: Literal["REAL"] = "REAL"
    claim_day: date | None = None


class OwnerCardGrant(Strict):
    request_key: UUID
    revision: int = Field(ge=1, strict=True)
    quantity: int = Field(ge=1, le=100, strict=True)
    reason: str = Field(min_length=3, max_length=300)


class OwnerPackGrant(OwnerCardGrant):
    quantity: int = Field(ge=1, le=10, strict=True)


class OpenGift(Strict):
    request_key: UUID
    remaining: int = Field(ge=1, le=10, strict=True)


class OpenPack(RequestKey):
    revision: int = Field(ge=1, strict=True)
    starter: bool = False
    guarantee_revision: int | None = Field(default=None, ge=0, strict=True)


class AcquireCard(RequestKey):
    expected_price: int = Field(ge=1, le=100000, strict=True)


class GrantCard(RequestKey):
    scope: EconomyScope = "SANDBOX"
    quantity: int = Field(ge=1, le=100, strict=True)
    note: str = Field(min_length=3, max_length=300)

    @field_validator("note")
    @classmethod
    def meaningful_reason(cls, value):
        if len(value.strip()) < 3:
            raise ValueError("Give a reason for the adjustment")
        return value.strip()


class GrantTokens(RequestKey):
    scope: EconomyScope = "SANDBOX"
    delta: int = Field(ge=-1000000, le=1000000, strict=True)
    note: str = Field(min_length=3, max_length=300)

    @field_validator("note")
    @classmethod
    def meaningful_reason(cls, value):
        if len(value.strip()) < 3:
            raise ValueError("Give a reason for the adjustment")
        return value.strip()

    @field_validator("delta")
    @classmethod
    def nonzero(cls, delta):
        if delta == 0:
            raise ValueError("Choose a nonzero adjustment")
        return delta


class Showcase(Strict):
    revision: int = Field(ge=0, strict=True)
    card_ids: list[UUID] = Field(max_length=3)
    is_public: bool = False

    @field_validator("card_ids")
    @classmethod
    def distinct_cards(cls, values):
        if len(set(values)) != len(values):
            raise ValueError("Choose distinct cards")
        return values


def apply_showcase(db: Session, user_id: str, payload: Showcase) -> None:
    """Caller holds the player lock and owns the transaction."""
    row = db.get(ArchiveShowcase, user_id)
    if payload.revision != (row.revision if row else 0):
        raise HTTPException(409, "Витрина изменилась. Обновите страницу / Refresh showcase")
    ids = [str(value) for value in payload.card_ids]
    if any(not service.owns_card(db, user_id, card_id) for card_id in ids):
        raise HTTPException(422, "Выберите карточки из своей коллекции / Choose owned cards")
    if row is None:
        row = ArchiveShowcase(user_id=user_id, revision=0)
        db.add(row)
    row.card_ids = ids
    row.is_public = payload.is_public
    row.revision += 1


class Favorite(Strict):
    favorite: bool = Field(strict=True)
    scope: EconomyScope = "REAL"


def build_router(require_permission, effective_role, require_reward_owner, can_manage_winter):
    router = APIRouter(prefix="/api", tags=["Archive packs"])

    def require_winter_owner(user):
        if not can_manage_winter(user):
            raise HTTPException(403, "Требуется доступ владельца / Project owner access required")

    @router.get("/public/archive/preview")
    def public_daily_preview(response: Response, db: Session = Depends(get_db)):
        no_store(response)
        return service.public_daily_preview(db)

    @router.get("/public/archive/preview/{card_id}/image")
    def public_daily_preview_image(card_id: UUID, db: Session = Depends(get_db)):
        card = service.public_daily_preview_image(db, card_id)
        if card is None:
            raise HTTPException(404, "Image not found")
        return Response(card.image_data, media_type="image/webp", headers={
            "Cache-Control": "no-store", "X-Content-Type-Options": "nosniff",
        })

    def packs(db, offset, *, owner=False, user_id=None, scope="REAL"):
        statement = select(ArchivePack)
        if not owner:
            statement = statement.where(ArchivePack.active.is_(True), ArchivePack.season.is_(None))
        total = db.scalar(select(func.count()).select_from(statement.subquery()))
        rows = db.scalars(statement.order_by(ArchivePack.created_at.desc(), ArchivePack.id).offset(offset).limit(8)).all()
        return {"items": [service.pack_payload(db, row, user_id=user_id, scope=scope) for row in rows], "total": total}

    @router.get("/archive/daily-pack")
    def daily_pack(response: Response, scope: Literal["REAL"] = "REAL", compact: bool = False,
                   user: User = Depends(require_user), db: Session = Depends(get_db)):
        no_store(response)
        return service.daily_status(db, user.id, scope, compact=compact)

    @router.post("/archive/daily-pack/claim", dependencies=[Depends(require_csrf)])
    def claim_daily_pack(payload: DailyPackClaim, response: Response,
                         user: User = Depends(require_user), db: Session = Depends(get_db)):
        no_store(response)
        return service.claim_daily_pack(db, user.id, payload.idempotency_key, payload.scope, claim_day=payload.claim_day)

    @router.get("/archive/gift-packs")
    def gift_packs(response: Response, user: User = Depends(require_user), db: Session = Depends(get_db)):
        no_store(response)
        return owner_rewards.list_gifts(db, user.id)

    @router.post("/archive/gift-packs/{gift_id}/open", dependencies=[Depends(require_csrf)])
    def open_gift_pack(gift_id: UUID, payload: OpenGift, response: Response,
                       user: User = Depends(require_user), db: Session = Depends(get_db)):
        no_store(response)
        return owner_rewards.open_gift(db, user.id, str(gift_id), payload)

    @router.get("/archive/packs")
    def catalog(response: Response, offset: int = Query(default=0, ge=0, le=100000),
                scope: EconomyScope = "REAL",
                user: User = Depends(require_user), db: Session = Depends(get_db)):
        no_store(response)
        benefit_key = "starter" if scope == "REAL" else "starter:sandbox"
        claimed = db.scalar(select(ArchiveOperation.id).where(ArchiveOperation.user_id == user.id,
                                                              ArchiveOperation.benefit_key == benefit_key))
        return {**packs(db, offset, user_id=user.id, scope=scope), "starter_claimed": bool(claimed), "scope": scope}

    @router.get("/archive/packs/{pack_id}")
    def details(pack_id: UUID, response: Response, scope: EconomyScope = "REAL",
                user: User = Depends(require_user), db: Session = Depends(get_db)):
        no_store(response)
        pack = db.get(ArchivePack, str(pack_id))
        if not pack or (pack.season and not can_manage_winter(user)) or (not pack.active and effective_role(user) != "OWNER"):
            raise HTTPException(404, "Pack not found")
        return {"pack": service.pack_payload(db, pack, detailed=True, user_id=user.id, scope=scope)}

    @router.post("/archive/packs/{pack_id}/open", dependencies=[Depends(require_csrf), Depends(retired_player_feature)])
    def open_pack(pack_id: UUID, payload: OpenPack, user: User = Depends(require_user), db: Session = Depends(get_db)):
        return service.open_pack(db, user.id, str(pack_id), payload)

    @router.post("/archive/cards/{card_id}/acquire", dependencies=[Depends(require_csrf), Depends(retired_player_feature)])
    def acquire(card_id: UUID, payload: AcquireCard, user: User = Depends(require_user), db: Session = Depends(get_db)):
        return service.acquire(db, user.id, str(card_id), payload)

    @router.get("/archive/inventory")
    def inventory(response: Response, hero: str = Query(default="", max_length=40), rank: Rank | None = None,
                  q: str = Query(default="", max_length=80), offset: int = Query(default=0, ge=0, le=100000),
                  favorites_only: bool = False, duplicates_only: bool = False, winter: bool = False,
                  scope: EconomyScope = "REAL",
                  user: User = Depends(require_user), db: Session = Depends(get_db)):
        no_store(response)
        return service.inventory(db, user.id, hero, rank, q, offset, favorites_only, scope, duplicates_only, winter=winter)

    @router.get("/archive/favorites")
    def favorites(response: Response, scope: EconomyScope = "REAL",
                  user: User = Depends(require_user), db: Session = Depends(get_db)):
        no_store(response)
        return {"card_ids": service.favorite_card_ids(db, user.id, scope)}

    @router.put("/archive/favorites/{card_id}", dependencies=[Depends(require_csrf)])
    def save_favorite(card_id: UUID, payload: Favorite, response: Response,
                      user: User = Depends(require_user), db: Session = Depends(get_db)):
        no_store(response)
        return service.set_favorite(db, user.id, str(card_id), payload.favorite, payload.scope)

    @router.post("/archive/items/{item_id}/recycle", dependencies=[Depends(require_csrf), Depends(retired_player_feature)])
    def recycle(item_id: UUID, payload: RequestKey, user: User = Depends(require_user), db: Session = Depends(get_db)):
        return service.recycle(db, user.id, str(item_id), payload)

    @router.get("/archive/inventory/coverage")
    def owned_coverage(response: Response, scope: EconomyScope = "REAL",
                       user: User = Depends(require_user), db: Session = Depends(get_db)):
        from .models import ArchiveItem
        no_store(response)
        rows = db.execute(select(ArchiveCard.hero, ArchiveCard.rank, func.count(func.distinct(ArchiveCard.id)))
                          .join(ArchiveItem, ArchiveItem.card_id == ArchiveCard.id)
                          .where(ArchiveItem.user_id == user.id, ArchiveItem.state == "OWNED", ArchiveItem.scope == scope)
                          .group_by(ArchiveCard.hero, ArchiveCard.rank)).all()
        return {"items": [{"hero": hero, "rank": rank, "count": count} for hero, rank, count in rows]}

    @router.get("/archive/openings")
    def history(response: Response, offset: int = Query(default=0, ge=0, le=100000),
                scope: EconomyScope = "REAL",
                user: User = Depends(require_user), db: Session = Depends(get_db)):
        no_store(response)
        statement = select(ArchiveOperation).where(ArchiveOperation.user_id == user.id, ArchiveOperation.scope == scope,
                                                    ArchiveOperation.kind.not_in(("DAILY_PACK_REPLAY", "SOUL_EXTRACTION")))
        total = db.scalar(select(func.count()).select_from(statement.subquery()))
        rows = db.scalars(statement.order_by(ArchiveOperation.created_at.desc(), ArchiveOperation.id).offset(offset).limit(10)).all()
        return {"items": [service.receipt_payload(row) for row in rows], "total": total}

    @router.get("/archive/openings/{operation_id}")
    def opening(operation_id: UUID, response: Response, scope: EconomyScope = "REAL",
                user: User = Depends(require_user), db: Session = Depends(get_db)):
        """Recover the immutable draw without consuming another entitlement or creating a replay alias."""
        no_store(response)
        operation = db.scalar(select(ArchiveOperation).where(
            ArchiveOperation.id == str(operation_id), ArchiveOperation.user_id == user.id,
            ArchiveOperation.scope == scope, ArchiveOperation.kind.in_(PACK_SOURCES),
        ))
        if not operation or not operation.result.get("items"):
            raise HTTPException(404, "Открытие не найдено / Opening not found")
        return {"operation": service.receipt_payload(operation)}

    @router.get("/archive/requests/{request_key}")
    def request_result(request_key: UUID, response: Response, user: User = Depends(require_user), db: Session = Depends(get_db)):
        no_store(response)
        lock_user(db, user.id)
        operation = db.scalar(select(ArchiveOperation).where(ArchiveOperation.user_id == user.id,
                                                             ArchiveOperation.request_key == str(request_key)))
        return {"operation": service.receipt_payload(operation) if operation else None}

    @router.get("/archive/showcase")
    def showcase(response: Response, user: User = Depends(require_user), db: Session = Depends(get_db)):
        no_store(response)
        return service.showcase_settings(db, user.id)

    @router.put("/archive/showcase", dependencies=[Depends(require_csrf)])
    def save_showcase(payload: Showcase, user: User = Depends(require_user), db: Session = Depends(get_db)):
        lock_user(db, user.id)
        apply_showcase(db, user.id, payload)
        db.commit()
        return service.showcase_settings(db, user.id)

    @router.get("/public/players/{slug}/archive/cards/{card_id}/image")
    def public_image(slug: str, card_id: UUID, db: Session = Depends(get_db)):
        profile = db.scalar(select(PublicProfile).join(User, PublicProfile.user_id == User.id).where(
            PublicProfile.slug == slug, PublicProfile.is_public.is_(True), User.status == "ACTIVE"))
        show = db.get(ArchiveShowcase, profile.user_id) if profile else None
        if not show or not show.is_public or str(card_id) not in show.card_ids or not service.owns_card(db, show.user_id, str(card_id)):
            raise HTTPException(404, "Image not found")
        card = db.get(ArchiveCard, str(card_id))
        if not card or not card.image_data:
            raise HTTPException(404, "Image not found")
        return Response(card.image_data, media_type="image/webp", headers={"Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff"})

    @router.get("/owner/archive/packs")
    def own_packs(response: Response, offset: int = Query(default=0, ge=0, le=100000),
                  owner: User = Depends(require_permission("packs.manage")), db: Session = Depends(get_db)):
        no_store(response)
        return packs(db, offset, owner=True, user_id=owner.id)

    @router.post("/owner/archive/packs/preview", dependencies=[Depends(require_csrf)])
    def preview(payload: PackDesign, owner: User = Depends(require_permission("packs.manage")), db: Session = Depends(get_db)):
        if payload.kind == WINTER_PACK_KIND:
            require_winter_owner(owner)
        config = service.configuration(db, payload)
        is_v2 = config.get("rule_version") == service.pack_rules.RULE_VERSION
        return {"recommendation": service.v2_recommendation(config) if is_v2 else service.recommendation(config["entries"], config["draws"]),
                "odds": service.pack_rules.slot_odds("ORDINARY") if is_v2 else service.rank_odds(config["entries"])}

    @router.post("/owner/archive/packs", dependencies=[Depends(require_csrf)])
    def create(payload: PackDesign, owner: User = Depends(require_permission("packs.manage")), db: Session = Depends(get_db)):
        winter = payload.kind == WINTER_PACK_KIND
        if winter:
            require_winter_owner(owner)
        lock_user(db, owner.id)
        config = service.configuration(db, payload)
        pack = ArchivePack(creator_id=owner.id, active=payload.active, starter=payload.starter,
                           season=WINTER_SEASON if winter else None)
        db.add(pack)
        db.flush()
        version = ArchivePackVersion(pack_id=pack.id, revision=1, config=config)
        db.add(version)
        service.audit(db, owner.id, "pack_created", pack.id, {"revision": 1, "active": pack.active, "starter": pack.starter})
        db.commit()
        return {"pack": service.pack_payload(db, pack, detailed=True, version=version)}

    @router.put("/owner/archive/packs/{pack_id}", dependencies=[Depends(require_csrf)])
    def edit(pack_id: UUID, payload: PackEdit, owner: User = Depends(require_permission("packs.manage")), db: Session = Depends(get_db)):
        lock_user(db, owner.id)
        pack = db.scalar(select(ArchivePack).where(ArchivePack.id == str(pack_id)).with_for_update())
        if not pack:
            raise HTTPException(404, "Pack not found")
        if pack.revision != payload.revision:
            raise HTTPException(409, "Конверт изменился. Обновите редактор / Refresh pack editor")
        previous = service.pack_version(db, pack)
        if "kind" not in payload.model_fields_set and previous.config.get("kind") in (*service.pack_rules.PRESETS, WINTER_PACK_KIND):
            payload = payload.model_copy(update={"kind": previous.config["kind"]})
        if pack.season or payload.kind == WINTER_PACK_KIND:
            require_winter_owner(owner)
            if bool(pack.season) != (payload.kind == WINTER_PACK_KIND):
                raise HTTPException(422, "Тип сезонного пака нельзя изменить / Seasonal pack type is fixed")
        config = service.configuration(db, payload)
        pack.revision += 1
        pack.active, pack.starter, pack.updated_at = payload.active, payload.starter, utcnow()
        version = ArchivePackVersion(pack_id=pack.id, revision=pack.revision, config=config)
        db.add(version)
        service.audit(db, owner.id, "pack_updated", pack.id, {"revision": pack.revision, "active": pack.active, "starter": pack.starter})
        db.commit()
        return {"pack": service.pack_payload(db, pack, detailed=True, version=version)}

    @router.post("/owner/archive/packs/{pack_id}/pause", dependencies=[Depends(require_csrf)])
    def pause(pack_id: UUID, payload: Revision, owner: User = Depends(require_permission("packs.manage")), db: Session = Depends(get_db)):
        lock_user(db, owner.id)
        pack = db.scalar(select(ArchivePack).where(ArchivePack.id == str(pack_id)).with_for_update())
        if not pack or pack.revision != payload.revision:
            raise HTTPException(409, "Обновите конверт / Refresh pack")
        if pack.season:
            require_winter_owner(owner)
        previous = service.pack_version(db, pack)
        pack.active = False
        pack.revision += 1
        pack.updated_at = utcnow()
        version = ArchivePackVersion(pack_id=pack.id, revision=pack.revision, config=previous.config)
        db.add(version)
        service.audit(db, owner.id, "pack_paused", pack.id, {"revision": pack.revision})
        db.commit()
        return {"pack": service.pack_payload(db, pack, version=version)}

    @router.post("/owner/archive/tokens", dependencies=[Depends(require_csrf)])
    def grant_tokens(payload: GrantTokens, owner: User = Depends(require_permission("archive.grant_self")), db: Session = Depends(get_db)):
        retired_player_feature(owner)
        kind = "OWNER_REAL_ADJUSTMENT" if payload.scope == "REAL" else "OWNER_TOKENS"
        operation, replay = service.begin(db, owner.id, kind, payload.request_key,
                                           {"delta": payload.delta, "note": payload.note}, scope=payload.scope)
        if replay:
            return service.receipt_payload(operation)
        service.audit(db, owner.id, "owner_grant_tokens", operation.id, {"delta": payload.delta, "note": payload.note,
                                                                       "scope": payload.scope, "recipient_id": owner.id})
        return service.finish(db, operation, delta=payload.delta, allow_debt=payload.scope == "REAL")

    @router.post("/owner/archive/cards/{card_id}/grant", dependencies=[Depends(require_csrf)])
    def grant_card(card_id: UUID, payload: GrantCard, owner: User = Depends(require_permission("archive.grant_self")), db: Session = Depends(get_db)):
        if payload.scope == "REAL":
            require_reward_owner(owner)
        return service.acquire(db, owner.id, str(card_id), payload, owner=True)

    @router.post("/admin/users/{user_id}/rewards/cards/{card_id}", dependencies=[Depends(require_csrf)])
    def grant_player_card(user_id: UUID, card_id: UUID, payload: OwnerCardGrant, response: Response,
                          owner: User = Depends(require_reward_owner), db: Session = Depends(get_db)):
        no_store(response)
        return owner_rewards.grant_card(db, owner.id, str(user_id), str(card_id), payload)

    @router.post("/admin/users/{user_id}/rewards/packs/{pack_id}", dependencies=[Depends(require_csrf)])
    def grant_player_pack(user_id: UUID, pack_id: UUID, payload: OwnerPackGrant, response: Response,
                          owner: User = Depends(require_reward_owner), db: Session = Depends(get_db)):
        no_store(response)
        return owner_rewards.grant_pack(db, owner.id, str(user_id), str(pack_id), payload)

    return router

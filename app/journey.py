"""Private Journey endpoints and owner controls under the existing session and TOTP gates."""
from __future__ import annotations

from datetime import timedelta
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from .db import get_db
from .journey_models import JourneyAward, JourneyAwardEvent, JourneyPolicy, JourneyQueue, JourneyState
from .models import AuditLog, User, utcnow
from .services.archive import aware, lock_user
from .services.auth import require_csrf, require_user
from .services.journey_catalog import DEFINITIONS, active_seasons
from .services.journey_queue import enqueue
from .services.journey_view import CATALOGUE, LEGACY, LIMITS, SEARCH, SLOTS, Journey, iso, rewards

Key = Annotated[str, Field(min_length=1, max_length=128)]


def private(response: Response):
    response.headers["Cache-Control"] = "private, no-store"


router = APIRouter(prefix="/api/journey", tags=["Personal progress"], dependencies=[Depends(private)])


class Goal(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    metric: Key
    target: int = Field(ge=1, le=1_000_000)


class Preferences(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    goals: list[Goal] = Field(default_factory=list, max_length=5)
    favorites: list[Key] = Field(default_factory=list, max_length=12)
    showcase: list[Key] = Field(default_factory=list, max_length=3)
    title_id: Key | None = None
    frame_id: Key | None = None
    background_id: Key | None = None
    publish: bool = False


@router.get("")
def overview(user: User = Depends(require_user), db: Session = Depends(get_db)):
    return Journey(db, user).summary()


@router.get("/achievements")
def achievements(
    category: str = Query("", max_length=32),
    hero_id: int | None = Query(None, ge=1, le=10000),
    rarity: str = Query("", max_length=24),
    q: str = Query("", max_length=100),
    status: Literal["", "earned", "locked", "near", "secret", "archived", "unavailable", "favorite", "reward"] = "",
    sort: Literal["near", "recent", "rarity", "series"] = "series",
    page: int = Query(1, ge=1, le=10000), limit: int = Query(24, ge=1, le=60),
    user: User = Depends(require_user), db: Session = Depends(get_db),
):
    return Journey(db, user).page(category=category, hero_id=hero_id, rarity=rarity,
                                  q=q, status=status, sort=sort, page=page, limit=limit)


@router.patch("", dependencies=[Depends(require_csrf)])
def update(changes: Preferences, user: User = Depends(require_user), db: Session = Depends(get_db)):
    owner = lock_user(db, user.id)
    journey = Journey(db, owner)
    fields = changes.model_dump(exclude_unset=True)
    if not fields:
        raise HTTPException(422, "Нет изменений / No changes")
    if len({g.metric for g in changes.goals}) != len(changes.goals) or any(
        g.target > (journey.total if g.metric == "achievements" else LIMITS.get(g.metric, 0)) for g in changes.goals
    ):
        raise HTTPException(422, "Проверьте метрики и цели / Check goal metrics and targets")
    for keys in (changes.showcase, changes.favorites):
        if len(set(keys)) != len(keys):
            raise HTTPException(422, "Повторяющиеся печати / Duplicate seals")
    if any(k not in CATALOGUE or journey.hidden(CATALOGUE[k]) for k in changes.favorites):
        raise HTTPException(422, "Печать недоступна / Seal unavailable")
    if any(not journey.owned(k) for k in changes.showcase) or any(
        key is not None and not journey.owned(key, slot)
        for slot in SLOTS for key in [getattr(changes, slot + "_id")]
    ):
        raise HTTPException(422, "Награда недоступна / Reward unavailable")
    for name, value in fields.items():
        setattr(journey.pref, name, value)
    db.add(journey.pref)
    if "publish" in fields:
        db.add(AuditLog(user_id=user.id, action="journey.visibility", entity_type="journey",
                        entity_id=user.id, data={"publish": changes.publish}))
    db.commit()
    return journey.summary()


@router.post("/refresh", dependencies=[Depends(require_csrf)], status_code=202)
def refresh(user: User = Depends(require_user), db: Session = Depends(get_db)):
    lock_user(db, user.id)
    current = db.get(JourneyQueue, user.id)
    if current and not current.last_error:
        return {"status": "pending"}
    state = db.get(JourneyState, user.id)
    cutoff = utcnow() - timedelta(minutes=1)
    if (state and aware(state.updated_at) > cutoff) or (current and aware(current.available_at) > utcnow()):
        raise HTTPException(429, "Обновление уже запланировано или выполнено / Already scheduled or refreshed")
    enqueue(db, user.id)
    db.commit()
    return {"status": "pending"}


class PolicyChange(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    enabled: bool
    reward_enabled: bool
    expected_updated_at: str | None = Field(max_length=50)
    reason: str = Field(min_length=3, max_length=240)


def build_admin_router(require_owner):
    owner = APIRouter(prefix="/api/owner/journey", tags=["Personal progress"],
                      dependencies=[Depends(private), Depends(require_owner)])

    @owner.get("")
    def catalogue(q: str = Query("", max_length=100), offset: int = Query(0, ge=0, le=10000),
                  db: Session = Depends(get_db)):
        term = q.strip().casefold()
        matches = [i for i in CATALOGUE.values() if term in SEARCH[i.id] or term in i.id or term in i.category]
        batch = matches[offset:offset + 20]
        keys = [i.id for i in batch]
        policies = {p.achievement_id: p for p in db.scalars(select(JourneyPolicy).where(
            JourneyPolicy.achievement_id.in_(keys)))}
        counts = dict(db.execute(select(JourneyAward.achievement_id, func.count()).where(
            JourneyAward.achievement_id.in_(keys)).group_by(JourneyAward.achievement_id)).all())
        seasons = active_seasons(db)
        items = []
        for i in batch:
            p = policies.get(i.id)
            items.append({
                "id": i.id, "title": i.title, "description": i.description, "source": i.source,
                "version": i.version, "awarded": counts.get(i.id, 0) if i.id not in LEGACY else None,
                "season": i.season, "archived": bool(i.season and i.season not in seasons),
                "enabled": i.enabled and (not p or p.enabled), "reward_enabled": not p or p.reward_enabled,
                "editable": i.enabled and i.id in DEFINITIONS, "rewards": rewards(i),
                "updated_at": iso(p.updated_at) if p else None,
            })
        failed = db.scalars(select(JourneyQueue).where(JourneyQueue.last_error.is_not(None))
                            .order_by(JourneyQueue.pending_since).limit(10))
        events = db.scalars(select(JourneyAwardEvent).where(JourneyAwardEvent.action.in_(("correct", "revoke")))
                            .order_by(JourneyAwardEvent.recorded_at.desc()).limit(10))
        return {"items": items, "total": len(matches),
                "pending": db.scalar(select(func.count()).select_from(JourneyQueue)),
                "errors": [{"user_id": r.user_id, "error": r.last_error, "attempts": r.attempts} for r in failed],
                "corrections": [{"user_id": e.user_id, "id": e.achievement_id, "action": e.action,
                                 "at": iso(e.recorded_at)} for e in events]}

    @owner.patch("/{key}", dependencies=[Depends(require_csrf)])
    def policy(key: str, change: PolicyChange, admin: User = Depends(require_owner), db: Session = Depends(get_db)):
        if key not in DEFINITIONS or not DEFINITIONS[key].enabled:
            raise HTTPException(422, "Это условие нельзя изменить / Read-only condition")
        if len(change.reason.strip()) < 3:
            raise HTTPException(422, "Укажите причину / Reason required")
        p = db.get(JourneyPolicy, key, with_for_update=True)
        if change.expected_updated_at != (iso(p.updated_at) if p else None):
            raise HTTPException(409, "Каталог изменился / Reload the catalogue")
        if not p:
            p = JourneyPolicy(achievement_id=key, enabled=True, reward_enabled=True)
        previous = {"enabled": p.enabled, "reward_enabled": p.reward_enabled}
        p.enabled, p.reward_enabled, p.updated_at = change.enabled, change.reward_enabled, utcnow()
        db.add(p)
        db.add(AuditLog(user_id=admin.id, action="journey.policy", entity_type="achievement",
                        entity_id=key, data={"previous": previous, **change.model_dump()}))
        try:
            db.commit()
        except IntegrityError as exc:
            db.rollback()
            raise HTTPException(409, "Каталог изменился / Reload the catalogue") from exc
        return {"updated_at": iso(p.updated_at)}

    @owner.post("/recalculate/{user_id}", dependencies=[Depends(require_csrf)], status_code=202)
    def recalculate(user_id: str, admin: User = Depends(require_owner), db: Session = Depends(get_db)):
        lock_user(db, user_id)
        enqueue(db, user_id)
        db.add(AuditLog(user_id=admin.id, action="journey.recalculate", entity_type="journey",
                        entity_id=user_id, data={"scope": "single_user"}))
        db.commit()
        return {"status": "pending"}

    return owner

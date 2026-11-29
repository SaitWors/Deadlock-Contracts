"""Player Souls operations and the existing owner console's economy controls."""
from datetime import date
from typing import Literal
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from pydantic import Field, field_validator, model_validator
from sqlalchemy.orm import Session

from .community import Strict, no_store
from .db import get_db
from .models import AuditLog, User
from .services import soul_extraction, souls
from .services.auth import require_csrf, require_user


class Selection(Strict):
    item_id: UUID | None = None
    design_id: UUID | None = None
    quantity: int | None = Field(default=None, ge=1, le=soul_extraction.MAX_BATCH, strict=True)
    include_rare: bool = Field(default=False, strict=True)
    exclude_design_ids: list[UUID] = Field(default_factory=list, max_length=500)

    @model_validator(mode="after")
    def validate_target(self):
        if self.item_id and (self.design_id or self.quantity) or self.quantity and not self.design_id:
            raise ValueError("Choose an instance or one design before setting the quantity")
        if self.exclude_design_ids and (self.item_id or self.design_id):
            raise ValueError("Exclusions apply to bulk extraction")
        return self

    def selection(self):
        result = self.model_dump(mode="json", include=set(Selection.model_fields))
        result["exclude_design_ids"] = sorted(set(result["exclude_design_ids"]))
        return result


class Extraction(Selection):
    request_key: UUID
    quote: str = Field(pattern=r"^[0-9a-f]{64}$")


class Purchase(Strict):
    request_key: UUID
    expected_price: int = Field(ge=1, le=1_000_000_000, strict=True)
    policy_revision: int = Field(ge=1, strict=True)
    pack_version: UUID
    claim_day: date


class PolicyPatch(Strict):
    revision: int = Field(ge=1, strict=True)
    version: str | None = None
    duplicate_protection: bool | None = Field(default=None, strict=True)
    extraction_enabled: bool | None = Field(default=None, strict=True)
    envelopes_enabled: bool | None = Field(default=None, strict=True)
    rewards_enabled: bool | None = Field(default=None, strict=True)

    @field_validator("version")
    @classmethod
    def known_version(cls, value):
        if value not in souls.POLICIES:
            raise ValueError("Unknown policy version")
        return value


class Correction(Strict):
    reason: str = Field(min_length=8, max_length=300)

    @field_validator("reason", mode="before")
    @classmethod
    def strip_reason(cls, value):
        return value.strip() if isinstance(value, str) else value


def _attempt(db, user_id, action, run):
    try:
        return run()
    except HTTPException as error:
        db.rollback()
        if error.status_code == 409:
            # No identifiers of affected items, request keys or client-supplied data.
            db.add(AuditLog(user_id=user_id, action="souls.rejected", entity_type="souls",
                            entity_id=action, data={"code": error.detail}))
            db.commit()
        raise


def build_router(require_owner):
    router = APIRouter(prefix="/api", tags=["Souls"])

    @router.get("/archive/souls")
    def balance(response: Response, user: User = Depends(require_user), db: Session = Depends(get_db)):
        no_store(response)
        return souls.wallet(db, user.id)

    @router.get("/archive/souls/history")
    def history(response: Response, offset: int = Query(0, ge=0, le=100_000),
                user: User = Depends(require_user), db: Session = Depends(get_db)):
        no_store(response)
        return souls.history(db, user.id, offset=offset)

    @router.get("/archive/souls/collection")
    def collection(response: Response, user: User = Depends(require_user), db: Session = Depends(get_db)):
        no_store(response)
        return soul_extraction.collection(db, user.id)

    @router.get("/archive/souls/copies/{design_id}")
    def copies(design_id: UUID, response: Response, offset: int = Query(0, ge=0, le=100_000),
               user: User = Depends(require_user), db: Session = Depends(get_db)):
        no_store(response)
        return soul_extraction.copies(db, user.id, str(design_id), offset=offset)

    @router.post("/archive/souls/extract/preview", dependencies=[Depends(require_csrf)])
    def preview(payload: Selection, response: Response,
                user: User = Depends(require_user), db: Session = Depends(get_db)):
        no_store(response)
        return soul_extraction.preview(db, user.id, payload.selection())

    @router.post("/archive/souls/extract", dependencies=[Depends(require_csrf)])
    def extract(payload: Extraction, response: Response,
                user: User = Depends(require_user), db: Session = Depends(get_db)):
        no_store(response)
        return _attempt(db, user.id, "extraction", lambda: soul_extraction.confirm(
            db, user.id, payload.request_key, payload.selection(), payload.quote,
        ))

    @router.get("/archive/souls/envelope")
    def envelope(response: Response, user: User = Depends(require_user), db: Session = Depends(get_db)):
        no_store(response)
        return souls.envelope_status(db, user.id)

    @router.post("/archive/souls/envelope", dependencies=[Depends(require_csrf)])
    def purchase(payload: Purchase, response: Response,
                 user: User = Depends(require_user), db: Session = Depends(get_db)):
        no_store(response)
        return _attempt(db, user.id, "envelope", lambda: souls.purchase(db, user.id, payload))

    @router.get("/owner/archive/souls")
    def report(response: Response, days: Literal["7", "30", "90"] = "30",
               owner: User = Depends(require_owner), db: Session = Depends(get_db)):
        no_store(response)
        return souls.report(db, int(days))

    @router.get("/owner/archive/souls/history")
    def admin_history(response: Response, offset: int = Query(0, ge=0, le=100_000),
                      owner: User = Depends(require_owner), db: Session = Depends(get_db)):
        no_store(response)
        return souls.history(db, offset=offset)

    @router.patch("/owner/archive/souls/policy", dependencies=[Depends(require_csrf)])
    def policy(payload: PolicyPatch, response: Response,
               owner: User = Depends(require_owner), db: Session = Depends(get_db)):
        no_store(response)
        changes = payload.model_dump(exclude_none=True, exclude={"revision", "version"})
        if payload.version is not None:
            changes["policy_version"] = payload.version
        return souls.change_policy(db, owner.id, payload.revision, changes)

    @router.post("/owner/archive/souls/cases/{case_id}/correct", dependencies=[Depends(require_csrf)])
    def correct(case_id: UUID, payload: Correction, response: Response,
                owner: User = Depends(require_owner), db: Session = Depends(get_db)):
        from .services.soul_case_rewards import correct_reward
        no_store(response)
        return correct_reward(db, str(case_id), owner.id, payload.reason)

    return router

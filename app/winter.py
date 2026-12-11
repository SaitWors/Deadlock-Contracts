from datetime import timedelta, timezone
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Path, Response
from pydantic import AwareDatetime, Field, model_validator
from sqlalchemy.orm import Session

from .community import Strict, no_store
from .db import get_db
from .models import User
from .services import winter
from .services.auth import current_user_optional, require_csrf, require_user


class WinterSettings(Strict):
    revision: int = Field(ge=0, strict=True)
    starts_at: AwareDatetime
    ends_at: AwareDatetime
    claims_end_at: AwareDatetime
    theme_enabled: bool
    tree_enabled: bool
    thresholds: list[Annotated[int, Field(ge=1, le=100_000, strict=True)]] = Field(min_length=7, max_length=7)
    minimum_contribution: int = Field(ge=1, le=100_000, strict=True)
    reward_stages: list[Annotated[int, Field(ge=1, le=7, strict=True)]] = Field(max_length=7)
    pack_id: UUID | None = None

    @model_validator(mode="after")
    def consistent_rules(self):
        for key in ("starts_at", "ends_at", "claims_end_at"):
            setattr(self, key, getattr(self, key).astimezone(timezone.utc))
        if not self.starts_at < self.ends_at <= self.claims_end_at <= self.ends_at + timedelta(days=30):
            raise ValueError("Check the season dates and claim period (up to 30 days)")
        if self.thresholds != sorted(set(self.thresholds)):
            raise ValueError("Tree thresholds must increase in order")
        if self.reward_stages != sorted(set(self.reward_stages)):
            raise ValueError("Select each reward stage only once in order")
        return self


def build_router(require_winter_owner):
    router = APIRouter(prefix="/api", tags=["Winter Ritual"])

    @router.get("/public/winter")
    def status(response: Response, details: bool = False, user: User | None = Depends(current_user_optional),
               db: Session = Depends(get_db)):
        no_store(response)
        return winter.public_status(db, user.id if user else None, include_pack=details)

    @router.get("/owner/winter")
    def owner_status(response: Response, owner: User = Depends(require_winter_owner),
                     db: Session = Depends(get_db)):
        no_store(response)
        return winter.admin_status(db)

    @router.put("/owner/winter", dependencies=[Depends(require_csrf)])
    def save(payload: WinterSettings, response: Response, owner: User = Depends(require_winter_owner),
             db: Session = Depends(get_db)):
        no_store(response)
        return winter.configure(db, owner.id, payload)

    @router.post("/winter/rewards/{stage}/claim", dependencies=[Depends(require_csrf)])
    def claim(stage: Annotated[int, Path(ge=1, le=7)], response: Response, user: User = Depends(require_user),
              db: Session = Depends(get_db)):
        no_store(response)
        return winter.claim(db, user.id, stage)

    return router

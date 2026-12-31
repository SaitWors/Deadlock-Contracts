from __future__ import annotations

import json
import logging
import re
import secrets
from urllib.parse import urlparse
from collections import Counter
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Literal
from uuid import NAMESPACE_URL, UUID, uuid5
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from fastapi import Depends, FastAPI, HTTPException, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, PlainTextResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import String, and_, cast, delete, exists, func, or_, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, selectinload, undefer
from starlette.middleware.trustedhost import TrustedHostMiddleware

from .config import SUPPORT_BOT_URL, settings
from . import seo
from .db import Base, SessionLocal, engine, get_db
from .community import router as community_router
from .archive_packs import Showcase, apply_showcase
from .services import profile_design
from .services.archive import lock_user
from .case_completion import router as case_completion_router
from .companion_feedback import router as companion_feedback_router
from .contract_relay import build_admin_router as build_contract_relay_admin_router, player_router as contract_relay_player_router
from .relay_protocol import build_admin_router as build_relay_protocol_admin_router, router as relay_protocol_router
from .personal_progress import router as personal_progress_router
from .journey import build_admin_router as build_journey_admin_router, router as journey_router
from .services.journey_view import public_decoration
from .foundation_banner import router as foundation_banner_router
from .foundation_overview import router as foundation_overview_router
from .services.personal_progress import build_personal_progress
from .services.match_tracker import (
    MATCH_TRACKER_MIN_VERSION,
    recent_tracked_matches,
    recover_tracked_match,
    tracker_request_id,
)
from .services.achievements import achievement_collection, awarded_contract_filter
from .services.bureaus import leave_for_account_deletion, profile_bureau
from .models import (
    AuditLog,
    AutoReviewCase,
    BoardMatchCandidate,
    EvidenceFile,
    EvidenceSubmission,
    BoardOption,
    CompanionDevice,
    CompanionEvent,
    CompanionMatchEvidence,
    CompanionPairing,
    ContractBoard,
    ContractRelayConnection,
    Evaluation,
    Job,
    Match,
    MatchParticipant,
    MissionDefinition,
    OpenIDState,
    PublicProfile,
    RewardLedgerEntry,
    SessionToken,
    SystemAnnouncement,
    User,
    OutboxEvent,
)
from .security import RequestSecurityMiddleware, SecurityHeadersMiddleware, rate_limiter_ready
from .services.auth import (
    COOKIE_NAME,
    OPENID_COOKIE_NAME,
    begin_steam_login,
    clear_reviewer_access,
    clear_session,
    create_session,
    csrf_for_request,
    current_user_optional,
    fetch_steam_profile,
    get_or_create_steam_user,
    hash_token,
    has_reviewer_access,
    issue_reviewer_access,
    require_csrf,
    require_user,
    reviewer_access_available,
    verify_reviewer_access_code,
    verify_steam_callback,
)
from .services.companion import (
    acknowledge_pairing_link,
    approve_pairing_link,
    cancel_pairing_link,
    claim_pairing,
    claim_pairing_link,
    companion_version_supported,
    create_pairing,
    get_device_by_token,
    record_snapshot,
    select_primary_device,
    serialize_device,
    start_pairing_link,
)
from .services.gep_settlement import (
    finalize_gep_match,
    start_gep_attempt_lease,
)
from .services.contract_factory import GENERATOR_VERSION, generate_contracts_v2, preview_payload
from .services.boards import GAME_MODES, board_timestamp, ensure_daily_board, ensure_daily_boards, lock_board, normalize_mode, refresh_summary, reroll_board, serialize_board, today_utc
from .services.jobs import enqueue_job
from .services.seed import seed_missions
from .services.archive_seed import seed_archive_cards
from .services.totp import verify_totp
from .services.progression import user_progression
from .services.adaptive_profile import build_adaptive_profile
from .services.leaderboard import LeaderboardScope, TRUSTED_REWARD_SOURCES, public_leaderboard as build_public_leaderboard
from .services.localization import error_metadata, request_language
from .services.permissions import permissions_for_role, role_has_permission
from .services.public_badges import PUBLIC_BADGES, stored_public_badges
from .services.evaluator import capability_available
from .services.moderation import (
    ModerationError,
    decide_review,
    preview_review_decision,
)
from .services.review_claims import (
    ReviewClaimError,
    claim_review,
    mark_review_needs_info,
    release_review,
    review_claim_payload,
)
from .services.telegram_binding import (
    TelegramBindingError,
    binding_status as telegram_binding_status,
    create_link_token as create_telegram_link_token,
    revoke_binding_for_user as revoke_telegram_binding_for_user,
    revoke_self_binding as revoke_telegram_self_binding,
)
from .services.telegram_webhook import (
    TelegramWebhookError,
    process_update as process_telegram_update,
    verify_webhook_secret as verify_telegram_webhook_secret,
)
from .services.announcements import (
    AnnouncementError,
    active_announcements,
    announcement_metrics,
    cancel as cancel_announcement,
    change_end_time as change_announcement_end_time,
    create_draft as create_announcement_draft,
    duplicate_draft as duplicate_announcement_draft,
    list_admin_announcements,
    publish as publish_announcement,
    record_receipt as record_announcement_receipt,
    replace as replace_announcement,
    serialize_admin_announcement,
    serialize_announcement,
    serialize_receipt as serialize_announcement_receipt,
    update_draft as update_announcement_draft,
)

log = logging.getLogger(__name__)
STATIC = Path(__file__).parent / "static"


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class OverwolfQaAccessRequest(StrictModel):
    code: str = Field(min_length=32, max_length=128)


class LockRequest(StrictModel):
    option_ids: list[UUID] = Field(min_length=1, max_length=3)
    mode: Literal["STANDARD", "RANKED", "STREET_BRAWL"] = "STANDARD"


class MockMatchRequest(StrictModel):
    scenario: Literal["success", "mixed", "failure", "unknown_mode", "missing_data"] = "success"
    mode: Literal["STANDARD", "RANKED", "STREET_BRAWL"] = "STANDARD"




class AutoReviewDecisionItem(StrictModel):
    option_id: UUID
    status: Literal["COMPLETED", "FAILED", "VOID"]
    progress_current: float | None = None
    explanation: str = Field(min_length=5, max_length=800)


class AutoReviewDecisionRequest(StrictModel):
    status: Literal["RESOLVED", "REJECTED"] = "RESOLVED"
    reason_code: Literal[
        "NOT_COMPLETED",
        "INSUFFICIENT_EVIDENCE",
        "INVALID_MATCH",
        "IDENTITY_MISMATCH",
        "DATA_CONFLICT",
        "POLICY_VIOLATION",
        "OTHER",
    ] | None = None
    reviewer_note: str = Field(default="", max_length=1500)
    options: list[AutoReviewDecisionItem] = Field(default_factory=list, max_length=3)


class AutoReviewClaimRequest(StrictModel):
    force: bool = False


class AutoReviewNeedsInfoRequest(StrictModel):
    note: str = Field(min_length=5, max_length=1500)


class AdminTotpRequest(StrictModel):
    code: str = Field(min_length=6, max_length=6, pattern=r"^\d{6}$")


class AdminJobRetryRequest(StrictModel):
    reason: str = Field(min_length=3, max_length=300)


class AdminOutboxReplayRequest(StrictModel):
    reason: str = Field(min_length=3, max_length=300)


class AdminAnnouncementDraftRequest(StrictModel):
    expected_revision: int | None = Field(default=None, ge=1)
    severity: Literal[
        "INFO", "SUCCESS", "WARNING", "MAINTENANCE", "CRITICAL", "EVENT"
    ]
    presentation: Literal["BANNER", "TOAST", "MODAL"]
    effect: Literal[
        "NONE",
        "FADE_SLIDE",
        "STAMP_IN",
        "SOFT_GLOW",
        "SCANLINE_ONCE",
        "CONFETTI_ONCE",
    ] = "NONE"
    dismiss_policy: Literal[
        "DISMISSIBLE", "ACK_REQUIRED", "NON_DISMISSIBLE"
    ] = "DISMISSIBLE"
    title_ru: str = Field(min_length=3, max_length=160)
    body_ru: str = Field(min_length=3, max_length=2000)
    title_en: str | None = Field(default=None, max_length=160)
    body_en: str | None = Field(default=None, max_length=2000)
    cta_label_ru: str | None = Field(default=None, max_length=64)
    cta_label_en: str | None = Field(default=None, max_length=64)
    cta_url: str | None = Field(default=None, max_length=500)
    surfaces: list[
        Literal[
            "SITE_PUBLIC",
            "SITE_DASHBOARD",
            "COMPANION_DESKTOP",
            "COMPANION_OVERLAY",
        ]
    ] = Field(min_length=1, max_length=4)
    audiences: list[
        Literal[
            "ALL", "ANONYMOUS", "AUTHENTICATED", "PLAYERS", "TESTERS", "STAFF"
        ]
    ] = Field(min_length=1, max_length=6)
    priority: int = Field(default=50, ge=0, le=100)
    show_countdown: bool = False


class AdminAnnouncementPublishRequest(StrictModel):
    expected_revision: int = Field(ge=1)
    starts_at: datetime
    ends_at: datetime
    reason: str = Field(min_length=3, max_length=300)
    confirm_text: Literal["PUBLISH"]


class AdminAnnouncementCancelRequest(StrictModel):
    expected_revision: int = Field(ge=1)
    reason: str = Field(min_length=3, max_length=300)


class AdminAnnouncementReplaceRequest(AdminAnnouncementPublishRequest):
    replacement_id: UUID
    replacement_expected_revision: int = Field(ge=1)


class AdminAnnouncementEndTimeRequest(StrictModel):
    expected_revision: int = Field(ge=1)
    ends_at: datetime
    reason: str = Field(min_length=3, max_length=300)


class AdminAnnouncementPreviewRequest(StrictModel):
    locale: Literal["ru", "en"] = "ru"


class AnnouncementReceiptRequest(StrictModel):
    revision: int = Field(ge=1)
    surface: Literal[
        "SITE_PUBLIC",
        "SITE_DASHBOARD",
        "COMPANION_DESKTOP",
        "COMPANION_OVERLAY",
    ]
    action: Literal["SEEN", "DISMISSED", "ACKNOWLEDGED"]


class AdminIdentityUpdateRequest(StrictModel):
    access_role: Literal["PLAYER", "TESTER", "MODERATOR", "ADMIN"]
    badges: list[Literal["DEVELOPER", "STREAMER", "EARLY_TESTER", "CONTRIBUTOR"]] = Field(default_factory=list, max_length=4)


class AdminUserStatusRequest(StrictModel):
    status: Literal["ACTIVE", "SUSPENDED"]
    reason: str = Field(min_length=3, max_length=300)


class AdminXpAdjustRequest(StrictModel):
    delta: int = Field(ge=-100000, le=100000)
    reason: str = Field(min_length=3, max_length=300)
    request_key: UUID


class AdminMissionUpdateRequest(StrictModel):
    title: str | None = Field(default=None, min_length=3, max_length=160)
    description: str | None = Field(default=None, min_length=5, max_length=1200)
    title_en: str | None = Field(default=None, min_length=3, max_length=160)
    description_en: str | None = Field(default=None, min_length=5, max_length=1200)
    target: float | None = Field(default=None, ge=0, le=100000000)
    reward_xp: int | None = Field(default=None, ge=0, le=10000)
    base_xp: int | None = Field(default=None, ge=0, le=10000)
    difficulty: Literal["LIGHT", "FOCUSED", "HARD", "EXTREME"] | None = None
    rarity: Literal["COMMON", "UNCOMMON", "RARE", "EPIC"] | None = None
    drop_weight: float | None = Field(default=None, gt=0, le=100)
    drop_chance_pct: float | None = Field(default=None, ge=0, le=100)
    category: Literal["COMBAT", "SUPPORT", "ECONOMY", "SURVIVAL"] | None = None
    status: Literal["DRAFT", "PUBLISHED", "DISABLED"] | None = None


class PublicProfileUpdateRequest(StrictModel):
    slug: str = Field(min_length=3, max_length=32, pattern=r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
    headline: str = Field(default="", max_length=96)
    bio: str = Field(default="", max_length=360)
    theme: Literal["DOSSIER", "NOIR", "SIGNAL"] = "DOSSIER"
    is_public: bool = False
    show_stats: bool = True
    show_showcase: bool = True
    show_links: bool = True
    links: dict[str, str] = Field(default_factory=dict)
    showcase_order: list[Literal["contracts", "achievements", "bureau", "bio", "cards"]] = Field(
        default_factory=lambda: ["contracts", "achievements", "bureau"], min_length=3, max_length=5)
    expected_revision: int | None = Field(default=None, ge=0, strict=True)
    appearance: profile_design.Appearance | None = None
    looks: list[profile_design.Look] | None = Field(default=None, max_length=3)
    avatar_image: str | None = Field(default=None, max_length=400_000)
    cover_image: str | None = Field(default=None, max_length=400_000)
    card_showcase: Showcase | None = None
    pinned_contract_ids: list[UUID] = Field(default_factory=list, max_length=3)
    featured_achievement: str | None = Field(default=None, max_length=32)
    show_achievements: bool = True
    show_bureau: bool = False


class PreferenceUpdateRequest(StrictModel):
    locale: Literal["ru", "en"]
    timezone: str = Field(min_length=1, max_length=64, pattern=r"^[A-Za-z0-9_+./-]+$")


class AdminGeneratorPreviewRequest(StrictModel):
    mode: Literal["STANDARD", "RANKED", "STREET_BRAWL"]
    boards: int = Field(default=10, ge=1, le=40)
    seed_prefix: str = Field(default="admin-preview", min_length=1, max_length=80, pattern=r"^[A-Za-z0-9._:-]+$")


class CompanionDeviceRequest(StrictModel):
    device_id: str = Field(min_length=8, max_length=120, pattern=r"^[A-Za-z0-9._:-]+$")
    label: str = Field(default="Deadlock Contracts Companion", min_length=3, max_length=120)
    version: str | None = Field(default=None, max_length=32)


class CompanionClaimRequest(CompanionDeviceRequest):
    code: str = Field(min_length=8, max_length=12)


class CompanionLinkClaimRequest(CompanionDeviceRequest):
    verifier: str = Field(pattern=r"^[A-Za-z0-9_-]{43}$")


class CompanionLinkApprovalRequest(StrictModel):
    challenge: str = Field(pattern=r"^[0-9]{10}\.[0-9a-f]{64}\.[0-9a-f]{64}$")


MAX_MATCH_ID = 2**63 - 1


class CompanionAttemptStartRequest(StrictModel):
    session_id: str = Field(
        min_length=8,
        max_length=80,
        pattern=r"^[A-Za-z0-9._:-]+$",
    )
    steam_id64: int = Field(ge=1)
    game_match_mode: Literal[
        "STANDARD",
        "RANKED",
        "STREET_BRAWL",
    ]
    # Overwolf emits match_start independently from the match_id info update,
    # therefore an exact Match ID is allowed to arrive on an idempotent retry.
    match_id: int | None = Field(default=None, ge=1, le=MAX_MATCH_ID)
    version: str | None = Field(default=None, max_length=32)


class CompanionLiveStats(StrictModel):
    hero_id: int | None = Field(default=None, ge=0, le=10_000)
    kills: int | None = Field(default=None, ge=0, le=500)
    deaths: int | None = Field(default=None, ge=0, le=500)
    assists: int | None = Field(default=None, ge=0, le=1_000)
    hero_damage: int | None = Field(default=None, ge=0, le=100_000_000)
    object_damage: int | None = Field(default=None, ge=0, le=100_000_000)
    healing: int | None = Field(default=None, ge=0, le=100_000_000)
    souls: int | None = Field(default=None, ge=0, le=10_000_000)


class CompanionMatchFinalizeRequest(StrictModel):
    session_id: str = Field(
        min_length=8,
        max_length=80,
        pattern=r"^[A-Za-z0-9._:-]+$",
    )
    attempt_nonce: str = Field(
        min_length=32,
        max_length=128,
        pattern=r"^[A-Za-z0-9_-]+$",
    )
    steam_id64: int = Field(ge=1)
    match_id: int = Field(ge=1, le=MAX_MATCH_ID)
    terminal_signal: Literal["match_end"]
    match_clock_s: int = Field(
        ge=1,
        le=6 * 60 * 60,
    )
    final_sequence: int = Field(
        ge=1,
        le=10_000_000,
    )
    live_stats: CompanionLiveStats
    local_team: Literal[
        "AMBER",
        "SAPPHIRE",
    ] | None = None
    winning_team: Literal[
        "AMBER",
        "SAPPHIRE",
    ] | None = None
    version: str | None = Field(
        default=None,
        max_length=32,
    )


class CompanionHeartbeatRequest(StrictModel):
    client_event_id: str | None = Field(
        default=None,
        min_length=8,
        max_length=80,
        pattern=r"^[A-Za-z0-9._:-]+$",
    )
    game_running: bool = False
    steam_id64: int | None = None
    phase: str | None = Field(default=None, max_length=64)
    game_mode: dict[str, Any] | str | None = None
    match_id: int | None = Field(default=None, ge=1, le=MAX_MATCH_ID)
    gep_version: str | None = Field(default=None, max_length=64)
    version: str | None = Field(default=None, max_length=32)
    live_stats: CompanionLiveStats | None = None
    # Companion v0.4.0-alpha.4 (Evidence schema v6) adds session telemetry.
    # Keep StrictModel/default-deny semantics, but explicitly accept only the
    # frozen submitted build's documented fields. This prevents 422 responses
    # without opening the endpoint to arbitrary extra payload keys.
    session_id: str | None = Field(default=None, max_length=96)
    session_started_at: str | None = Field(default=None, max_length=64)
    session_ended_at: str | None = Field(default=None, max_length=64)
    session_start_reason: str | None = Field(default=None, max_length=64)
    session_end_reason: str | None = Field(default=None, max_length=64)
    match_clock_s: int | None = Field(default=None, ge=0, le=6 * 60 * 60)
    match_clock_observed_at: str | None = Field(default=None, max_length=64)
    local_team: Literal["AMBER", "SAPPHIRE"] | None = None
    match_outcome: Literal["AMBER", "SAPPHIRE"] | None = None
    # Evidence schema v7: the Companion records when Deadlock emitted an actual
    # match_outcome info-update while one exact Match ID was current. A plain
    # cached/getInfo winner label stays diagnostic-only because it can belong
    # to the previous match.
    match_outcome_event_at: str | None = Field(default=None, max_length=64)
    match_outcome_event_match_id: int | None = Field(default=None, ge=1, le=MAX_MATCH_ID)
    event_type: Literal["heartbeat", "game_started", "game_stopped", "match_started", "match_ended", "phase_changed"] = "heartbeat"


class DeleteAccountRequest(StrictModel):
    confirmation: Literal["DELETE"]


class EvidenceFileInput(StrictModel):
    name: str = Field(min_length=1, max_length=180)
    mime_type: Literal["image/jpeg", "image/png", "image/webp"]
    data_base64: str = Field(min_length=32, max_length=5_000_000)


class EvidenceSubmitRequest(StrictModel):
    board_id: UUID
    channel: Literal["TELEGRAM", "DISCORD"]
    notes: str = Field(default="", max_length=1500)
    hero_name: str = Field(default="", max_length=80)
    match_started_at: datetime | None = None
    match_ended_at: datetime | None = None
    files: list[EvidenceFileInput] = Field(min_length=1, max_length=4)
    attestation: Literal[True]


class EvidenceDecisionItem(StrictModel):
    option_id: UUID
    status: Literal["COMPLETED", "FAILED", "UNVERIFIABLE"]
    progress_current: float | None = None
    explanation: str = Field(min_length=5, max_length=800)


class EvidenceDecisionRequest(StrictModel):
    status: Literal["APPROVED", "REJECTED", "NEEDS_INFO"]
    reviewer_note: str = Field(default="", max_length=1500)
    options: list[EvidenceDecisionItem] = Field(default_factory=list, max_length=3)


@asynccontextmanager
async def lifespan(_: FastAPI):
    settings.validate()
    if engine.dialect.name == "sqlite":
        Base.metadata.create_all(engine)
    Path(settings.evidence_dir).mkdir(parents=True, exist_ok=True)
    now = datetime.now(timezone.utc)
    with SessionLocal() as db:
        seed_missions(db)
        seed_archive_cards(db)
        from .services.battle_catalog import seed_battle_catalogue
        from .services.archive_packs import seed_pack_v2
        from .services.arena_catalog_repair import retire_arena_placeholders
        seed_battle_catalogue(db)
        retire_arena_placeholders(db)
        seed_pack_v2(db)
        db.execute(delete(SessionToken).where(SessionToken.expires_at <= now))
        db.execute(delete(OpenIDState).where(OpenIDState.expires_at <= now))
        db.execute(delete(CompanionPairing).where(CompanionPairing.expires_at <= now))
        companion_cutoff = now - timedelta(days=settings.companion_event_retention_days)
        db.execute(delete(CompanionEvent).where(CompanionEvent.created_at < companion_cutoff))
        db.execute(delete(CompanionMatchEvidence).where(CompanionMatchEvidence.captured_at < companion_cutoff))
        cutoff = now - timedelta(days=settings.evidence_retention_days)
        old_evidence = list(
            db.scalars(
                select(EvidenceFile)
                .join(EvidenceSubmission, EvidenceSubmission.id == EvidenceFile.submission_id)
                .where(EvidenceSubmission.created_at < cutoff)
            ).all()
        )
        for evidence in old_evidence:
            (Path(settings.evidence_dir) / evidence.storage_name).unlink(missing_ok=True)
            db.delete(evidence)
        db.commit()
    yield


app = FastAPI(
    title="Deadlock Contracts API",
    version=settings.app_version,
    debug=False,
    lifespan=lifespan,
    docs_url="/docs" if settings.docs_enabled else None,
    redoc_url=None,
    openapi_url="/openapi.json" if settings.docs_enabled else None,
)
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=False,
    allow_methods=["GET", "POST", "OPTIONS"],
    allow_headers=["Authorization", "Content-Type", "Accept", "Accept-Language"],
    expose_headers=["X-Minimum-Companion-Version", "X-Request-ID", "Retry-After"],
    max_age=600,
)
app.add_middleware(TrustedHostMiddleware, allowed_hosts=list(settings.trusted_hosts))
app.add_middleware(RequestSecurityMiddleware)
app.add_middleware(SecurityHeadersMiddleware)
app.include_router(community_router)
app.include_router(case_completion_router)
app.include_router(companion_feedback_router)
app.include_router(personal_progress_router)
app.include_router(journey_router)
app.include_router(foundation_banner_router)
app.include_router(foundation_overview_router)
app.include_router(contract_relay_player_router)
app.include_router(relay_protocol_router)


@app.exception_handler(Exception)
async def unhandled_exception(request: Request, exc: Exception):
    request_id = getattr(request.state, "request_id", "unknown")
    log.exception("Unhandled request error id=%s path=%s", request_id, request.url.path)
    if request.url.path.startswith("/api/"):
        language = request_language(request.headers.get("accept-language"))
        error = error_metadata("Внутренняя ошибка сервиса", 500, language)
        return JSONResponse(
            {"detail": error["message"], **error, "error": error, "request_id": request_id},
            status_code=500,
            headers={"Vary": "Accept-Language"},
        )
    return JSONResponse({"detail": "Internal Server Error"}, status_code=500)


@app.exception_handler(HTTPException)
async def safe_http_exception(request: Request, exc: HTTPException):
    language = request_language(request.headers.get("accept-language"))
    error = error_metadata(exc.detail, exc.status_code, language)
    response = JSONResponse(
        {"detail": error["message"], **error, "error": error, "request_id": getattr(request.state, "request_id", None)},
        status_code=exc.status_code,
        headers=exc.headers,
    )
    response.headers["Vary"] = "Accept-Language"
    return response


@app.exception_handler(RequestValidationError)
async def safe_validation_exception(request: Request, exc: RequestValidationError):
    language = request_language(request.headers.get("accept-language"))
    error = error_metadata("Некорректные параметры запроса", 422, language)
    response = JSONResponse(
        {
            "detail": error["message"],
            **error,
            "error": error,
            "request_id": getattr(request.state, "request_id", None),
            "fields": [
                {"path": ".".join(str(part) for part in item["loc"]), "type": item["type"]}
                for item in exc.errors()
            ],
        },
        status_code=422,
    )
    response.headers["Vary"] = "Accept-Language"
    return response


@app.get("/api/health")
def health() -> dict:
    return {"status": "ok", "service": "deadlock-contracts", "version": settings.app_version}


@app.get("/api/ready")
async def ready(db: Session = Depends(get_db)) -> dict:
    db.execute(text("SELECT 1"))
    if not await rate_limiter_ready():
        raise HTTPException(503, "Общий rate limiter недоступен")
    return {"status": "ready", "components": {"database": "ready", "rate_limiter": "ready"}}


@app.get("/api/status")
def status() -> dict:
    return {
        "version": settings.app_version,
        "mode": "THREE_MODE",
        "post_match_only": True,
        "steam_login_available": True,
        "closed_alpha": settings.closed_alpha,
        "overwolf_qa_reviewer_gateway": reviewer_access_available(),
        "provider_configured": settings.provider == "deadlock_api",
        "minimum_companion_version": settings.companion_minimum_version or None,
        "contact_url": SUPPORT_BOT_URL,
        "components": {
            "web_api": "operational",
            "database": "operational",
            "match_provider": "configured" if settings.provider == "deadlock_api" else "unconfigured",
            "companion_ingest": "operational" if settings.companion_ingest_enabled else "disabled",
            "reward_delivery": "operational" if settings.reward_settlement_enabled else "paused",
            "companion_ads": "enabled" if settings.companion_ads_enabled else "disabled",
        },
        "incident_history": [],
        "updated_at": datetime.now(timezone.utc).isoformat(),
    }


@app.get("/dev/preview", include_in_schema=False)
def development_preview() -> FileResponse:
    if settings.app_env != "development" or not settings.allow_demo_auth:
        raise HTTPException(404, "Not found")
    return FileResponse(
        Path(__file__).parent / "templates" / "preview.html",
        headers={"Cache-Control": "no-store", "X-Robots-Tag": "noindex, nofollow"},
    )


@app.post("/api/auth/demo")
def demo_login(response: Response, request: Request, db: Session = Depends(get_db)) -> dict:
    if not settings.allow_demo_auth:
        raise HTTPException(404, "Демо-авторизация отключена")
    steam_id64 = 76561198083722456
    user = db.scalar(select(User).where(User.steam_id64 == steam_id64))
    if not user:
        user = User(
            steam_id64=steam_id64,
            account_id=steam_id64 - 76561197960265728,
            display_name="Local Investigator",
        )
        db.add(user)
        db.commit()
        db.refresh(user)
    create_session(db, user, response, request.cookies.get(COOKIE_NAME))
    return {"authenticated": True, "user": serialize_user(user)}


@app.post("/api/reviewer/access")
def overwolf_qa_access(payload: OverwolfQaAccessRequest, response: Response) -> dict[str, bool]:
    if not reviewer_access_available():
        # Do not advertise a dormant reviewer gateway outside the active QA window.
        raise HTTPException(404, "Overwolf QA access is not available")
    if not verify_reviewer_access_code(payload.code):
        log.warning("Rejected Overwolf QA access attempt")
        raise HTTPException(403, "Invalid or expired QA access code")
    issue_reviewer_access(response)
    response.headers["Cache-Control"] = "no-store"
    return {"authorized": True}


@app.get("/auth/steam")
def steam_login(return_to: Literal["pair"] | None = None, db: Session = Depends(get_db)) -> RedirectResponse:
    response = RedirectResponse("/", status_code=302)
    response.headers["Location"] = begin_steam_login(db, response, for_companion=return_to == "pair")
    return response


@app.get("/auth/steam/callback")
def steam_callback(request: Request, db: Session = Depends(get_db)) -> RedirectResponse:
    # Reviewer authorization is deliberately checked before Steam verification,
    # but only becomes useful after a valid Steam OpenID callback. It bypasses
    # only the Closed Alpha allowlist, never RBAC/admin authorization.
    qa_access = has_reviewer_access(request)
    return_path = "/pair" if request.query_params.get("state", "").startswith("pair.") else "/"
    try:
        steam_id64 = verify_steam_callback(request, db)
        allowlisted = str(steam_id64) in settings.alpha_allowed_steam_ids
        if settings.closed_alpha and not allowlisted and not qa_access:
            raise HTTPException(403, "Закрытая альфа: этот Steam-аккаунт пока не приглашён")
        user = get_or_create_steam_user(db, steam_id64)
        if user.status != "ACTIVE":
            raise HTTPException(403, "account_suspended")
    except HTTPException as exc:
        if exc.status_code >= 500:
            code = "steam_unavailable"
        elif exc.status_code == 403 and exc.detail == "account_suspended":
            code = "account_suspended"
        elif exc.status_code == 403:
            code = "closed_alpha"
        else:
            code = "steam_rejected"
        response = RedirectResponse(f"{return_path}?auth_error={code}", status_code=303)
        response.delete_cookie(
            OPENID_COOKIE_NAME,
            path="/",
            secure=settings.cookie_secure,
            samesite="lax",
        )
        return response
    response = RedirectResponse(f"{return_path}?login=ok", status_code=303)
    response.delete_cookie(
        OPENID_COOKIE_NAME,
        path="/",
        secure=settings.cookie_secure,
        samesite="lax",
    )
    create_session(db, user, response, request.cookies.get(COOKIE_NAME))
    if qa_access:
        # One-shot reviewer grant: after a successful Steam login the temporary
        # cookie is consumed. The normal authenticated player session remains.
        clear_reviewer_access(response)
    db.add(AuditLog(
        user_id=user.id,
        action="auth.login.overwolf_qa" if qa_access else "auth.login",
        entity_type="user",
        entity_id=user.id,
        data={"access_path": "overwolf_qa"} if qa_access else {},
    ))
    db.commit()
    return response


@app.post("/api/auth/logout", dependencies=[Depends(require_csrf)])
def logout(response: Response, request: Request, user: User = Depends(require_user), db: Session = Depends(get_db)) -> dict:
    db.add(AuditLog(user_id=user.id, action="auth.logout", entity_type="user", entity_id=user.id, data={}))
    db.commit()
    clear_session(db, response, request.cookies.get(COOKIE_NAME))
    return {"ok": True}


ACCESS_ROLES = {"PLAYER", "TESTER", "MODERATOR", "ADMIN"}
BADGE_ORDER = ("CREATOR", "ADMIN", "DEVELOPER", "STREAMER", "EARLY_TESTER", "TESTER", "CONTRIBUTOR", "PLAYER")


def _effective_access_role(user: User) -> str:
    # OWNER is derived exclusively from the server-side SteamID allowlist.
    # A database write or browser request cannot manufacture/remove OWNER.
    if str(user.steam_id64 or "") in settings.admin_steam_ids:
        return "OWNER"
    role = str(getattr(user, "access_role", "PLAYER") or "PLAYER").upper()
    return role if role in ACCESS_ROLES else "PLAYER"


def _display_badges(user: User) -> list[str]:
    role = _effective_access_role(user)
    automatic = {
        "OWNER": "CREATOR",
        "ADMIN": "ADMIN",
        # MODERATOR is an authorization role, not a public presentation
        # badge. Keep the current BadgeId contract while access_role still
        # reports MODERATOR in the admin UI and permission checks.
        "MODERATOR": "PLAYER",
        "TESTER": "TESTER",
        "PLAYER": "PLAYER",
    }[role]
    badges = {automatic, *stored_public_badges(user)}
    return [item for item in BADGE_ORDER if item in badges]


PROFILE_LINK_HOSTS: dict[str, tuple[str, ...]] = {
    "twitch": ("twitch.tv", "www.twitch.tv"),
    "youtube": ("youtube.com", "www.youtube.com", "youtu.be"),
    "telegram": ("t.me", "telegram.me"),
    "discord": ("discord.gg", "discord.com", "www.discord.com"),
}


def _clean_profile_links(values: dict[str, str] | None) -> dict[str, str]:
    result: dict[str, str] = {}
    normalized = {str(key).strip().lower(): raw for key, raw in (values or {}).items()}
    unknown = sorted(set(normalized) - set(PROFILE_LINK_HOSTS))
    if unknown:
        raise HTTPException(422, f"Неподдерживаемый social link: {unknown[0]}")
    for key, raw in normalized.items():
        value = str(raw or "").strip()
        if not value:
            continue
        if len(value) > 240:
            raise HTTPException(422, f"Ссылка {key} слишком длинная")
        try:
            parsed = urlparse(value)
            valid = (parsed.scheme == "https" and parsed.hostname in PROFILE_LINK_HOSTS[key]
                     and parsed.username is None and parsed.port in (None, 443) and "\\" not in value)
        except ValueError:
            valid = False
        if not valid:
            raise HTTPException(422, f"Для {key} разрешена только официальная HTTPS-ссылка")
        result[key] = value
    return result


def _profile_showcase(db: Session, user: User, limit: int = 3, pinned_ids: list[str] | None = None) -> list[dict]:
    statement = (
        select(BoardOption, ContractBoard, Match)
        .options(selectinload(BoardOption.mission))
        .join(ContractBoard, ContractBoard.id == BoardOption.board_id)
        .outerjoin(Match, Match.id == BoardOption.bound_match_id)
        .where(
            ContractBoard.user_id == user.id,
            BoardOption.selected.is_(True),
            BoardOption.status == "COMPLETED",
            awarded_contract_filter(user.id),
        )
        .order_by(BoardOption.reward_xp.desc(), BoardOption.settled_at.desc())
    )
    if pinned_ids:
        statement = statement.where(BoardOption.id.in_(pinned_ids))
    rows = db.execute(statement.limit(limit)).all()
    if pinned_ids:
        rows.sort(key=lambda row: pinned_ids.index(row[0].id))
    return [
        {
            "id": option.id,
            "title": option.rendered_title,
            "title_i18n": {
                "ru": option.rendered_title,
                "en": option.mission.title_en or option.rendered_title,
            },
            "description": option.rendered_description,
            "description_i18n": {
                "ru": option.rendered_description,
                "en": option.mission.description_en or option.rendered_description,
            },
            "mode": board.game_match_mode,
            "difficulty": option.difficulty,
            "rarity": option.rarity,
            "reward_xp": option.reward_xp,
            "explanation": option.explanation,
            "match_id": str(match.external_match_id) if match else None,
            "settled_at": option.settled_at.isoformat() if option.settled_at else None,
        }
        for option, board, match in rows
    ]


def _public_profile_payload(db: Session, user: User, profile: PublicProfile, *, private: bool = False) -> dict:
    from .services.archive_packs import profile_cards
    progression = user_progression(db, user)
    collection = achievement_collection(db, user.id) if private or (profile.show_achievements and profile.show_stats) else None
    achievements = collection["items"] if collection else []
    featured = next((item for item in achievements if item["id"] == profile.featured_achievement and item["earned"]), None)
    presentation = profile_design.presentation(profile, private=private)
    payload = {
        **profile_cards(db, user.id, public_slug=None if private else profile.slug),
        **presentation,
        "slug": profile.slug,
        "headline": profile.headline,
        "bio": profile.bio,
        "theme": profile.theme,
        "is_public": bool(profile.is_public),
        "show_stats": bool(profile.show_stats),
        "show_showcase": bool(profile.show_showcase),
        "show_links": bool(profile.show_links),
        "show_achievements": bool(profile.show_achievements),
        "show_bureau": bool(profile.show_bureau),
        "showcase_order": profile.showcase_order or ["contracts", "achievements", "bureau"],
        "featured_achievement": featured["id"] if featured else None,
        "journey": public_decoration(db, profile, achievements),
        "achievements": achievements if private else [item for item in achievements if item["earned"]],
        "bureau": profile_bureau(db, user.id) if private or profile.show_bureau else None,
        "links": dict(profile.links or {}) if (private or profile.show_links) else {},
        "player": {
            "display_name": user.display_name,
            "avatar_url": user.avatar_url if private or presentation["appearance"]["avatar"] == "steam" else None,
            "badges": _display_badges(user),
            "level": progression["level"],
            # XP is a progression statistic; respect the public stats toggle.
            "xp": user.xp if (private or profile.show_stats) else None,
            "level_xp": progression["level_xp"] if (private or profile.show_stats) else None,
            "next_level_xp": progression["next_level_xp"] if (private or profile.show_stats) else None,
            # Account creation time is useful in the private editor but is not
            # needed to render a public dossier. Keep the public payload lean.
            "joined_at": user.created_at.isoformat() if (private and user.created_at) else None,
        },
        "stats": {
            "contracts_completed": progression["contracts_completed"],
            "contracts_failed": progression["contracts_failed"],
            "mode_stats": progression["mode_stats"],
            "hardest_completed": progression["hardest_completed"],
        } if (private or profile.show_stats) else None,
        "showcase": _profile_showcase(db, user, pinned_ids=profile.pinned_contract_ids) if (private or profile.show_showcase) else [],
        "public_url": f"/u/{profile.slug}" if profile.is_public else None,
        "updated_at": profile.updated_at.isoformat() if profile.updated_at else None,
    }
    if private:
        payload["pinned_contract_ids"] = list(profile.pinned_contract_ids or [])
        payload["available_contracts"] = _profile_showcase(db, user, limit=100)
    return payload


def _suggest_profile_slug(user: User) -> str:
    base = re.sub(r"[^a-z0-9]+", "-", (user.display_name or "player").lower()).strip("-")
    suffix = str(user.account_id or user.steam_id64 or "player")[-6:]
    base = (base[:24] or "player").strip("-")
    return f"{base}-{suffix}"[:32].strip("-")


def serialize_user(user: User) -> dict:
    role = _effective_access_role(user)
    return {
        "id": user.id,
        "display_name": user.display_name,
        "avatar_url": user.avatar_url,
        "xp": user.xp,
        "status": user.status,
        "locale": user.locale,
        "timezone": user.timezone,
        "access_role": role,
        "badges": _display_badges(user),
        "created_at": user.created_at.isoformat() if user.created_at else None,
        "is_admin": role in {"OWNER", "ADMIN"},
        "is_staff": role_has_permission(role, "admin.access"),
        "permissions": permissions_for_role(role),
        "can_manage_roles": role == "OWNER",
    }


@app.patch("/api/preferences", dependencies=[Depends(require_csrf)])
def update_preferences(
    payload: PreferenceUpdateRequest,
    user: User = Depends(require_user),
    db: Session = Depends(get_db),
) -> dict:
    try:
        ZoneInfo(payload.timezone)
    except ZoneInfoNotFoundError as exc:
        raise HTTPException(422, "Неизвестный часовой пояс") from exc
    user.locale = payload.locale
    user.timezone = payload.timezone
    db.add(AuditLog(
        user_id=user.id,
        action="preferences.updated",
        entity_type="user",
        entity_id=user.id,
        data={"locale": payload.locale, "timezone": payload.timezone},
    ))
    db.commit()
    db.refresh(user)
    return {
        "user": serialize_user(user),
        "board_reset_policy": {"timezone": "UTC", "global": True},
    }


@app.get("/api/me")
def me(request: Request, user: User | None = Depends(current_user_optional),
       db: Session = Depends(get_db)) -> dict:
    overview = {}
    if user and request.headers.get("X-DC-Foundation") == "1":
        from .services.foundation_analytics import last_foundation_activity

        now = datetime.now(timezone.utc)
        last_visit = last_foundation_activity(db, user.id, now)
        overview["returning"] = bool(last_visit and now - last_visit >= timedelta(days=7))
    return {
        **overview,
        "authenticated": bool(user),
        "user": serialize_user(user) if user else None,
        "csrf_token": csrf_for_request(request) if user else None,
        "release": {
            "version": settings.app_version,
            "label": f"{settings.app_version} Alpha",
            "post_match_only": True,
            "modes": list(GAME_MODES),
            "manual_verification": False,
            "companion_download_url": settings.companion_download_url or None,
        },
    }


def _raise_announcement_error(exc: AnnouncementError) -> None:
    raise HTTPException(
        status_code=exc.status_code,
        detail=exc.response_detail(),
    ) from exc


@app.get("/api/announcements/active")
def public_active_announcements(
    request: Request,
    response: Response,
    surface: Literal["SITE_PUBLIC", "SITE_DASHBOARD"] = "SITE_PUBLIC",
    user: User | None = Depends(current_user_optional),
    db: Session = Depends(get_db),
) -> dict:
    response.headers["Cache-Control"] = "no-store"
    response.headers["Vary"] = "Cookie, Accept-Language"
    now = datetime.now(timezone.utc)
    accept_language = request.headers.get("accept-language")
    locale = (
        request_language(accept_language)
        if accept_language
        else (user.locale if user else "ru")
    )
    try:
        items = active_announcements(
            db,
            user=user,
            surface=surface,
            locale=locale,
            now=now,
            effective_role=_effective_access_role(user) if user else None,
        )
    except AnnouncementError as exc:
        _raise_announcement_error(exc)
    return {
        "server_time": now.isoformat(),
        "poll_after_seconds": settings.announcements_poll_seconds,
        "items": items,
    }


@app.post(
    "/api/announcements/{announcement_id}/receipt",
    dependencies=[Depends(require_csrf)],
)
def public_announcement_receipt(
    announcement_id: UUID,
    payload: AnnouncementReceiptRequest,
    user: User = Depends(require_user),
    db: Session = Depends(get_db),
) -> dict:
    try:
        receipt = record_announcement_receipt(
            db,
            user=user,
            announcement_id=str(announcement_id),
            revision=payload.revision,
            surface=payload.surface,
            action=payload.action,
            effective_role=_effective_access_role(user),
        )
    except AnnouncementError as exc:
        _raise_announcement_error(exc)
    return {"ok": True, "receipt": serialize_announcement_receipt(receipt)}


def _provider_status(db: Session, board_id: str) -> dict | None:
    board = db.get(ContractBoard, board_id)

    if not board:
        return None

    queued_rows = list(
        db.scalars(
            select(BoardMatchCandidate)
            .join(Match, Match.id == BoardMatchCandidate.match_id)
            .where(
                BoardMatchCandidate.board_id == board_id,
                BoardMatchCandidate.status == "CAPTURED",
            )
            .order_by(
                Match.started_at.asc(),
                Match.external_match_id.asc(),
                BoardMatchCandidate.captured_at.asc(),
            )
        ).all()
    )
    queued_matches = []
    for position, candidate in enumerate(queued_rows, start=1):
        queued_match = db.get(Match, candidate.match_id)
        if queued_match is None:
            continue
        queued_matches.append({
            "position": position,
            "match_id": str(queued_match.external_match_id),
            "captured_at": candidate.captured_at.isoformat(),
            "state": "WAITING_PREVIOUS_VERDICT",
        })

    def with_queue(payload: dict) -> dict:
        return {
            **payload,
            "queued_count": len(queued_matches),
            "queued_matches": queued_matches,
        }

    selected = list(
        db.scalars(
            select(BoardOption).where(
                BoardOption.board_id == board_id,
                BoardOption.selected.is_(True),
            )
        ).all()
    )

    all_bound_ids = {
        option.bound_match_id
        for option in selected
        if option.bound_match_id
    }

    active_bound_ids = {
        option.bound_match_id
        for option in selected
        if option.bound_match_id
        and option.status not in {"COMPLETED", "FAILED"}
    }

    if board.status == "SETTLED":
        external_id = None

        if all_bound_ids:
            matches = [
                db.get(Match, match_id)
                for match_id in all_bound_ids
            ]
            matches = [item for item in matches if item]

            if matches:
                external_id = max(
                    matches,
                    key=lambda item: item.external_match_id,
                ).external_match_id

        return with_queue({
            "phase": "SETTLED",
            "message": (
                f"Дело закрыто. Использовано матчей: "
                f"{board.attempts_used}/{board.max_attempts}."
            ),
            "match_id": str(external_id) if external_id is not None else None,
        })

    if active_bound_ids and board.status in {"VERIFYING", "REVIEW_REQUIRED"}:
        relevant_status = "VERIFYING" if board.status == "VERIFYING" else "REVIEW_REQUIRED"
        relevant_ids = {
            option.bound_match_id
            for option in selected
            if option.bound_match_id and option.status == relevant_status
        }
        matches = [db.get(Match, match_id) for match_id in relevant_ids]
        matches = sorted(
            (item for item in matches if item),
            key=lambda item: item.external_match_id,
        )
        external_id = matches[-1].external_match_id if matches else None
        external_ids = [item.external_match_id for item in matches]

        if board.status == "REVIEW_REQUIRED":
            return with_queue({
                "phase": "REVIEW_REQUIRED",
                "message": (
                    f"Матч #{external_id} найден. "
                    f"Часть данных уточняется автоматически."
                    if external_id
                    else "Матч найден. Часть данных уточняется автоматически."
                ),
                "match_id": str(external_id) if external_id is not None else None,
                "active_match_ids": [str(value) for value in external_ids],
            })

        return with_queue({
            "phase": "VERIFYING",
            "message": (
                f"Проверяем попытку "
                f"{board.attempts_used}/{board.max_attempts}. "
                f"Матч #{external_id}."
                if external_id
                else
                f"Проверяем попытку "
                f"{board.attempts_used}/{board.max_attempts}."
            ),
            "match_id": str(external_id) if external_id is not None else None,
            "active_match_ids": [str(value) for value in external_ids],
        })

    direct_jobs = list(
        db.scalars(
            select(Job)
            .where(
                Job.type.in_(("resolve_companion_match", "resolve_companion_match_auto")),
                Job.status.in_(("PENDING", "RUNNING")),
                or_(
                    Job.board_id == board_id,
                    and_(
                        Job.type == "resolve_companion_match_auto",
                        Job.user_id == board.user_id,
                        Job.game_match_mode == board.game_match_mode,
                        Job.created_at >= (board.locked_at or board.created_at),
                    ),
                ),
            )
            .order_by(Job.created_at.desc())
            .limit(20)
        ).all()
    )

    direct = next(
        (
            item
            for item in direct_jobs
            if item.board_id == board_id
            or (
                str((item.payload or {}).get("external_match_id") or "").isdigit()
                and int(item.payload["external_match_id"]) > int(board.baseline_match_id or 0)
            )
        ),
        None,
    )

    if direct:
        external_id = (
            direct.payload or {}
        ).get("external_match_id")

        return with_queue({
            "phase": "MATCH_DETECTED",
            "message": (
                f"Компаньон обнаружил матч #{external_id}. "
                f"Получаем итоговую статистику."
            ),
            "match_id": str(external_id) if external_id is not None else None,
            "attempts": direct.attempts,
            "next_check_at": (
                direct.run_after.isoformat()
                if direct.status == "PENDING"
                else None
            ),
        })

    jobs = list(
        db.scalars(
            select(Job)
            .where(Job.type == "discover_match", Job.board_id == board_id)
            .order_by(Job.created_at.desc())
            .limit(1)
        ).all()
    )

    job = jobs[0] if jobs else None

    if not job:
        if queued_matches:
            return with_queue({
                "phase": "QUEUED",
                "message": "Матч сохранён и ждёт обработки предыдущей попытки.",
                "match_id": None,
            })
        return None

    next_attempt = min(
        board.attempts_used + 1,
        board.max_attempts,
    )

    return with_queue({
        "phase": "SEARCHING",
        "status": job.status,
        "attempts": job.attempts,
        "max_attempts": job.max_attempts,
        "next_check_at": (
            job.run_after.isoformat()
            if job.status == "PENDING"
            else None
        ),
        "message": (
            f"Ищем матч для попытки "
            f"{next_attempt}/{board.max_attempts}. "
            f"Ничего нажимать не нужно."
        ),
        "delayed_by_provider": bool(job.last_error),
    })


def _is_admin(user: User) -> bool:
    return _effective_access_role(user) in {"OWNER", "ADMIN"}


def _is_staff(user: User) -> bool:
    return role_has_permission(_effective_access_role(user), "admin.access")


def _require_staff_identity(user: User = Depends(require_user)) -> User:
    if not _is_staff(user):
        raise HTTPException(403, "Требуется staff-доступ")
    return user


def _require_admin_identity(user: User = Depends(require_user)) -> User:
    if not _is_admin(user):
        raise HTTPException(403, "Требуется доступ администратора")
    return user


def _admin_browser_session(request: Request, db: Session) -> SessionToken:
    raw = request.cookies.get(COOKIE_NAME)
    if not raw or len(raw) > 256:
        raise HTTPException(401, "Административная сессия отсутствует")
    item = db.get(SessionToken, hash_token(raw))
    if not item:
        raise HTTPException(401, "Административная сессия устарела")
    return item


def _admin_elevation_expires(item: SessionToken) -> datetime | None:
    verified = item.admin_verified_at
    if verified is None:
        return None
    if verified.tzinfo is None:
        verified = verified.replace(tzinfo=timezone.utc)
    return verified + timedelta(minutes=settings.admin_session_ttl_minutes)


def _require_admin(
    request: Request,
    user: User = Depends(_require_admin_identity),
    db: Session = Depends(get_db),
) -> User:
    session = _admin_browser_session(request, db)
    expires_at = _admin_elevation_expires(session)
    now = datetime.now(timezone.utc)
    if expires_at is None or expires_at <= now:
        raise HTTPException(403, "Требуется подтверждение TOTP для административного доступа")
    return user


def _require_staff(
    request: Request,
    user: User = Depends(_require_staff_identity),
    db: Session = Depends(get_db),
) -> User:
    session = _admin_browser_session(request, db)
    expires_at = _admin_elevation_expires(session)
    now = datetime.now(timezone.utc)
    if expires_at is None or expires_at <= now:
        raise HTTPException(403, "Требуется подтверждение TOTP для staff-доступа")
    return user


def _require_permission(permission: str):
    def dependency(user: User = Depends(_require_staff)) -> User:
        role = _effective_access_role(user)
        if not role_has_permission(role, permission):
            raise HTTPException(403, "Недостаточно прав для этого действия")
        return user

    return dependency


def _require_owner(admin: User = Depends(_require_admin)) -> User:
    if _effective_access_role(admin) != "OWNER":
        raise HTTPException(403, "Требуется доступ владельца проекта")
    return admin


def _can_grant_rewards(user: User) -> bool:
    owners = set(settings.admin_steam_ids)
    reward_owner = settings.reward_owner_steam_id
    if not reward_owner and len(owners) == 1:
        reward_owner = next(iter(owners))
    return reward_owner in owners and str(user.steam_id64) == reward_owner


def _require_reward_owner(owner: User = Depends(_require_owner)) -> User:
    if not _can_grant_rewards(owner):
        raise HTTPException(403, "Ручная выдача наград доступна только назначенному владельцу")
    return owner


from .community_operations import build_router as build_community_operations_router

app.include_router(build_community_operations_router(_require_permission))
app.include_router(build_journey_admin_router(_require_owner))

from .hero_votes import build_router as build_hero_votes_router

app.include_router(build_hero_votes_router(_require_permission))

from .archive import build_router as build_archive_router

from .archive_packs import build_router as build_archive_packs_router
from .coin_rewards import build_router as build_coin_rewards_router
from .souls import build_router as build_souls_router
from .winter import build_router as build_winter_router

# Specific acquisition routes precede the existing card author-action route.
app.include_router(build_archive_packs_router(_require_permission, _effective_access_role, _require_reward_owner, _can_grant_rewards))
app.include_router(build_archive_router(_require_permission, _effective_access_role, _can_grant_rewards, _require_admin))
app.include_router(build_coin_rewards_router(_require_permission))
app.include_router(build_souls_router(_require_owner))
app.include_router(build_winter_router(_require_reward_owner))
from .card_battle import build_router as build_card_battle_router
from .arena_metrics import build_router as build_arena_metrics_router
from .foundation_analytics import build_router as build_foundation_analytics_router
app.include_router(build_card_battle_router(_require_permission, _effective_access_role))
app.include_router(build_arena_metrics_router(_require_permission))
app.include_router(build_foundation_analytics_router(_require_admin))
app.include_router(build_contract_relay_admin_router(_require_admin))
app.include_router(build_relay_protocol_admin_router(_require_admin, _require_owner))

def _companion_from_request(
    request: Request,
    db: Session,
) -> tuple[CompanionDevice, User]:
    authorization = request.headers.get("authorization", "")

    if not authorization.lower().startswith("bearer "):
        raise HTTPException(401, "Требуется Bearer token Companion")

    device = get_device_by_token(
        db,
        authorization.split(" ", 1)[1].strip(),
    )

    owner = db.get(User, device.user_id)

    if not owner:
        raise HTTPException(401, "Владелец Companion не найден")

    if str(owner.status or "").upper() != "ACTIVE":
        raise HTTPException(403, "Аккаунт недоступен")

    return device, owner


DESKTOP_API_VERSION = "desktop.v1"
DESKTOP_SCHEMA_VERSION = 1
DESKTOP_ACTIVE_BOARD_STATES = {"LOCKED", "VERIFYING", "REVIEW_REQUIRED"}

def _desktop_context(
    request: Request,
    db: Session,
) -> tuple[CompanionDevice, User]:
    device, owner = _companion_from_request(request, db)
    _require_companion_version(device.version)
    return device, owner


def _require_companion_version(version: str | None) -> None:
    if not companion_version_supported(version, settings.companion_minimum_version):
        raise HTTPException(
            426,
            "Требуется обновление Companion",
            headers={"X-Minimum-Companion-Version": settings.companion_minimum_version},
        )

def _history_case_ids(
    db: Session,
    user: User,
    limit: int = 100,
    offset: int = 0,
) -> list[str]:
    safe_limit = max(1, min(200, int(limit)))
    safe_offset = max(0, int(offset))
    return list(
        db.scalars(
            select(ContractBoard.id)
            .join(BoardOption, BoardOption.board_id == ContractBoard.id)
            .where(
                ContractBoard.user_id == user.id,
                BoardOption.selected.is_(True),
            )
            .group_by(ContractBoard.id)
            .order_by(
                func.coalesce(ContractBoard.locked_at, ContractBoard.created_at).desc(),
                ContractBoard.id.desc(),
            )
            .offset(safe_offset)
            .limit(safe_limit)
        ).all()
    )


def _history_items(
    db: Session,
    user: User,
    limit: int = 200,
    offset: int = 0,
    *,
    board_ids: list[str] | None = None,
) -> list[dict[str, Any]]:
    selected_board_ids = (
        list(board_ids)
        if board_ids is not None
        else _history_case_ids(db, user, limit, offset)
    )
    if not selected_board_ids:
        return []
    board_order = {
        board_id: index for index, board_id in enumerate(selected_board_ids)
    }
    options = list(
        db.scalars(
            select(BoardOption)
            .join(ContractBoard, ContractBoard.id == BoardOption.board_id)
            .options(
                selectinload(BoardOption.match),
                selectinload(BoardOption.board),
                selectinload(BoardOption.mission),
            )
            .where(
                ContractBoard.user_id == user.id,
                BoardOption.selected.is_(True),
                BoardOption.board_id.in_(selected_board_ids),
            )
        ).all()
    )
    options.sort(
        key=lambda option: (
            board_order.get(option.board_id, len(board_order)),
            option.created_at,
            option.id,
        )
    )

    assignment_ids = [option.id for option in options]
    from .services.coin_rewards import assignment_receipts
    coin_receipts = assignment_receipts(db, assignment_ids, user.id)
    evaluations = (
        list(
            db.scalars(
                select(Evaluation)
                .where(Evaluation.assignment_id.in_(assignment_ids))
                .order_by(Evaluation.assignment_id, Evaluation.revision.desc())
            ).all()
        )
        if assignment_ids
        else []
    )
    evaluations_by_id = {item.id: item for item in evaluations}
    evaluations_by_assignment: dict[str, list[Evaluation]] = {}
    for evaluation in evaluations:
        evaluations_by_assignment.setdefault(evaluation.assignment_id, []).append(evaluation)

    evaluation_match_ids = {item.match_id for item in evaluations if item.match_id}
    evaluation_matches = (
        list(db.scalars(select(Match).where(Match.id.in_(evaluation_match_ids))).all())
        if evaluation_match_ids
        else []
    )
    matches_by_id = {item.id: item for item in evaluation_matches}

    ledger_entries = (
        list(
            db.scalars(
                select(RewardLedgerEntry).where(
                    RewardLedgerEntry.user_id == user.id,
                    RewardLedgerEntry.source_id.in_(assignment_ids),
                    RewardLedgerEntry.source_type.in_(TRUSTED_REWARD_SOURCES),
                )
            ).all()
        )
        if assignment_ids
        else []
    )
    ledger_by_assignment: dict[str, list[RewardLedgerEntry]] = {}
    for entry in ledger_entries:
        ledger_by_assignment.setdefault(entry.source_id, []).append(entry)

    items: list[dict[str, Any]] = []

    def evaluation_payload(item: Evaluation) -> dict[str, Any]:
        item_match = matches_by_id.get(item.match_id)
        return {
            "id": item.id,
            "status": item.status,
            "revision": item.revision,
            "match_id": str(item_match.external_match_id) if item_match else None,
            "match_started_at": (
                item_match.started_at.isoformat()
                if item_match and item_match.started_at
                else None
            ),
            "match_ended_at": (
                item_match.ended_at.isoformat()
                if item_match and item_match.ended_at
                else None
            ),
            "evidence_level": item.evidence_level,
            "evaluator_version": item.evaluator_version,
            "progress_current": item.progress_current,
            "progress_target": item.progress_target,
            "score": item.score,
            "explanation": item.explanation,
            "created_at": item.created_at.isoformat(),
        }

    for option in options:
        attempt_evaluations = evaluations_by_assignment.get(option.id, [])
        evaluation = (
            evaluations_by_id.get(option.final_evaluation_id or "")
            or (attempt_evaluations[0] if attempt_evaluations else None)
        )
        evaluation_match = matches_by_id.get(evaluation.match_id) if evaluation else None
        rewards = ledger_by_assignment.get(option.id, [])
        xp_rewards = [entry for entry in rewards if (entry.asset or "XP") == "XP"]
        reward_granted_xp = sum(int(entry.delta or 0) for entry in xp_rewards)
        reward_granted_at = max((entry.created_at for entry in xp_rewards), default=None)
        current_match_id = option.match.external_match_id if option.match else None
        last_attempt_match_id = current_match_id if current_match_id is not None else (evaluation_match.external_match_id if evaluation_match else None)

        items.append(
            {
                "assignment_id": option.id,
                "coin_reward": coin_receipts.get(option.id),
                "board_id": option.board_id,
                "game_match_mode": option.board.game_match_mode,
                "board_status": option.board.status,
                "case_expires_at": board_timestamp(option.board.expires_at) if option.board.locked_at else None,
                "attempts_used": option.board.attempts_used,
                "max_attempts": option.board.max_attempts,
                "title": option.rendered_title,
                "title_i18n": {
                    "ru": option.rendered_title,
                    "en": option.mission.title_en or option.rendered_title,
                },
                "status": option.status,
                "reward_xp": option.reward_xp,
                "reward_granted_xp": reward_granted_xp,
                "reward_granted_at": reward_granted_at.isoformat() if reward_granted_at else None,
                "difficulty": option.difficulty,
                "rarity": option.rarity,
                "progress_current": option.progress_current,
                "progress_target": option.progress_target,
                "explanation": option.explanation,
                "match_id": str(current_match_id) if current_match_id is not None else None,
                "match_started_at": option.match.started_at.isoformat() if option.match and option.match.started_at else None,
                "match_ended_at": option.match.ended_at.isoformat() if option.match and option.match.ended_at else None,
                "last_attempt_match_id": str(last_attempt_match_id) if last_attempt_match_id is not None else None,
                "latest_evaluation": (
                    evaluation_payload(evaluation)
                    if evaluation
                    else None
                ),
                "evaluations": [evaluation_payload(item) for item in attempt_evaluations],
                "locked_at": board_timestamp(option.locked_at),
                "settled_at": option.settled_at.isoformat() if option.settled_at else None,
            }
        )
    return items


def _history_cases(
    db: Session,
    user: User,
    limit: int = 100,
    offset: int = 0,
) -> list[dict[str, Any]]:
    board_ids = _history_case_ids(db, user, limit, offset)
    from .services.coin_rewards import case_receipts
    coin_receipts = case_receipts(db, board_ids, user.id)
    items = _history_items(db, user, board_ids=board_ids)
    items_by_board: dict[str, list[dict[str, Any]]] = {
        board_id: [] for board_id in board_ids
    }
    for item in items:
        items_by_board.setdefault(item["board_id"], []).append(item)

    cases: list[dict[str, Any]] = []
    for board_id in board_ids:
        case_items = items_by_board.get(board_id) or []
        if not case_items:
            continue
        first = case_items[0]
        settled_values = [
            item["settled_at"] for item in case_items if item.get("settled_at")
        ]
        cases.append(
            {
                "board_id": board_id,
                "coin_reward": coin_receipts.get(board_id),
                "game_match_mode": first["game_match_mode"],
                "status": first["board_status"],
                "locked_at": first["locked_at"],
                "settled_at": max(settled_values) if settled_values else None,
                "case_expires_at": first["case_expires_at"],
                "attempts_used": first["attempts_used"],
                "max_attempts": first["max_attempts"],
                "items": case_items,
            }
        )
    return cases


def _desktop_bootstrap_payload(
    db: Session, owner: User, device: CompanionDevice, history_limit: int = 60, request_id: str | None = None,
) -> dict[str, Any]:
    now = datetime.now(timezone.utc)
    board_models = ensure_daily_boards(db, owner)
    boards = []
    for model in board_models:
        serialized = serialize_board(model)
        serialized["provider_status"] = _provider_status(db, model.id)
        boards.append(serialized)
    history_cases = _history_cases(db, owner, history_limit)
    active_cases = [
        {
            "board_id": board["id"],
            "game_match_mode": board["game_match_mode"],
            "status": board["status"],
            "locked_at": board["locked_at"],
            "expires_at": board["case_expires_at"],
            "attempts_used": board["attempts_used"],
            "max_attempts": board["max_attempts"],
            "attempts_remaining": board["attempts_remaining"],
            "provider_status": board.get("provider_status"),
            "options": [item for item in board["options"] if item["selected"]],
        }
        for board in boards
        if board["status"] in DESKTOP_ACTIVE_BOARD_STATES
    ]
    account = {
        **serialize_user(owner),
        "steam_id64": str(owner.steam_id64) if owner.steam_id64 else None,
    }
    desktop_features = ["adaptive_profiles_v1", "debrief_v1", "personal_progress_v1"]
    if settings.companion_ads_enabled:
        desktop_features.append("desktop_ads_v1")
    payload = {
        "api_version": DESKTOP_API_VERSION,
        "schema_version": DESKTOP_SCHEMA_VERSION,
        "desktop_features": desktop_features,
        "server_time": now.isoformat(),
        "account": account,
        "device": serialize_device(device),
        "refresh": refresh_summary(db, owner.id),
        "boards": boards,
        "active_cases": active_cases,
        "adaptive_profiles": {mode: build_adaptive_profile(db, owner, mode) for mode in GAME_MODES},
        "personal_progress": {mode: build_personal_progress(db, owner, mode) for mode in GAME_MODES},
        "progression": user_progression(db, owner),
        "history": {
            "cases": history_cases,
            "items": [item for case in history_cases for item in case["items"]],
        },
        "policy": {
            "selection_min": 1,
            "selection_max": 3,
            "server_authoritative": True,
            "client_can_settle": False,
            "companion_ingest_enabled": settings.companion_ingest_enabled,
            "reward_settlement_enabled": settings.reward_settlement_enabled,
            "minimum_companion_version": settings.companion_minimum_version or None,
        },
    }
    if companion_version_supported(device.version, MATCH_TRACKER_MIN_VERSION):
        desktop_features.append("match_tracker_v1")
        payload["match_tracker"] = recent_tracked_matches(db, owner, now, request_id)

    if (
        settings.announcements_enabled
        and settings.announcements_companion_enabled
    ):
        desktop_features.append("announcements_v1")
        payload["announcements"] = active_announcements(
            db,
            user=owner,
            surface="COMPANION_DESKTOP",
            locale=owner.locale,
            now=now,
            effective_role=_effective_access_role(owner),
        )
        payload["overlay_announcements"] = active_announcements(
            db,
            user=owner,
            surface="COMPANION_OVERLAY",
            locale=owner.locale,
            now=now,
            effective_role=_effective_access_role(owner),
        )
    return payload


@app.post("/api/companion/pairing/start", dependencies=[Depends(require_csrf)])
def companion_pairing_start(user: User = Depends(require_user), db: Session = Depends(get_db)) -> dict:
    if not settings.companion_ingest_enabled:
        raise HTTPException(503, "Приём данных Companion временно отключён")
    code, item = create_pairing(db, user)
    db.add(AuditLog(user_id=user.id, action="companion.pairing_started", entity_type="user", entity_id=user.id, data={"expires_at": item.expires_at.isoformat()}))
    db.commit()
    return {"code": code, "expires_at": item.expires_at.isoformat(), "server_url": settings.app_base_url}


@app.post("/api/companion/pairing/claim")
def companion_pairing_claim(payload: CompanionClaimRequest, db: Session = Depends(get_db)) -> dict:
    if not settings.companion_ingest_enabled:
        raise HTTPException(503, "Приём данных Companion временно отключён")
    _require_companion_version(payload.version)
    token, device, user = claim_pairing(db, payload.code, payload.device_id, payload.label, payload.version)
    return _paired_companion_response(db, token, device, user)


@app.post("/api/companion/pairing/link/start")
def companion_link_start(payload: CompanionDeviceRequest, db: Session = Depends(get_db)) -> dict:
    if not settings.companion_ingest_enabled:
        raise HTTPException(503, "Приём данных Companion временно отключён")
    _require_companion_version(payload.version)
    return start_pairing_link(db, payload.device_id)


@app.post("/api/companion/pairing/link/approve", dependencies=[Depends(require_csrf)])
def companion_link_approve(
    payload: CompanionLinkApprovalRequest, user: User = Depends(require_user), db: Session = Depends(get_db)
) -> dict:
    if not settings.companion_ingest_enabled:
        raise HTTPException(503, "Companion is temporarily unavailable.")
    approve_pairing_link(db, user, payload.challenge)
    return {"approved": True}


@app.post("/api/companion/pairing/link/claim")
def companion_link_claim(payload: CompanionLinkClaimRequest, db: Session = Depends(get_db)) -> dict:
    if not settings.companion_ingest_enabled:
        raise HTTPException(503, "Приём данных Companion временно отключён")
    _require_companion_version(payload.version)
    result = claim_pairing_link(db, payload.verifier, payload.device_id, payload.label, payload.version)
    if result is None:
        return {"pending": True}
    return _paired_companion_response(db, *result)


@app.post("/api/companion/pairing/link/cancel")
def companion_link_cancel(payload: CompanionLinkClaimRequest, db: Session = Depends(get_db)) -> dict:
    return {"cancelled": cancel_pairing_link(db, payload.verifier, payload.device_id)}


def _paired_companion_response(db: Session, token: str, device: CompanionDevice, user: User) -> dict:
    if device in db.new or db.is_modified(device):
        db.flush()
        db.add(AuditLog(user_id=user.id, action="companion.paired", entity_type="companion_device", entity_id=device.id, data={"device_id": device.device_id, "version": device.version}))
    db.commit()
    return {
        "token": token,
        "device": serialize_device(device),
        "account": {"display_name": user.display_name, "steam_id64": str(user.steam_id64) if user.steam_id64 else None},
        "heartbeat_seconds": 15,
        "minimum_version": settings.companion_minimum_version or None,
    }


@app.get("/api/companion/status")
def companion_status(user: User = Depends(require_user), db: Session = Depends(get_db)) -> dict:
    devices = list(
        db.scalars(
            select(CompanionDevice)
            .where(CompanionDevice.user_id == user.id)
            .order_by(
                CompanionDevice.revoked_at.asc().nullsfirst(),
                CompanionDevice.last_seen_at.desc().nullslast(),
                CompanionDevice.created_at.desc(),
            )
            .limit(20)
        ).all()
    )
    device = select_primary_device(devices)
    return {
        "device": serialize_device(device),
        "devices": [
            serialize_device(item)
            | {
                "id": item.id,
                "created_at": item.created_at.isoformat() if item.created_at else None,
                "revoked_at": item.revoked_at.isoformat() if item.revoked_at else None,
            }
            for item in devices
        ],
    }


@app.post("/api/companion/devices/{device_record_id}/revoke", dependencies=[Depends(require_csrf)])
def companion_revoke_device(
    device_record_id: UUID,
    user: User = Depends(require_user),
    db: Session = Depends(get_db),
) -> dict:
    device = db.scalar(
        select(CompanionDevice)
        .where(CompanionDevice.user_id == user.id, CompanionDevice.revoked_at.is_(None))
        .where(CompanionDevice.id == str(device_record_id))
        .with_for_update()
    )
    if not device:
        raise HTTPException(404, "Companion не найден")
    device.revoked_at = datetime.now(timezone.utc)
    device.game_running = False
    device.current_match_id = None
    db.add(
        AuditLog(
            user_id=user.id,
            action="companion.device_revoked",
            entity_type="companion_device",
            entity_id=device.id,
            data={"label": device.label, "version": device.version},
        )
    )
    db.commit()
    return {"ok": True, "device_id": device.id}


@app.post("/api/companion/revoke", dependencies=[Depends(require_csrf)])
def companion_revoke(user: User = Depends(require_user), db: Session = Depends(get_db)) -> dict:
    now = datetime.now(timezone.utc)
    devices = list(db.scalars(select(CompanionDevice).where(CompanionDevice.user_id == user.id, CompanionDevice.revoked_at.is_(None))).all())
    for device in devices:
        device.revoked_at = now
        device.game_running = False
        device.current_match_id = None
    db.add(AuditLog(user_id=user.id, action="companion.revoked", entity_type="user", entity_id=user.id, data={"count": len(devices)}))
    db.commit()
    return {"ok": True, "revoked": len(devices)}


@app.post("/api/companion/disconnect")
def companion_disconnect(request: Request, db: Session = Depends(get_db)) -> dict:
    device, owner = _companion_from_request(request, db)
    device.revoked_at = datetime.now(timezone.utc)
    device.game_running = False
    device.current_match_id = None
    db.add(AuditLog(user_id=owner.id, action="companion.device_disconnected", entity_type="companion_device", entity_id=device.id, data={"device_id": device.device_id}))
    db.commit()
    return {"ok": True}


@app.get("/api/companion/hello")
def companion_hello(request: Request, db: Session = Depends(get_db)) -> dict:
    device, owner = _companion_from_request(request, db)
    _require_companion_version(device.version)
    return {
        "ok": True,
        "account": {"display_name": owner.display_name, "steam_id64": str(owner.steam_id64) if owner.steam_id64 else None},
        "device": serialize_device(device),
        "server_time": datetime.now(timezone.utc).isoformat(),
        "minimum_version": settings.companion_minimum_version or None,
    }


@app.get("/api/desktop/v1/bootstrap")
def desktop_bootstrap(
    request: Request,
    response: Response,
    history_limit: int = 60,
    db: Session = Depends(get_db),
) -> dict:
    device, owner = _desktop_context(request, db)
    response.headers["Cache-Control"] = "private, no-store"
    return _desktop_bootstrap_payload(db, owner, device, history_limit, getattr(request.state, "request_id", None))


@app.post("/api/desktop/v1/matches/{match_id}/recover")
def desktop_match_recover(
    match_id: int, request: Request, response: Response, db: Session = Depends(get_db),
) -> dict:
    _, owner = _desktop_context(request, db)
    if not 0 < match_id <= MAX_MATCH_ID:
        raise HTTPException(422, "Invalid Match ID")
    response.headers["Cache-Control"] = "private, no-store"
    return {
        **recover_tracked_match(db, owner, match_id, datetime.now(timezone.utc)),
        "request_id": tracker_request_id(getattr(request.state, "request_id", None)),
    }


@app.post("/api/desktop/v1/boards/lock")
def desktop_board_lock(
    payload: LockRequest,
    request: Request,
    db: Session = Depends(get_db),
) -> dict:
    _, owner = _desktop_context(request, db)
    try:
        board = lock_board(db, owner, [str(value) for value in payload.option_ids], payload.mode, replay_same_selection=True)
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from exc
    return {
        "ok": True,
        "board": serialize_board(board),
        "server_time": datetime.now(timezone.utc).isoformat(),
    }


@app.post("/api/desktop/v1/boards/{mode}/reroll")
def desktop_board_reroll(
    mode: str,
    request: Request,
    db: Session = Depends(get_db),
) -> dict:
    _, owner = _desktop_context(request, db)
    try:
        board = reroll_board(db, owner, mode)
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from exc
    return {
        "ok": True,
        "board": serialize_board(board),
        "refresh": refresh_summary(db, owner.id),
        "server_time": datetime.now(timezone.utc).isoformat(),
    }


@app.post("/api/companion/attempts/start")
def companion_attempt_start(
    payload: CompanionAttemptStartRequest,
    request: Request,
    db: Session = Depends(get_db),
) -> dict:
    if not settings.companion_ingest_enabled:
        raise HTTPException(
            503,
            "Приём данных Companion временно отключён",
        )

    device, owner = _companion_from_request(
        request,
        db,
    )

    _require_companion_version(
        payload.version or device.version
    )

    return start_gep_attempt_lease(
        db,
        device=device,
        user=owner,
        session_id=payload.session_id,
        steam_id64=payload.steam_id64,
        game_match_mode=payload.game_match_mode,
        companion_version=payload.version or device.version,
        match_id=payload.match_id,
    )


@app.post("/api/companion/matches/finalize")
def companion_match_finalize(
    payload: CompanionMatchFinalizeRequest,
    request: Request,
    db: Session = Depends(get_db),
) -> dict:
    if not settings.companion_ingest_enabled:
        raise HTTPException(
            503,
            "Приём данных Companion временно отключён",
        )

    device, owner = _companion_from_request(
        request,
        db,
    )

    _require_companion_version(
        payload.version or device.version
    )

    return finalize_gep_match(
        db,
        device=device,
        user=owner,
        session_id=payload.session_id,
        attempt_nonce=payload.attempt_nonce,
        steam_id64=payload.steam_id64,
        match_id=payload.match_id,
        terminal_signal=payload.terminal_signal,
        match_clock_s=payload.match_clock_s,
        final_sequence=payload.final_sequence,
        live_stats=payload.live_stats.model_dump(),
        local_team=payload.local_team,
        winning_team=payload.winning_team,
        companion_version=(
            payload.version
            or device.version
        ),
    )


@app.post("/api/companion/heartbeat")
def companion_heartbeat(payload: CompanionHeartbeatRequest, request: Request, db: Session = Depends(get_db)) -> dict:
    if not settings.companion_ingest_enabled:
        raise HTTPException(503, "Приём данных Companion временно отключён")
    device, owner = _companion_from_request(request, db)
    _require_companion_version(payload.version or device.version)
    acknowledge_pairing_link(db, device)
    updated, woken = record_snapshot(
        db,
        device,
        owner,
        game_running=payload.game_running,
        steam_id64=payload.steam_id64,
        phase=payload.phase,
        game_mode_raw=payload.game_mode,
        match_id=payload.match_id,
        gep_version=payload.gep_version,
        version=payload.version,
        live_stats=payload.live_stats.model_dump() if payload.live_stats else None,
        session_id=payload.session_id,
        session_started_at=payload.session_started_at,
        session_ended_at=payload.session_ended_at,
        session_start_reason=payload.session_start_reason,
        session_end_reason=payload.session_end_reason,
        match_clock_s=payload.match_clock_s,
        match_clock_observed_at=payload.match_clock_observed_at,
        local_team=payload.local_team,
        match_outcome=payload.match_outcome,
        match_outcome_event_at=payload.match_outcome_event_at,
        match_outcome_event_match_id=payload.match_outcome_event_match_id,
        event_type=payload.event_type,
        client_event_id=payload.client_event_id,
        request_id=tracker_request_id(getattr(request.state, "request_id", None)),
    )
    return {
        "ok": True,
        "device": serialize_device(updated),
        "woken_boards": woken,
        "server_time": datetime.now(timezone.utc).isoformat(),
    }


@app.get("/api/verification/options")
def verification_options(user: User = Depends(require_user)) -> dict:
    return {
        "automatic": {"enabled": True, "name": "Автоматическая послематчевая проверка", "requires_install": False, "companion_optional": True},
        "manual": {"enabled": False, "reason": "Пользовательская ручная проверка отключена в v0.3. Недостающие данные автоматически попадают во внутреннюю очередь."},
    }


@app.post("/api/evidence/submit", dependencies=[Depends(require_csrf)], include_in_schema=False)
def submit_evidence(payload: EvidenceSubmitRequest, user: User = Depends(require_user), db: Session = Depends(get_db)) -> dict:
    raise HTTPException(410, "Ручная отправка доказательств отключена. Если данных матча не хватит, система создаст внутреннюю заявку автоматически.")


@app.get("/api/evidence/mine", include_in_schema=False)
def my_evidence(user: User = Depends(require_user), db: Session = Depends(get_db)) -> dict:
    raise HTTPException(410, "Ручная проверка отключена в v0.3")


@app.get("/api/evidence/files/{file_id}", include_in_schema=False)
def evidence_file(file_id: UUID, user: User = Depends(require_user), db: Session = Depends(get_db)):
    raise HTTPException(410, "Ручная проверка отключена в v0.3")


@app.get("/api/admin/evidence", include_in_schema=False)
def admin_evidence(status: str = "PENDING", admin: User = Depends(_require_admin), db: Session = Depends(get_db)) -> dict:
    raise HTTPException(410, "Старая очередь ручных доказательств отключена; используйте /api/admin/auto-reviews")


@app.post("/api/admin/evidence/{submission_id}/decision", dependencies=[Depends(require_csrf)], include_in_schema=False)
def decide_evidence(submission_id: UUID, payload: EvidenceDecisionRequest, admin: User = Depends(_require_admin), db: Session = Depends(get_db)) -> dict:
    raise HTTPException(410, "Старая очередь ручных доказательств отключена; используйте /api/admin/auto-reviews")


@app.get("/api/profile/public")
def my_public_profile(user: User = Depends(require_user), db: Session = Depends(get_db)) -> dict:
    profile = db.scalar(select(PublicProfile).where(PublicProfile.user_id == user.id))
    if profile is None:
        return {
            "profile": None,
            "draft": _public_profile_payload(db, user, PublicProfile(
                user_id=user.id, slug=_suggest_profile_slug(user), headline="", bio="", theme="DOSSIER",
                is_public=False, show_stats=True, show_showcase=True, show_links=True,
                show_achievements=True, show_bureau=False, links={},
            ), private=True),
            "suggested_slug": _suggest_profile_slug(user),
            "defaults": {
                "headline": "Deadlock Contract Runner",
                "bio": "",
                "theme": "DOSSIER",
                "is_public": False,
                "show_stats": True,
                "show_showcase": True,
                "show_links": True,
                "links": {},
            },
        }
    return {"profile": _public_profile_payload(db, user, profile, private=True), "suggested_slug": profile.slug}


@app.put("/api/profile/public", dependencies=[Depends(require_csrf)])
def update_public_profile(payload: PublicProfileUpdateRequest, user: User = Depends(require_user), db: Session = Depends(get_db)) -> dict:
    links = _clean_profile_links(payload.links)
    modules = {"contracts", "achievements", "bureau"}
    order = set(payload.showcase_order)
    if len(order) != len(payload.showcase_order) or order not in (modules, modules | {"bio", "cards"}):
        raise HTTPException(422, "Укажите каждую витрину один раз / Include each showcase once")
    lock_user(db, user.id)
    pins = [str(item) for item in payload.pinned_contract_ids]
    if len(set(pins)) != len(pins) or (pins and len(_profile_showcase(db, user, pinned_ids=pins)) != len(pins)):
        raise HTTPException(422, "Закрепить можно только свои завершённые контракты с наградой")
    if payload.featured_achievement and payload.featured_achievement not in {
        item["id"] for item in achievement_collection(db, user.id)["items"] if item["earned"]
    }:
        raise HTTPException(422, "Сначала получите эту печать")
    collision = db.scalar(select(PublicProfile).where(PublicProfile.slug == payload.slug, PublicProfile.user_id != user.id))
    if collision is not None:
        raise HTTPException(409, "Этот public handle уже занят")
    profile = db.scalar(select(PublicProfile).where(PublicProfile.user_id == user.id))
    if payload.expected_revision is not None and payload.expected_revision != (profile.design_revision if profile else 0):
        raise HTTPException(409, "Профиль изменён в другой вкладке. Обновите страницу / Profile changed. Reload before saving")
    if profile is None:
        profile = PublicProfile(user_id=user.id, slug=payload.slug)
    profile_design.apply_design(profile, payload.appearance, payload.looks, payload.avatar_image, payload.cover_image)
    if payload.card_showcase is not None:
        apply_showcase(db, user.id, payload.card_showcase)
    profile.slug = payload.slug
    profile.headline = payload.headline.strip()
    profile.bio = payload.bio.strip()
    profile.theme = payload.theme
    profile.is_public = payload.is_public
    profile.show_stats = payload.show_stats
    profile.show_showcase = payload.show_showcase
    profile.show_links = payload.show_links
    profile.links = links
    # Older clients may omit the new fields; preserve saved showcases in that case.
    for key, value in {
        "showcase_order": payload.showcase_order,
        "pinned_contract_ids": pins,
        "featured_achievement": payload.featured_achievement,
        "show_achievements": payload.show_achievements,
        "show_bureau": payload.show_bureau,
    }.items():
        if key in payload.model_fields_set:
            setattr(profile, key, value)
    db.add(profile)
    try:
        db.flush()
        db.add(AuditLog(user_id=user.id, action="profile.public_updated", entity_type="public_profile", entity_id=profile.id, data={"slug": profile.slug, "is_public": profile.is_public, "theme": profile.theme}))
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        original = getattr(exc, "orig", None)
        diagnostic = getattr(original, "diag", None)
        constraint_name = str(getattr(diagnostic, "constraint_name", "") or "").lower()
        message = str(original or exc).lower()
        slug_collision = (
            constraint_name in {"public_profiles_slug_key", "ix_public_profiles_slug"}
            or ("unique constraint failed" in message and "public_profiles.slug" in message)
            or ("duplicate key" in message and "slug" in message)
        )
        if slug_collision:
            raise HTTPException(409, "Этот public handle уже занят") from exc
        raise
    db.refresh(profile)
    return {"profile": _public_profile_payload(db, user, profile, private=True)}


@app.get("/api/public/leaderboard")
def public_leaderboard_api(
    response: Response,
    scope: LeaderboardScope = "all_time",
    limit: int = 20,
    offset: int = 0,
    db: Session = Depends(get_db),
) -> dict:
    if not 1 <= limit <= 100:
        raise HTTPException(422, "limit must be between 1 and 100")
    if offset < 0:
        raise HTTPException(422, "offset must be non-negative")
    response.headers["Cache-Control"] = "public, max-age=60, stale-while-revalidate=120"
    return build_public_leaderboard(db, scope, limit=limit, offset=offset)


def _published_profile(db: Session, slug: str, *, artwork: bool = False) -> tuple[PublicProfile, User] | None:
    if not re.fullmatch(r"[a-z0-9]+(?:-[a-z0-9]+)*", slug) or not 3 <= len(slug) <= 32:
        return None
    query = (
        select(PublicProfile, User)
        .join(User, User.id == PublicProfile.user_id)
        .where(PublicProfile.slug == slug, PublicProfile.is_public.is_(True), User.status == "ACTIVE")
    )
    if artwork:
        # Fetch the bytes and their publication settings from the same snapshot.
        query = query.options(undefer(PublicProfile.avatar_data), undefer(PublicProfile.cover_data))
    return db.execute(query).tuples().first()


@app.get("/api/profile/media/{kind}")
def own_profile_media(kind: Literal["avatar", "cover"], user: User = Depends(require_user),
                      db: Session = Depends(get_db)) -> Response:
    profile = db.scalar(select(PublicProfile).where(PublicProfile.user_id == user.id))
    return profile_design.media(profile, kind, private=True)


@app.get("/api/public/profiles/{slug}/media/{kind}")
def public_profile_media(slug: str, kind: Literal["avatar", "cover"],
                         db: Session = Depends(get_db)) -> Response:
    row = _published_profile(db, slug, artwork=True)
    if not row:
        raise HTTPException(404, "Image not found")
    return profile_design.media(row[0], kind, private=False)


@app.get("/api/public/profiles/{slug}")
def public_profile(slug: str, db: Session = Depends(get_db)) -> dict:
    row = _published_profile(db, slug)
    if not row:
        raise HTTPException(404, "Public profile not found")
    profile, user = row
    return {"profile": _public_profile_payload(db, user, profile, private=False)}


@app.post("/api/profile/refresh", dependencies=[Depends(require_csrf)])
def refresh_profile(user: User = Depends(require_user), db: Session = Depends(get_db)) -> dict:
    if not settings.steam_web_api_key:
        raise HTTPException(409, "Steam Web API key не настроен на сервере")
    if user.steam_id64 is None:
        raise HTTPException(409, "SteamID пользователя отсутствует")
    display_name, avatar_url = fetch_steam_profile(user.steam_id64)
    user.display_name = display_name
    user.avatar_url = avatar_url
    db.add(AuditLog(user_id=user.id, action="profile.steam_refreshed", entity_type="user", entity_id=user.id, data={}))
    db.commit()
    db.refresh(user)
    return {"user": serialize_user(user)}


@app.get("/api/board/today")
def board_today(mode: str = "STANDARD", user: User = Depends(require_user), db: Session = Depends(get_db)) -> dict:
    try:
        model = ensure_daily_board(db, user, normalize_mode(mode))
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    board = serialize_board(model)
    board["server_time"] = datetime.now(timezone.utc).isoformat()
    board["provider_status"] = _provider_status(db, model.id)
    board["refresh"] = refresh_summary(db, user.id)
    return board


@app.get("/api/boards/today")
def boards_today(user: User = Depends(require_user), db: Session = Depends(get_db)) -> dict:
    models = ensure_daily_boards(db, user)
    items = []
    for model in models:
        board = serialize_board(model)
        board["provider_status"] = _provider_status(db, model.id)
        items.append(board)
    return {
        "date": today_utc().isoformat(),
        "server_time": datetime.now(timezone.utc).isoformat(),
        "refresh": refresh_summary(db, user.id),
        "boards": items,
    }


@app.post("/api/board/today/lock", dependencies=[Depends(require_csrf)])
def board_lock(payload: LockRequest, user: User = Depends(require_user), db: Session = Depends(get_db)) -> dict:
    try:
        return serialize_board(lock_board(db, user, [str(value) for value in payload.option_ids], payload.mode))
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from exc


@app.post("/api/boards/{mode}/reroll", dependencies=[Depends(require_csrf)])
def board_reroll(mode: str, user: User = Depends(require_user), db: Session = Depends(get_db)) -> dict:
    try:
        board = reroll_board(db, user, mode)
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from exc
    return {"board": serialize_board(board), "refresh": refresh_summary(db, user.id)}


@app.get("/api/progression")
def progression(user: User = Depends(require_user), db: Session = Depends(get_db)) -> dict:
    return user_progression(db, user)


@app.get("/api/reviews/mine")
def my_auto_reviews(user: User = Depends(require_user), db: Session = Depends(get_db)) -> dict:
    items = list(db.scalars(select(AutoReviewCase).where(AutoReviewCase.user_id == user.id).order_by(AutoReviewCase.created_at.desc()).limit(30)).all())
    return {
        "items": [
            {
                "id": item.id,
                "board_id": item.board_id,
                "status": item.status,
                "reasons": item.reasons,
                "context": item.context,
                "reviewer_note": item.reviewer_note,
                "created_at": item.created_at.isoformat(),
                "reviewed_at": item.reviewed_at.isoformat() if item.reviewed_at else None,
            }
            for item in items
        ]
    }


def _review_metric_value(
    metric: str,
    match: Match | None,
    participant: MatchParticipant | None,
) -> float | None:
    if match is None or participant is None:
        return None
    values: dict[str, float | None] = {
        "match.win": (
            1.0
            if participant.won is True
            else (0.0 if participant.won is False else None)
        ),
        "match.duration_s": (
            float(match.duration_s)
            if match.duration_s is not None
            else None
        ),
        "player.kills": (
            float(participant.kills)
            if participant.kills is not None
            else None
        ),
        "player.deaths": (
            float(participant.deaths)
            if participant.deaths is not None
            else None
        ),
        "player.assists": (
            float(participant.assists)
            if participant.assists is not None
            else None
        ),
        "player.net_worth.final": (
            float(participant.net_worth)
            if participant.net_worth is not None
            else None
        ),
        "player.hero_damage": (
            float(participant.hero_damage)
            if participant.hero_damage is not None
            else None
        ),
        "player.object_damage": (
            float(participant.object_damage)
            if participant.object_damage is not None
            else None
        ),
        "player.healing": (
            float(participant.healing)
            if participant.healing is not None
            else None
        ),
        "player.scoreboard_healing": (
            float(participant.healing)
            if participant.healing is not None
            else None
        ),
    }
    if metric == "player.kda":
        if (
            participant.kills is None
            or participant.deaths is None
            or participant.assists is None
        ):
            return None
        return float(
            (participant.kills + participant.assists)
            / max(1, participant.deaths)
        )
    return values.get(metric)


def _review_condition_rows(option: BoardOption) -> list[dict[str, Any]]:
    rows = [
        dict(value)
        for value in (option.conditions or [])
        if isinstance(value, dict)
    ]
    if rows:
        return rows
    return [
        {
            "metric": option.metric,
            "operator": option.operator,
            "target": option.target,
            "capabilities": list(option.required_capabilities or []),
        }
    ]


def _serialize_review_contract(
    db: Session,
    option: BoardOption,
    match: Match | None,
    participant: MatchParticipant | None,
) -> dict[str, Any]:
    required = [str(value) for value in (option.required_capabilities or [])]
    missing = [
        value
        for value in required
        if not match or not capability_available(option, match, value)
    ]
    conditions = []
    for row in _review_condition_rows(option):
        metric = str(row.get("metric") or option.metric)
        operator = str(row.get("operator") or option.operator)
        target = float(row.get("target", option.target))
        capabilities = [
            str(value)
            for value in (row.get("capabilities") or [])
        ]
        missing_caps = [
            value
            for value in capabilities
            if not match or not capability_available(option, match, value)
        ]
        conditions.append(
            {
                "metric": metric,
                "operator": operator,
                "target": target,
                "capabilities": capabilities,
                "missing_capabilities": missing_caps,
                "actual": _review_metric_value(metric, match, participant),
            }
        )

    evaluations = list(
        db.scalars(
            select(Evaluation)
            .where(Evaluation.assignment_id == option.id)
            .order_by(Evaluation.revision.desc())
            .limit(20)
        ).all()
    )
    return {
        "id": option.id,
        "title": option.rendered_title,
        "status": option.status,
        "reward_xp": option.reward_xp,
        "metric": option.metric,
        "operator": option.operator,
        "target": option.target,
        "progress_current": option.progress_current,
        "progress_target": option.progress_target,
        "explanation": option.explanation,
        "required_capabilities": required,
        "missing_capabilities": missing,
        "actual": _review_metric_value(option.metric, match, participant),
        "conditions": conditions,
        "evaluations": [
            {
                "id": evaluation.id,
                "revision": evaluation.revision,
                "status": evaluation.status,
                "evidence_level": evaluation.evidence_level,
                "progress_current": evaluation.progress_current,
                "progress_target": evaluation.progress_target,
                "explanation": evaluation.explanation,
                "created_at": (
                    evaluation.created_at.isoformat()
                    if evaluation.created_at
                    else None
                ),
            }
            for evaluation in evaluations
        ],
    }


def _serialize_auto_review(db: Session, item: AutoReviewCase, *, redact: bool = False) -> dict:
    board = db.scalar(
        select(ContractBoard)
        .options(selectinload(ContractBoard.options))
        .where(ContractBoard.id == item.board_id)
    )
    match = db.get(Match, item.match_id)
    owner = db.get(User, item.user_id)
    participant = None
    gep_evidence = None
    if match and owner and owner.account_id is not None:
        participant = db.scalar(
            select(MatchParticipant).where(
                MatchParticipant.match_id == match.id,
                MatchParticipant.account_id == owner.account_id,
            )
        )
        gep_evidence = db.scalar(
            select(CompanionMatchEvidence).where(
                CompanionMatchEvidence.user_id == owner.id,
                CompanionMatchEvidence.external_match_id
                == match.external_match_id,
            )
        )

    history = list(
        db.scalars(
            select(AuditLog)
            .where(
                AuditLog.entity_type == "auto_review_case",
                AuditLog.entity_id == item.id,
            )
            .order_by(AuditLog.created_at.desc())
            .limit(50)
        ).all()
    )

    return {
        "id": item.id,
        "status": item.status,
        "priority": int(getattr(item, "priority", 50) or 50),
        "board_id": item.board_id,
        "mode": board.game_match_mode if board else None,
        "player": {
            "display_name": owner.display_name if owner else "Unknown",
            "account_id": (
                None
                if redact
                else (owner.account_id if owner else None)
            ),
        },
        "match_id": str(match.external_match_id) if match else None,
        "match_summary": {
            "provider": match.provider if match else None,
            "duration_s": match.duration_s if match else None,
            "mode": match.game_match_mode if match else None,
            "mode_raw": match.provider_mode_raw if match else None,
            "mode_confidence": match.mode_confidence if match else None,
            "scoring_status": match.scoring_status if match else None,
            "settlement_source": (
                match.settlement_source if match else None
            ),
            "integrity_status": (
                match.integrity_status if match else None
            ),
            "audit_status": match.audit_status if match else None,
            "audited_at": (
                match.audited_at.isoformat()
                if match and match.audited_at
                else None
            ),
            "capabilities": list(match.capabilities or []) if match else [],
            "kills": participant.kills if participant else None,
            "deaths": participant.deaths if participant else None,
            "assists": participant.assists if participant else None,
            "net_worth": participant.net_worth if participant else None,
            "hero_damage": participant.hero_damage if participant else None,
            "object_damage": (
                participant.object_damage if participant else None
            ),
            "healing": participant.healing if participant else None,
            "won": participant.won if participant else None,
            "gep_evidence": {
                "captured_at": (
                    gep_evidence.captured_at.isoformat()
                    if gep_evidence and gep_evidence.captured_at
                    else None
                ),
                "kills": gep_evidence.kills if gep_evidence else None,
                "deaths": gep_evidence.deaths if gep_evidence else None,
                "assists": gep_evidence.assists if gep_evidence else None,
                "hero_damage": (
                    gep_evidence.hero_damage if gep_evidence else None
                ),
                "object_damage": (
                    gep_evidence.object_damage if gep_evidence else None
                ),
                "healing": gep_evidence.healing if gep_evidence else None,
                "souls": gep_evidence.souls if gep_evidence else None,
            }
            if gep_evidence
            else None,
        },
        "reasons": item.reasons,
        "context": {} if redact else item.context,
        "reviewer_note": item.reviewer_note,
        "created_at": item.created_at.isoformat(),
        "reviewed_at": (
            item.reviewed_at.isoformat()
            if item.reviewed_at
            else None
        ),
        "claim": review_claim_payload(db, item),
        "contracts": [
            _serialize_review_contract(
                db,
                option,
                match,
                participant,
            )
            for option in (board.options if board else [])
            if option.selected
        ],
        "history": [
            {
                "action": entry.action,
                "actor_user_id": entry.user_id,
                "data": entry.data,
                "created_at": (
                    entry.created_at.isoformat()
                    if entry.created_at
                    else None
                ),
            }
            for entry in history
        ],
    }


def _admin_status_payload(request: Request, db: Session, user: User) -> dict:
    browser_session = _admin_browser_session(request, db)
    expires_at = _admin_elevation_expires(browser_session)
    now = datetime.now(timezone.utc)
    elevated = bool(expires_at and expires_at > now)
    role = _effective_access_role(user)
    return {
        "configured": bool(settings.admin_totp_secret),
        "elevated": elevated,
        "expires_at": expires_at.isoformat() if elevated and expires_at else None,
        "ttl_minutes": settings.admin_session_ttl_minutes,
        "can_manage_roles": role == "OWNER",
        "can_grant_rewards": _can_grant_rewards(user),
        "is_staff": role_has_permission(role, "admin.access"),
        "permissions": permissions_for_role(role),
        "admin": {
            "id": user.id,
            "display_name": user.display_name,
            "steam_id64": str(user.steam_id64 or ""),
            "access_role": role,
            "badges": _display_badges(user),
        },
    }


@app.get("/api/admin/auth/status")
def admin_auth_status(
    request: Request,
    admin: User = Depends(_require_staff_identity),
    db: Session = Depends(get_db),
) -> dict:
    return _admin_status_payload(request, db, admin)


@app.post("/api/admin/auth/totp", dependencies=[Depends(require_csrf)])
def admin_auth_totp(
    payload: AdminTotpRequest,
    request: Request,
    admin: User = Depends(_require_staff_identity),
    db: Session = Depends(get_db),
) -> dict:
    if not settings.admin_totp_secret:
        raise HTTPException(503, "TOTP администратора не настроен")
    browser_session = _admin_browser_session(request, db)
    accepted_step = verify_totp(
        settings.admin_totp_secret,
        payload.code,
        valid_window=1,
        last_accepted_step=browser_session.admin_totp_step,
    )
    if accepted_step is None:
        db.add(AuditLog(user_id=admin.id, action="admin.mfa_failed", entity_type="user", entity_id=admin.id, data={"request_id": getattr(request.state, "request_id", None)}))
        db.commit()
        raise HTTPException(403, "Неверный одноразовый код")
    browser_session.admin_verified_at = datetime.now(timezone.utc)
    browser_session.admin_totp_step = accepted_step
    db.add(AuditLog(user_id=admin.id, action="admin.mfa_verified", entity_type="session", entity_id=browser_session.token_hash[:16], data={"ttl_minutes": settings.admin_session_ttl_minutes}))
    db.commit()
    return _admin_status_payload(request, db, admin)


@app.post("/api/admin/auth/lock", dependencies=[Depends(require_csrf)])
def admin_auth_lock(
    request: Request,
    admin: User = Depends(_require_staff_identity),
    db: Session = Depends(get_db),
) -> dict:
    browser_session = _admin_browser_session(request, db)
    browser_session.admin_verified_at = None
    browser_session.admin_totp_step = None
    db.add(AuditLog(user_id=admin.id, action="admin.locked", entity_type="session", entity_id=browser_session.token_hash[:16], data={}))
    db.commit()
    return {"ok": True}


def _admin_user_summary(db: Session, user: User) -> dict:
    boards_count = db.scalar(select(func.count()).select_from(ContractBoard).where(ContractBoard.user_id == user.id)) or 0
    active_boards = db.scalar(
        select(func.count()).select_from(ContractBoard).where(
            ContractBoard.user_id == user.id,
            ContractBoard.status.in_(("LOCKED", "VERIFYING", "REVIEW_REQUIRED")),
        )
    ) or 0
    session_count = db.scalar(select(func.count()).select_from(SessionToken).where(SessionToken.user_id == user.id)) or 0
    latest_device = db.scalar(
        select(CompanionDevice)
        .where(CompanionDevice.user_id == user.id)
        .order_by(CompanionDevice.last_seen_at.desc().nullslast(), CompanionDevice.created_at.desc())
        .limit(1)
    )
    role = _effective_access_role(user)
    return {
        "id": user.id,
        "steam_id64": str(user.steam_id64 or ""),
        "account_id": user.account_id,
        "display_name": user.display_name,
        "avatar_url": user.avatar_url,
        "xp": user.xp,
        "status": user.status,
        "access_role": role,
        "badges": _display_badges(user),
        "is_admin": role in {"OWNER", "ADMIN"},
        "can_manage_roles": role == "OWNER",
        "created_at": user.created_at.isoformat() if user.created_at else None,
        "updated_at": user.updated_at.isoformat() if user.updated_at else None,
        "boards": int(boards_count),
        "active_boards": int(active_boards),
        "sessions": int(session_count),
        "companion": serialize_device(latest_device),
    }


def _group_counts(db: Session, model: Any, column: Any) -> dict[str, int]:
    return {
        str(key or "UNKNOWN"): int(count)
        for key, count in db.execute(select(column, func.count()).select_from(model).group_by(column)).all()
    }


def _admin_mission_payload(item: MissionDefinition) -> dict:
    return {
        "id": item.id,
        "key": item.key,
        "version": item.version,
        "title": item.title,
        "description": item.description,
        "title_en": item.title_en,
        "description_en": item.description_en,
        "metric": item.metric,
        "operator": item.operator,
        "target": item.target,
        "reward_xp": item.reward_xp,
        "base_xp": item.base_xp,
        "difficulty": item.difficulty,
        "rarity": item.rarity,
        "drop_weight": item.drop_weight,
        "drop_chance_pct": item.drop_chance_pct,
        "category": item.category,
        "required_capabilities": item.required_capabilities or [],
        "game_match_mode": item.game_match_mode,
        "ranked_policy": item.ranked_policy,
        "status": item.status,
        "safety_classification": item.safety_classification,
        "created_at": item.created_at.isoformat() if item.created_at else None,
        "published_at": item.published_at.isoformat() if item.published_at else None,
    }


def _admin_match_payload(db: Session, item: Match) -> dict:
    participant_count = db.scalar(select(func.count()).select_from(MatchParticipant).where(MatchParticipant.match_id == item.id)) or 0
    bound_count = db.scalar(select(func.count()).select_from(BoardOption).where(BoardOption.bound_match_id == item.id)) or 0
    review_count = db.scalar(select(func.count()).select_from(AutoReviewCase).where(AutoReviewCase.match_id == item.id)) or 0
    return {
        "id": item.id,
        "match_id": str(item.external_match_id),
        "provider": item.provider,
        "started_at": item.started_at.isoformat() if item.started_at else None,
        "ended_at": item.ended_at.isoformat() if item.ended_at else None,
        "duration_s": item.duration_s,
        "mode": item.game_match_mode,
        "mode_raw": item.provider_mode_raw,
        "mode_confidence": item.mode_confidence,
        "scoring_status": item.scoring_status,
        "is_final": item.is_final,
        "capabilities": item.capabilities or [],
        "participants": int(participant_count),
        "bound_contracts": int(bound_count),
        "reviews": int(review_count),
        "created_at": item.created_at.isoformat() if item.created_at else None,
    }


@app.get("/api/admin/overview")
def admin_overview(admin: User = Depends(_require_admin), db: Session = Depends(get_db)) -> dict:
    now = datetime.now(timezone.utc)
    online_cutoff = now - timedelta(seconds=settings.companion_online_seconds)
    day_cutoff = now - timedelta(hours=24)
    week_cutoff = now - timedelta(days=7)
    timeline_cutoff = now - timedelta(days=13)

    users_total = db.scalar(select(func.count()).select_from(User)) or 0
    active_boards = db.scalar(select(func.count()).select_from(ContractBoard).where(ContractBoard.status.in_(("LOCKED", "VERIFYING", "REVIEW_REQUIRED")))) or 0
    pending_reviews = db.scalar(select(func.count()).select_from(AutoReviewCase).where(AutoReviewCase.status.in_(("PENDING", "NEEDS_INFO")))) or 0
    failed_jobs = db.scalar(select(func.count()).select_from(Job).where(Job.status == "FAILED")) or 0
    pending_jobs = db.scalar(select(func.count()).select_from(Job).where(Job.status == "PENDING")) or 0
    companion_online = db.scalar(select(func.count()).select_from(CompanionDevice).where(CompanionDevice.revoked_at.is_(None), CompanionDevice.last_seen_at >= online_cutoff)) or 0

    verifying_options = db.scalar(select(func.count()).select_from(BoardOption).where(BoardOption.status == "VERIFYING")) or 0
    verifying_cutoff = now - timedelta(minutes=15)
    verifying_stuck_15m = db.scalar(
        select(func.count()).select_from(BoardOption).where(
            BoardOption.status == "VERIFYING",
            or_(
                BoardOption.locked_at <= verifying_cutoff,
                (BoardOption.locked_at.is_(None) & (BoardOption.created_at <= verifying_cutoff)),
            ),
        )
    ) or 0
    final_verifying_rows = list(
        db.execute(
            select(BoardOption, Match)
            .join(Match, BoardOption.bound_match_id == Match.id)
            .where(BoardOption.status == "VERIFYING", Match.is_final.is_(True))
            .order_by(BoardOption.locked_at.asc().nullsfirst(), BoardOption.created_at.asc())
            .limit(40)
        ).all()
    )
    missing_capabilities: Counter[str] = Counter()
    verification_examples: list[dict[str, Any]] = []
    for option, match in final_verifying_rows:
        available = set(match.capabilities or [])
        missing = [cap for cap in (option.required_capabilities or []) if cap not in available]
        missing_capabilities.update(missing)
        if len(verification_examples) < 12:
            verification_examples.append({
                "board_id": option.board_id,
                "option_id": option.id,
                "title": option.rendered_title,
                "match_id": str(match.external_match_id),
                "mode": match.game_match_mode,
                "missing_capabilities": missing,
                "locked_at": option.locked_at.isoformat() if option.locked_at else None,
            })

    registrations = Counter(item.date().isoformat() for item in db.scalars(select(User.created_at).where(User.created_at >= timeline_cutoff)).all() if item)
    matches = Counter(item.date().isoformat() for item in db.scalars(select(Match.created_at).where(Match.created_at >= timeline_cutoff)).all() if item)
    boards = Counter(item.date().isoformat() for item in db.scalars(select(ContractBoard.created_at).where(ContractBoard.created_at >= timeline_cutoff)).all() if item)
    timeline = []
    for offset in range(13, -1, -1):
        key = (now - timedelta(days=offset)).date().isoformat()
        timeline.append({"date": key, "registrations": registrations[key], "matches": matches[key], "boards": boards[key]})

    companion_versions = {
        str(version or "UNKNOWN"): int(count)
        for version, count in db.execute(
            select(CompanionDevice.version, func.count()).where(CompanionDevice.revoked_at.is_(None)).group_by(CompanionDevice.version)
        ).all()
    }
    return {
        # Backward-compatible headline fields.
        "users": int(users_total),
        "active_boards": int(active_boards),
        "pending_reviews": int(pending_reviews),
        "failed_jobs": int(failed_jobs),
        "pending_jobs": int(pending_jobs),
        "companion_online": int(companion_online),
        "latest_match_id": (
            str(latest_match_id)
            if (latest_match_id := db.scalar(select(func.max(Match.external_match_id)))) is not None
            else None
        ),
        "server_time": now.isoformat(),
        # Admin MAX detail.
        "users_new_24h": int(db.scalar(select(func.count()).select_from(User).where(User.created_at >= day_cutoff)) or 0),
        "users_new_7d": int(db.scalar(select(func.count()).select_from(User).where(User.created_at >= week_cutoff)) or 0),
        "matches_24h": int(db.scalar(select(func.count()).select_from(Match).where(Match.created_at >= day_cutoff)) or 0),
        "matches_7d": int(db.scalar(select(func.count()).select_from(Match).where(Match.created_at >= week_cutoff)) or 0),
        "boards_24h": int(db.scalar(select(func.count()).select_from(ContractBoard).where(ContractBoard.created_at >= day_cutoff)) or 0),
        "xp_issued": int(db.scalar(select(func.coalesce(func.sum(RewardLedgerEntry.delta), 0)).where(RewardLedgerEntry.delta > 0)) or 0),
        "companion_paired": int(db.scalar(select(func.count()).select_from(CompanionDevice).where(CompanionDevice.revoked_at.is_(None))) or 0),
        "board_statuses": _group_counts(db, ContractBoard, ContractBoard.status),
        "board_modes": _group_counts(db, ContractBoard, ContractBoard.game_match_mode),
        "job_statuses": _group_counts(db, Job, Job.status),
        "review_statuses": _group_counts(db, AutoReviewCase, AutoReviewCase.status),
        "match_modes": _group_counts(db, Match, Match.game_match_mode),
        "companion_versions": companion_versions,
        "verification_health": {
            "verifying_options": int(verifying_options),
            "stuck_15m": int(verifying_stuck_15m),
            "final_match_waiting": len(final_verifying_rows),
            "missing_capabilities": dict(missing_capabilities),
            "examples": verification_examples,
        },
        "timeline": timeline,
    }


@app.post(
    "/api/integrations/telegram/webhook",
    include_in_schema=False,
)
async def telegram_integration_webhook(
    request: Request,
    db: Session = Depends(get_db),
) -> dict:
    if not settings.telegram_webhook_enabled:
        raise HTTPException(404, "Not found")

    supplied_secret = request.headers.get(
        "X-Telegram-Bot-Api-Secret-Token",
        "",
    )
    if not verify_telegram_webhook_secret(supplied_secret):
        raise HTTPException(401, "Unauthorized")

    content_length = request.headers.get("content-length")
    if content_length:
        try:
            declared_size = int(content_length)
        except ValueError as exc:
            raise HTTPException(400, "Invalid Content-Length") from exc
        if declared_size < 0:
            raise HTTPException(400, "Invalid Content-Length")
        if declared_size > settings.telegram_webhook_max_body_bytes:
            raise HTTPException(413, "Telegram update is too large")

    body = await request.body()
    if len(body) > settings.telegram_webhook_max_body_bytes:
        raise HTTPException(413, "Telegram update is too large")

    try:
        update = json.loads(body)
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise HTTPException(400, "Invalid Telegram JSON") from exc

    if not isinstance(update, dict):
        raise HTTPException(400, "Telegram update must be an object")

    try:
        return process_telegram_update(db, update)
    except TelegramWebhookError as exc:
        raise HTTPException(exc.status_code, exc.detail) from exc


@app.get("/api/admin/telegram/status")
def admin_telegram_status(
    admin: User = Depends(_require_permission("telegram.bind_self")),
    db: Session = Depends(get_db),
) -> dict:
    return telegram_binding_status(db, user_id=admin.id)

@app.post("/api/admin/telegram/link-token", dependencies=[Depends(require_csrf)])
def admin_telegram_link_token(
    admin: User = Depends(_require_permission("telegram.bind_self")),
    db: Session = Depends(get_db),
) -> dict:
    try:
        link = create_telegram_link_token(db, user_id=admin.id)
    except TelegramBindingError as exc:
        raise HTTPException(exc.status_code, exc.detail) from exc
    return {"link": link.to_dict()}

@app.delete("/api/admin/telegram/binding", dependencies=[Depends(require_csrf)])
def admin_telegram_binding_delete(
    admin: User = Depends(_require_permission("telegram.bind_self")),
    db: Session = Depends(get_db),
) -> dict:
    revoked = revoke_telegram_self_binding(db, user_id=admin.id)
    return {"ok": True, "revoked": revoked, "status": telegram_binding_status(db, user_id=admin.id)}


@app.get("/api/admin/announcements")
def admin_announcements(
    phase: str = "ALL",
    severity: str = "ALL",
    surface: str = "ALL",
    author: str = "",
    query: str = "",
    offset: int = 0,
    limit: int = 100,
    admin: User = Depends(_require_permission("announcements.read")),
    db: Session = Depends(get_db),
) -> dict:
    del admin
    try:
        result = list_admin_announcements(
            db,
            phase=phase,
            severity=severity,
            surface=surface,
            author=author,
            query=query,
            offset=offset,
            limit=limit,
        )
    except AnnouncementError as exc:
        _raise_announcement_error(exc)
    result["feature_flags"] = {
        "enabled": settings.announcements_enabled,
        "site": settings.announcements_site_enabled,
        "companion": settings.announcements_companion_enabled,
        "telegram_mirror": settings.announcements_telegram_mirror_enabled,
    }
    return result


@app.get("/api/admin/announcements/{announcement_id}")
def admin_announcement_detail(
    announcement_id: UUID,
    admin: User = Depends(_require_permission("announcements.read")),
    db: Session = Depends(get_db),
) -> dict:
    del admin
    item = db.get(SystemAnnouncement, str(announcement_id))
    if item is None:
        raise HTTPException(404, "Объявление не найдено")
    return {"item": serialize_admin_announcement(db, item)}


@app.post(
    "/api/admin/announcements",
    dependencies=[Depends(require_csrf)],
)
def admin_announcement_create(
    payload: AdminAnnouncementDraftRequest,
    admin: User = Depends(_require_permission("announcements.drafts.manage")),
    db: Session = Depends(get_db),
) -> dict:
    try:
        item = create_announcement_draft(
            db,
            actor=admin,
            payload=payload.model_dump(exclude={"expected_revision"}),
        )
    except AnnouncementError as exc:
        _raise_announcement_error(exc)
    return {"ok": True, "item": serialize_admin_announcement(db, item)}


@app.patch(
    "/api/admin/announcements/{announcement_id}",
    dependencies=[Depends(require_csrf)],
)
def admin_announcement_update(
    announcement_id: UUID,
    payload: AdminAnnouncementDraftRequest,
    admin: User = Depends(_require_permission("announcements.drafts.manage")),
    db: Session = Depends(get_db),
) -> dict:
    if payload.expected_revision is None:
        raise HTTPException(
            422,
            {
                "code": "ANNOUNCEMENT_REVISION_REQUIRED",
                "message": "expected_revision обязателен для изменения",
            },
        )
    try:
        item = update_announcement_draft(
            db,
            actor=admin,
            announcement_id=str(announcement_id),
            expected_revision=payload.expected_revision,
            payload=payload.model_dump(exclude={"expected_revision"}),
        )
    except AnnouncementError as exc:
        _raise_announcement_error(exc)
    return {"ok": True, "item": serialize_admin_announcement(db, item)}


@app.post(
    "/api/admin/announcements/{announcement_id}/preview",
    dependencies=[Depends(require_csrf)],
)
def admin_announcement_preview(
    announcement_id: UUID,
    payload: AdminAnnouncementPreviewRequest,
    admin: User = Depends(_require_permission("announcements.drafts.manage")),
    db: Session = Depends(get_db),
) -> dict:
    del admin
    item = db.get(SystemAnnouncement, str(announcement_id))
    if item is None:
        raise HTTPException(404, "Объявление не найдено")
    return {
        "item": serialize_announcement(item, locale=payload.locale),
        "surfaces": list(item.surfaces or []),
        "audiences": list(item.audiences or []),
    }


@app.post(
    "/api/admin/announcements/{announcement_id}/publish",
    dependencies=[Depends(require_csrf)],
)
def admin_announcement_publish(
    announcement_id: UUID,
    payload: AdminAnnouncementPublishRequest,
    admin: User = Depends(_require_permission("announcements.publish")),
    db: Session = Depends(get_db),
) -> dict:
    try:
        item = publish_announcement(
            db,
            actor=admin,
            announcement_id=str(announcement_id),
            expected_revision=payload.expected_revision,
            starts_at=payload.starts_at,
            ends_at=payload.ends_at,
            reason=payload.reason,
        )
    except AnnouncementError as exc:
        _raise_announcement_error(exc)
    return {"ok": True, "item": serialize_admin_announcement(db, item)}


@app.post(
    "/api/admin/announcements/{announcement_id}/cancel",
    dependencies=[Depends(require_csrf)],
)
def admin_announcement_cancel(
    announcement_id: UUID,
    payload: AdminAnnouncementCancelRequest,
    admin: User = Depends(_require_permission("announcements.cancel")),
    db: Session = Depends(get_db),
) -> dict:
    try:
        item = cancel_announcement(
            db,
            actor=admin,
            announcement_id=str(announcement_id),
            expected_revision=payload.expected_revision,
            reason=payload.reason,
        )
    except AnnouncementError as exc:
        _raise_announcement_error(exc)
    return {"ok": True, "item": serialize_admin_announcement(db, item)}


@app.post(
    "/api/admin/announcements/{announcement_id}/duplicate",
    dependencies=[Depends(require_csrf)],
)
def admin_announcement_duplicate(
    announcement_id: UUID,
    admin: User = Depends(_require_permission("announcements.drafts.manage")),
    db: Session = Depends(get_db),
) -> dict:
    try:
        item = duplicate_announcement_draft(
            db,
            actor=admin,
            announcement_id=str(announcement_id),
        )
    except AnnouncementError as exc:
        _raise_announcement_error(exc)
    return {"ok": True, "item": serialize_admin_announcement(db, item)}


@app.post(
    "/api/admin/announcements/{announcement_id}/replace",
    dependencies=[Depends(require_csrf)],
)
def admin_announcement_replace(
    announcement_id: UUID,
    payload: AdminAnnouncementReplaceRequest,
    admin: User = Depends(_require_permission("announcements.publish")),
    db: Session = Depends(get_db),
) -> dict:
    try:
        previous, replacement = replace_announcement(
            db,
            actor=admin,
            announcement_id=str(announcement_id),
            expected_revision=payload.expected_revision,
            replacement_id=str(payload.replacement_id),
            replacement_expected_revision=payload.replacement_expected_revision,
            starts_at=payload.starts_at,
            ends_at=payload.ends_at,
            reason=payload.reason,
        )
    except AnnouncementError as exc:
        _raise_announcement_error(exc)
    return {
        "ok": True,
        "previous": serialize_admin_announcement(db, previous),
        "replacement": serialize_admin_announcement(db, replacement),
    }


@app.post(
    "/api/admin/announcements/{announcement_id}/end-time",
    dependencies=[Depends(require_csrf)],
)
def admin_announcement_end_time(
    announcement_id: UUID,
    payload: AdminAnnouncementEndTimeRequest,
    admin: User = Depends(_require_permission("announcements.cancel")),
    db: Session = Depends(get_db),
) -> dict:
    try:
        item = change_announcement_end_time(
            db,
            actor=admin,
            announcement_id=str(announcement_id),
            expected_revision=payload.expected_revision,
            ends_at=payload.ends_at,
            reason=payload.reason,
        )
    except AnnouncementError as exc:
        _raise_announcement_error(exc)
    return {"ok": True, "item": serialize_admin_announcement(db, item)}


@app.get("/api/admin/announcements/{announcement_id}/metrics")
def admin_announcement_metrics(
    announcement_id: UUID,
    admin: User = Depends(_require_permission("announcements.metrics.read")),
    db: Session = Depends(get_db),
) -> dict:
    del admin
    try:
        return announcement_metrics(db, str(announcement_id))
    except AnnouncementError as exc:
        _raise_announcement_error(exc)


@app.get("/api/admin/users")
def admin_users(
    query: str = "",
    role: str = "ALL",
    status: str = "ALL",
    companion: str = "ALL",
    sort: str = "NEWEST",
    offset: int = 0,
    limit: int = 50,
    relay_opted_in: bool = False,
    admin: User = Depends(_require_admin),
    db: Session = Depends(get_db),
) -> dict:
    limit = max(1, min(int(limit), 100))
    offset = max(0, min(int(offset), 100000))
    stmt = select(User)
    if relay_opted_in:
        stmt = stmt.where(exists(select(1).where(ContractRelayConnection.user_id == User.id)))
    value = query.strip()[:120]
    if value:
        clauses = [User.display_name.ilike(f"%{value}%")]
        if value.isdigit():
            number_value = int(value)
            clauses.extend((User.steam_id64 == number_value, User.account_id == number_value))
        stmt = stmt.where(or_(*clauses))

    normalized_role = role.upper()
    owner_ids = [int(item) for item in settings.admin_steam_ids if item.isdigit()]
    if normalized_role == "OWNER":
        stmt = stmt.where(User.steam_id64.in_(owner_ids or [-1]))
    elif normalized_role in ACCESS_ROLES:
        stmt = stmt.where(User.access_role == normalized_role)
        if normalized_role == "PLAYER" and owner_ids:
            stmt = stmt.where(or_(User.steam_id64.is_(None), User.steam_id64.notin_(owner_ids)))

    normalized_status = status.upper()
    if normalized_status in {"ACTIVE", "SUSPENDED"}:
        stmt = stmt.where(User.status == normalized_status)

    online_cutoff = datetime.now(timezone.utc) - timedelta(seconds=settings.companion_online_seconds)
    active_device = exists(select(1).select_from(CompanionDevice).where(CompanionDevice.user_id == User.id, CompanionDevice.revoked_at.is_(None)))
    online_device = exists(select(1).select_from(CompanionDevice).where(CompanionDevice.user_id == User.id, CompanionDevice.revoked_at.is_(None), CompanionDevice.last_seen_at >= online_cutoff))
    companion_filter = companion.upper()
    if companion_filter == "ONLINE":
        stmt = stmt.where(online_device)
    elif companion_filter == "PAIRED":
        stmt = stmt.where(active_device)
    elif companion_filter == "NONE":
        stmt = stmt.where(~active_device)

    total = db.scalar(select(func.count()).select_from(stmt.order_by(None).subquery())) or 0
    sort_value = sort.upper()
    if sort_value == "XP":
        stmt = stmt.order_by(User.xp.desc(), User.created_at.desc())
    elif sort_value == "NAME":
        stmt = stmt.order_by(User.display_name.asc(), User.created_at.desc())
    else:
        stmt = stmt.order_by(User.created_at.desc())
    items = list(db.scalars(stmt.offset(offset).limit(limit)).all())
    return {"items": [_admin_user_summary(db, item) for item in items], "total": int(total), "offset": offset, "limit": limit}


def _admin_board_payload(db: Session, board: ContractBoard) -> dict:
    options = list(db.scalars(select(BoardOption).where(BoardOption.board_id == board.id, BoardOption.selected.is_(True)).order_by(BoardOption.created_at.asc())).all())
    contracts = []
    for option in options:
        bound_external = None
        if option.bound_match_id:
            bound = db.get(Match, option.bound_match_id)
            bound_external = bound.external_match_id if bound else None
        contracts.append({
            "id": option.id,
            "title": option.rendered_title,
            "metric": option.metric,
            "operator": option.operator,
            "target": option.target,
            "reward_xp": option.reward_xp,
            "difficulty": option.difficulty,
            "rarity": option.rarity,
            "category": option.category,
            "conditions": option.conditions or [],
            "fingerprint": option.fingerprint,
            "generator_meta": option.generator_meta or {},
            "required_capabilities": option.required_capabilities or [],
            "status": option.status,
            "progress_current": option.progress_current,
            "explanation": option.explanation,
            "bound_match_id": str(bound_external) if bound_external is not None else None,
        })
    return {
        "id": board.id,
        "date": board.board_date.isoformat(),
        "mode": board.game_match_mode,
        "status": board.status,
        "seed": board.seed,
        "generation": board.generation,
        "generator_version": board.generator_version,
        "attempts_used": board.attempts_used,
        "max_attempts": board.max_attempts,
        "baseline_match_id": str(board.baseline_match_id) if board.baseline_match_id is not None else None,
        "locked_at": board.locked_at.isoformat() if board.locked_at else None,
        "expires_at": board.expires_at.isoformat() if board.expires_at else None,
        "created_at": board.created_at.isoformat() if board.created_at else None,
        "contracts": contracts,
    }


@app.get("/api/admin/users/{user_id}")
def admin_user_detail(user_id: UUID, admin: User = Depends(_require_admin), db: Session = Depends(get_db)) -> dict:
    user = db.get(User, str(user_id))
    if not user:
        raise HTTPException(404, "Пользователь не найден")
    boards = list(db.scalars(select(ContractBoard).where(ContractBoard.user_id == user.id).order_by(ContractBoard.created_at.desc()).limit(30)).all())
    devices = list(db.scalars(select(CompanionDevice).where(CompanionDevice.user_id == user.id).order_by(CompanionDevice.created_at.desc()).limit(20)).all())
    evidence = list(db.scalars(select(CompanionMatchEvidence).where(CompanionMatchEvidence.user_id == user.id).order_by(CompanionMatchEvidence.captured_at.desc()).limit(30)).all())
    events = list(db.scalars(select(CompanionEvent).where(CompanionEvent.user_id == user.id).order_by(CompanionEvent.created_at.desc()).limit(30)).all())
    sessions = list(db.scalars(select(SessionToken).where(SessionToken.user_id == user.id).order_by(SessionToken.last_seen_at.desc()).limit(20)).all())
    rewards = list(db.scalars(select(RewardLedgerEntry).where(RewardLedgerEntry.user_id == user.id).order_by(RewardLedgerEntry.created_at.desc()).limit(40)).all())
    audit = list(db.scalars(select(AuditLog).where(AuditLog.user_id == user.id).order_by(AuditLog.created_at.desc()).limit(30)).all())
    matches: list[dict] = []
    if user.account_id is not None:
        rows = db.execute(select(Match, MatchParticipant).join(MatchParticipant, MatchParticipant.match_id == Match.id).where(MatchParticipant.account_id == user.account_id).order_by(Match.started_at.desc().nullslast(), Match.external_match_id.desc()).limit(30)).all()
        for match, participant in rows:
            matches.append({
                "match_id": str(match.external_match_id),
                "mode": match.game_match_mode,
                "provider": match.provider,
                "is_final": match.is_final,
                "started_at": match.started_at.isoformat() if match.started_at else None,
                "ended_at": match.ended_at.isoformat() if match.ended_at else None,
                "duration_s": match.duration_s,
                "hero_id": participant.hero_id,
                "won": participant.won,
                "kills": participant.kills,
                "deaths": participant.deaths,
                "assists": participant.assists,
                "souls": participant.net_worth,
                "hero_damage": participant.hero_damage,
                "object_damage": participant.object_damage,
                "healing": participant.healing,
            })
    board_ids = {board.id for board in boards}
    recent_jobs = list(
        db.scalars(
            select(Job)
            .where(
                or_(
                    Job.user_id == user.id,
                    Job.board_id.in_(board_ids) if board_ids else Job.id.is_(None),
                )
            )
            .order_by(Job.created_at.desc())
            .limit(40)
        ).all()
    )
    adaptive_profiles = {mode: build_adaptive_profile(db, user, mode) for mode in GAME_MODES}
    return {
        "user": _admin_user_summary(db, user),
        "adaptive_profiles": adaptive_profiles,
        "boards": [_admin_board_payload(db, board) for board in boards],
        "devices": [serialize_device(device) | {"id": device.id, "device_id": device.device_id, "created_at": device.created_at.isoformat() if device.created_at else None, "revoked_at": device.revoked_at.isoformat() if device.revoked_at else None} for device in devices],
        "evidence": [{
            "match_id": str(item.external_match_id),
            "mode": item.game_match_mode,
            "hero_id": item.hero_id,
            "kills": item.kills,
            "deaths": item.deaths,
            "assists": item.assists,
            "hero_damage": item.hero_damage,
            "object_damage": item.object_damage,
            "healing": item.healing,
            "souls": item.souls,
            "captured_at": item.captured_at.isoformat() if item.captured_at else None,
        } for item in evidence],
        "events": [{"event_type": item.event_type, "match_id": str(item.external_match_id) if item.external_match_id else None, "mode": item.game_match_mode, "phase": item.phase, "created_at": item.created_at.isoformat() if item.created_at else None} for item in events],
        "matches": matches,
        "jobs": [{"id": item.id, "type": item.type, "status": item.status, "attempts": item.attempts, "max_attempts": item.max_attempts, "last_error": item.last_error, "run_after": item.run_after.isoformat() if item.run_after else None, "created_at": item.created_at.isoformat() if item.created_at else None} for item in recent_jobs],
        "sessions": [{"created_at": item.created_at.isoformat() if item.created_at else None, "last_seen_at": item.last_seen_at.isoformat() if item.last_seen_at else None, "expires_at": item.expires_at.isoformat() if item.expires_at else None, "admin_elevated": bool(item.admin_verified_at)} for item in sessions],
        "rewards": [{"id": item.id, "source_type": item.source_type, "source_id": item.source_id, "delta": item.delta, "balance_after": item.balance_after, "policy_version": item.policy_version, "created_at": item.created_at.isoformat() if item.created_at else None} for item in rewards],
        "audit": [{"id": item.id, "action": item.action, "entity_type": item.entity_type, "entity_id": item.entity_id, "data": item.data, "created_at": item.created_at.isoformat() if item.created_at else None} for item in audit],
    }


@app.post("/api/admin/users/{user_id}/revoke-companion", dependencies=[Depends(require_csrf)])
def admin_revoke_user_companion(user_id: UUID, admin: User = Depends(_require_admin), db: Session = Depends(get_db)) -> dict:
    user = db.get(User, str(user_id))
    if not user:
        raise HTTPException(404, "Пользователь не найден")
    now = datetime.now(timezone.utc)
    devices = list(db.scalars(select(CompanionDevice).where(CompanionDevice.user_id == user.id)).all())
    changed = 0
    for device in devices:
        if device.revoked_at is None:
            device.revoked_at = now
            changed += 1
    db.add(AuditLog(user_id=admin.id, action="admin.companion_revoked", entity_type="user", entity_id=user.id, data={"devices": changed}))
    db.commit()
    return {"ok": True, "revoked": changed}


@app.post("/api/admin/users/{user_id}/terminate-sessions", dependencies=[Depends(require_csrf)])
def admin_terminate_user_sessions(user_id: UUID, admin: User = Depends(_require_admin), db: Session = Depends(get_db)) -> dict:
    user = db.get(User, str(user_id))
    if not user:
        raise HTTPException(404, "Пользователь не найден")
    if user.id == admin.id:
        raise HTTPException(409, "Собственную сессию завершайте обычным выходом")
    count = len(list(db.scalars(select(SessionToken).where(SessionToken.user_id == user.id)).all()))
    db.execute(delete(SessionToken).where(SessionToken.user_id == user.id))
    db.add(AuditLog(user_id=admin.id, action="admin.sessions_terminated", entity_type="user", entity_id=user.id, data={"sessions": count}))
    db.commit()
    return {"ok": True, "terminated": count}


@app.post("/api/admin/users/{user_id}/identity", dependencies=[Depends(require_csrf)])
def admin_update_user_identity(user_id: UUID, payload: AdminIdentityUpdateRequest, owner: User = Depends(_require_owner), db: Session = Depends(get_db)) -> dict:
    target = db.scalar(select(User).where(User.id == str(user_id)).with_for_update())
    if not target:
        raise HTTPException(404, "Пользователь не найден")
    if _effective_access_role(target) == "OWNER":
        raise HTTPException(409, "Роль владельца задаётся только серверным allowlist и не редактируется из браузера")
    new_badges = sorted({item for item in payload.badges if item in PUBLIC_BADGES})
    old_role = str(getattr(target, "access_role", "PLAYER") or "PLAYER").upper()
    old_badges = sorted(stored_public_badges(target))
    target.access_role = payload.access_role
    target.public_badges = new_badges
    if old_role in {"MODERATOR", "ADMIN"} and payload.access_role not in {
        "MODERATOR",
        "ADMIN",
    }:
        revoke_telegram_binding_for_user(
            db,
            user_id=target.id,
            actor_user_id=owner.id,
            source="ROLE_REMOVED",
            commit=False,
        )
    if old_role == "ADMIN" and payload.access_role != "ADMIN":
        for session in db.scalars(select(SessionToken).where(SessionToken.user_id == target.id)).all():
            session.admin_verified_at = None
            session.admin_totp_step = None
    db.add(AuditLog(user_id=owner.id, action="admin.user_identity_updated", entity_type="user", entity_id=target.id, data={"old_access_role": old_role, "new_access_role": payload.access_role, "old_badges": old_badges, "new_badges": new_badges}))
    db.commit()
    db.refresh(target)
    return {"user": _admin_user_summary(db, target)}


@app.post("/api/admin/users/{user_id}/status", dependencies=[Depends(require_csrf)])
def admin_update_user_status(user_id: UUID, payload: AdminUserStatusRequest, owner: User = Depends(_require_owner), db: Session = Depends(get_db)) -> dict:
    target = db.scalar(select(User).where(User.id == str(user_id)).with_for_update())
    if not target:
        raise HTTPException(404, "Пользователь не найден")
    if _effective_access_role(target) == "OWNER":
        raise HTTPException(409, "OWNER нельзя заблокировать из веб-консоли")
    old_status = target.status
    target.status = payload.status
    sessions_terminated = 0
    companions_revoked = 0
    pairings_invalidated = 0
    if payload.status == "SUSPENDED":
        sessions_terminated = db.scalar(select(func.count()).select_from(SessionToken).where(SessionToken.user_id == target.id)) or 0
        db.execute(delete(SessionToken).where(SessionToken.user_id == target.id))
        pairings_invalidated = (
            db.scalar(
                select(func.count())
                .select_from(CompanionPairing)
                .where(
                    CompanionPairing.user_id == target.id,
                    CompanionPairing.claimed_at.is_(None),
                )
            )
            or 0
        )

        db.execute(
            delete(CompanionPairing).where(
                CompanionPairing.user_id == target.id,
                CompanionPairing.claimed_at.is_(None),
            )
        )
        now = datetime.now(timezone.utc)
        revoke_telegram_binding_for_user(
            db,
            user_id=target.id,
            actor_user_id=owner.id,
            source="ACCOUNT_SUSPENDED",
            commit=False,
        )
        for device in db.scalars(select(CompanionDevice).where(CompanionDevice.user_id == target.id, CompanionDevice.revoked_at.is_(None))).all():
            device.revoked_at = now
            companions_revoked += 1
    db.add(
        AuditLog(
            user_id=owner.id,
            action="admin.user_status_updated",
            entity_type="user",
            entity_id=target.id,
            data={
                "old_status": old_status,
                "new_status": payload.status,
                "reason": payload.reason,
                "sessions_terminated": int(sessions_terminated),
                "companions_revoked": companions_revoked,
                "pairings_invalidated": int(pairings_invalidated),
            },
        )
    )
    db.commit()
    db.refresh(target)
    return {"user": _admin_user_summary(db, target)}


@app.post("/api/admin/users/{user_id}/xp-adjust", dependencies=[Depends(require_csrf)])
def admin_adjust_user_xp(user_id: UUID, payload: AdminXpAdjustRequest, owner: User = Depends(_require_reward_owner), db: Session = Depends(get_db)) -> dict:
    if payload.delta == 0:
        raise HTTPException(422, "Изменение XP не может быть нулевым")
    target = db.scalar(select(User).where(User.id == str(user_id)).with_for_update().execution_options(populate_existing=True))
    if not target:
        raise HTTPException(404, "Пользователь не найден")
    request_key = payload.request_key
    source_id = f"admin:{uuid5(NAMESPACE_URL, f'{owner.id}:{target.id}:{request_key}')}"
    prior = db.scalar(select(RewardLedgerEntry).where(
        RewardLedgerEntry.source_type == "ADMIN_ADJUSTMENT", RewardLedgerEntry.source_id == source_id,
    ))
    if prior:
        event = db.get(AuditLog, prior.id)
        if not event or prior.delta != payload.delta or event.data.get("reason") != payload.reason:
            raise HTTPException(409, "Ключ запроса уже использован для другой корректировки")
        return {"ok": True, "balance": prior.balance_after}
    new_balance = target.xp + payload.delta
    if new_balance < 0:
        raise HTTPException(409, "XP не может стать отрицательным")
    if new_balance > 2_147_483_647:
        raise HTTPException(409, "Достигнут предел XP")
    target.xp = new_balance
    entry = RewardLedgerEntry(user_id=target.id, source_type="ADMIN_ADJUSTMENT", source_id=source_id, delta=payload.delta, balance_after=new_balance, policy_version="admin-1")
    db.add(entry)
    db.flush()
    db.add(AuditLog(id=entry.id, user_id=owner.id, action="admin.xp_adjusted", entity_type="user", entity_id=target.id, data={"delta": payload.delta, "balance_after": new_balance, "reason": payload.reason, "request_key": str(request_key)}))
    db.commit()
    return {"ok": True, "balance": new_balance}


@app.get("/api/admin/jobs")
def admin_jobs(
    status: str = "ALL",
    type: str = "ALL",
    query: str = "",
    limit: int = 100,
    admin: User = Depends(_require_admin),
    db: Session = Depends(get_db),
) -> dict:
    limit = max(1, min(int(limit), 250))
    stmt = select(Job)
    if status.upper() != "ALL":
        stmt = stmt.where(Job.status == status.upper())
    if type.upper() != "ALL":
        stmt = stmt.where(Job.type == type)
    value = query.strip()[:180]
    if value:
        stmt = stmt.where(or_(Job.idempotency_key.ilike(f"%{value}%"), Job.last_error.ilike(f"%{value}%"), Job.type.ilike(f"%{value}%")))
    items = list(db.scalars(stmt.order_by(Job.created_at.desc()).limit(limit)).all())
    return {"items": [{"id": item.id, "type": item.type, "status": item.status, "attempts": item.attempts, "max_attempts": item.max_attempts, "run_after": item.run_after.isoformat() if item.run_after else None, "locked_at": item.locked_at.isoformat() if item.locked_at else None, "locked_by": item.locked_by, "last_error": item.last_error, "idempotency_key": item.idempotency_key, "payload": item.payload, "created_at": item.created_at.isoformat() if item.created_at else None} for item in items], "status_counts": _group_counts(db, Job, Job.status), "type_counts": _group_counts(db, Job, Job.type)}


@app.post("/api/admin/jobs/{job_id}/retry", dependencies=[Depends(require_csrf)])
def admin_retry_job(job_id: UUID, payload: AdminJobRetryRequest, admin: User = Depends(_require_admin), db: Session = Depends(get_db)) -> dict:
    item = db.scalar(select(Job).where(Job.id == str(job_id)).with_for_update())
    if not item:
        raise HTTPException(404, "Задача не найдена")
    if item.status != "FAILED":
        raise HTTPException(409, "Повтор разрешён только для FAILED-задач")
    allowed_types = {"discover_match", "resolve_companion_match", "resolve_companion_match_auto", "evaluate_match", "refresh_review_match"}
    if item.type not in allowed_types:
        raise HTTPException(409, "Этот тип задачи нельзя повторять из веб-админки")
    item.status = "PENDING"
    item.attempts = 0
    item.run_after = datetime.now(timezone.utc)
    item.locked_at = None
    item.locked_by = None
    item.last_error = None
    db.add(AuditLog(user_id=admin.id, action="admin.job_retried", entity_type="job", entity_id=item.id, data={"type": item.type, "reason": payload.reason}))
    db.commit()
    return {"ok": True, "job_id": item.id}


@app.get("/api/admin/audit")
def admin_audit(
    query: str = "",
    action: str = "ALL",
    entity_type: str = "ALL",
    offset: int = 0,
    limit: int = 100,
    admin: User = Depends(_require_admin),
    db: Session = Depends(get_db),
) -> dict:
    limit = max(1, min(int(limit), 250))
    offset = max(0, min(int(offset), 100000))
    stmt = select(AuditLog)
    if action.upper() != "ALL":
        stmt = stmt.where(AuditLog.action == action)
    if entity_type.upper() != "ALL":
        stmt = stmt.where(AuditLog.entity_type == entity_type)
    value = query.strip()[:120]
    if value:
        stmt = stmt.where(or_(AuditLog.action.ilike(f"%{value}%"), AuditLog.entity_type.ilike(f"%{value}%"), AuditLog.entity_id.ilike(f"%{value}%")))
    total = db.scalar(select(func.count()).select_from(stmt.order_by(None).subquery())) or 0
    items = list(db.scalars(stmt.order_by(AuditLog.created_at.desc()).offset(offset).limit(limit)).all())
    user_ids = {item.user_id for item in items if item.user_id}
    users = {user_id: db.get(User, user_id) for user_id in user_ids}
    return {"items": [{"id": item.id, "actor": users.get(item.user_id).display_name if item.user_id and users.get(item.user_id) else None, "actor_user_id": item.user_id, "action": item.action, "entity_type": item.entity_type, "entity_id": item.entity_id, "data": item.data, "created_at": item.created_at.isoformat() if item.created_at else None} for item in items], "total": int(total), "offset": offset, "limit": limit}


@app.get("/api/admin/matches")
def admin_matches(
    match_id: str = "",
    mode: str = "ALL",
    scoring_status: str = "ALL",
    limit: int = 100,
    admin: User = Depends(_require_admin),
    db: Session = Depends(get_db),
) -> dict:
    limit = max(1, min(int(limit), 200))
    stmt = select(Match)
    value = match_id.strip()
    if value:
        if not value.isdigit():
            raise HTTPException(422, "Match ID должен быть числом")
        stmt = stmt.where(Match.external_match_id == int(value))
    if mode.upper() in GAME_MODES or mode.upper() == "UNKNOWN":
        stmt = stmt.where(Match.game_match_mode == mode.upper())
    if scoring_status.upper() != "ALL":
        stmt = stmt.where(Match.scoring_status == scoring_status.upper())
    items = list(db.scalars(stmt.order_by(Match.created_at.desc()).limit(limit)).all())
    return {"items": [_admin_match_payload(db, item) for item in items], "mode_counts": _group_counts(db, Match, Match.game_match_mode), "scoring_counts": _group_counts(db, Match, Match.scoring_status)}


@app.get("/api/admin/matches/{external_match_id}")
def admin_match_detail(external_match_id: int, admin: User = Depends(_require_admin), db: Session = Depends(get_db)) -> dict:
    match = db.scalar(select(Match).where(Match.external_match_id == external_match_id))
    if not match:
        raise HTTPException(404, "Матч не найден")
    participants = list(db.scalars(select(MatchParticipant).where(MatchParticipant.match_id == match.id).order_by(MatchParticipant.account_id.asc())).all())
    options = list(db.scalars(select(BoardOption).where(BoardOption.bound_match_id == match.id).order_by(BoardOption.created_at.asc())).all())
    board_ids = {item.board_id for item in options}
    boards = {board_id: db.get(ContractBoard, board_id) for board_id in board_ids}
    user_ids = {board.user_id for board in boards.values() if board}
    users = {user_id: db.get(User, user_id) for user_id in user_ids}
    reviews = list(db.scalars(select(AutoReviewCase).where(AutoReviewCase.match_id == match.id).order_by(AutoReviewCase.created_at.desc())).all())
    evidence = list(db.scalars(select(CompanionMatchEvidence).where(CompanionMatchEvidence.external_match_id == external_match_id).order_by(CompanionMatchEvidence.captured_at.desc())).all())
    return {
        "match": _admin_match_payload(db, match),
        "participants": [{"account_id": item.account_id, "steam_id64": str(item.steam_id64 or ""), "hero_id": item.hero_id, "team": item.team, "won": item.won, "kills": item.kills, "deaths": item.deaths, "assists": item.assists, "net_worth": item.net_worth, "hero_damage": item.hero_damage, "object_damage": item.object_damage, "healing": item.healing} for item in participants],
        "contracts": [{"option_id": item.id, "board_id": item.board_id, "player": users.get(boards[item.board_id].user_id).display_name if boards.get(item.board_id) and users.get(boards[item.board_id].user_id) else None, "title": item.rendered_title, "status": item.status, "metric": item.metric, "target": item.target, "progress_current": item.progress_current, "explanation": item.explanation} for item in options],
        "reviews": [{"id": item.id, "status": item.status, "reasons": item.reasons, "reviewer_note": item.reviewer_note, "created_at": item.created_at.isoformat() if item.created_at else None, "reviewed_at": item.reviewed_at.isoformat() if item.reviewed_at else None} for item in reviews],
        "companion_evidence": [{"user_id": item.user_id, "mode": item.game_match_mode, "kills": item.kills, "deaths": item.deaths, "assists": item.assists, "hero_damage": item.hero_damage, "object_damage": item.object_damage, "healing": item.healing, "souls": item.souls, "captured_at": item.captured_at.isoformat() if item.captured_at else None} for item in evidence],
    }


@app.get("/api/admin/boards")
def admin_boards(
    query: str = "",
    mode: str = "ALL",
    status: str = "ALL",
    limit: int = 100,
    admin: User = Depends(_require_admin),
    db: Session = Depends(get_db),
) -> dict:
    limit = max(1, min(int(limit), 200))
    stmt = select(ContractBoard, User).join(User, User.id == ContractBoard.user_id)
    value = query.strip()[:120]
    if value:
        clauses = [User.display_name.ilike(f"%{value}%"), ContractBoard.id.ilike(f"%{value}%")]
        if value.isdigit():
            number_value = int(value)
            clauses.extend((User.steam_id64 == number_value, User.account_id == number_value, ContractBoard.baseline_match_id == number_value))
        stmt = stmt.where(or_(*clauses))
    if mode.upper() in GAME_MODES:
        stmt = stmt.where(ContractBoard.game_match_mode == mode.upper())
    if status.upper() != "ALL":
        stmt = stmt.where(ContractBoard.status == status.upper())
    rows = db.execute(stmt.order_by(ContractBoard.created_at.desc()).limit(limit)).all()
    return {"items": [{"board": _admin_board_payload(db, board), "user": {"id": user.id, "display_name": user.display_name, "steam_id64": str(user.steam_id64 or "")}} for board, user in rows], "status_counts": _group_counts(db, ContractBoard, ContractBoard.status), "mode_counts": _group_counts(db, ContractBoard, ContractBoard.game_match_mode)}


@app.get("/api/admin/boards/{board_id}")
def admin_board_detail(board_id: UUID, admin: User = Depends(_require_admin), db: Session = Depends(get_db)) -> dict:
    board = db.get(ContractBoard, str(board_id))
    if not board:
        raise HTTPException(404, "Дело не найдено")
    user = db.get(User, board.user_id)
    options = list(db.scalars(select(BoardOption).where(BoardOption.board_id == board.id).order_by(BoardOption.created_at.asc())).all())
    option_ids = [item.id for item in options]
    evaluations = list(db.scalars(select(Evaluation).where(Evaluation.assignment_id.in_(option_ids)).order_by(Evaluation.created_at.desc())).all()) if option_ids else []
    jobs = list(
        db.scalars(
            select(Job)
            .where(Job.board_id == board.id)
            .order_by(Job.created_at.desc())
            .limit(50)
        ).all()
    )
    reviews = list(db.scalars(select(AutoReviewCase).where(AutoReviewCase.board_id == board.id).order_by(AutoReviewCase.created_at.desc())).all())
    return {
        "board": _admin_board_payload(db, board),
        "user": {"id": user.id, "display_name": user.display_name, "steam_id64": str(user.steam_id64 or ""), "account_id": user.account_id} if user else None,
        "options": [{"id": item.id, "title": item.rendered_title, "description": item.rendered_description, "selected": item.selected, "status": item.status, "metric": item.metric, "operator": item.operator, "target": item.target, "reward_xp": item.reward_xp, "difficulty": item.difficulty, "rarity": item.rarity, "category": item.category, "conditions": item.conditions or [], "fingerprint": item.fingerprint, "generator_meta": item.generator_meta or {}, "progress_current": item.progress_current, "progress_target": item.progress_target, "explanation": item.explanation, "bound_match_id": str(db.get(Match, item.bound_match_id).external_match_id) if item.bound_match_id and db.get(Match, item.bound_match_id) else None} for item in options],
        "evaluations": [{"id": item.id, "assignment_id": item.assignment_id, "revision": item.revision, "status": item.status, "evidence_level": item.evidence_level, "progress_current": item.progress_current, "progress_target": item.progress_target, "score": item.score, "explanation": item.explanation, "facts": item.facts, "created_at": item.created_at.isoformat() if item.created_at else None} for item in evaluations],
        "jobs": [{"id": item.id, "type": item.type, "status": item.status, "attempts": item.attempts, "max_attempts": item.max_attempts, "run_after": item.run_after.isoformat() if item.run_after else None, "last_error": item.last_error, "payload": item.payload, "created_at": item.created_at.isoformat() if item.created_at else None} for item in jobs],
        "reviews": [{"id": item.id, "status": item.status, "reasons": item.reasons, "context": item.context, "reviewer_note": item.reviewer_note, "created_at": item.created_at.isoformat() if item.created_at else None} for item in reviews],
    }


@app.post("/api/admin/boards/{board_id}/retry-verification", dependencies=[Depends(require_csrf)])
def admin_retry_board_verification(
    board_id: UUID,
    admin: User = Depends(_require_admin),
    db: Session = Depends(get_db),
) -> dict:
    board = db.scalar(
        select(ContractBoard)
        .where(ContractBoard.id == str(board_id))
        .with_for_update()
    )
    if not board:
        raise HTTPException(404, "Дело не найдено")
    if board.status != "VERIFYING":
        raise HTTPException(409, "Повторная автоматическая проверка доступна только для VERIFYING")

    selected = list(
        db.scalars(
            select(BoardOption).where(
                BoardOption.board_id == board.id,
                BoardOption.selected.is_(True),
            )
        ).all()
    )
    match_ids = sorted({item.bound_match_id for item in selected if item.bound_match_id})
    if not match_ids:
        raise HTTPException(409, "У дела нет привязанных матчей")

    matches = {
        item.id: item
        for item in db.scalars(select(Match).where(Match.id.in_(match_ids))).all()
    }
    invalid = [match_id for match_id in match_ids if not matches.get(match_id) or not matches[match_id].is_final]
    if invalid:
        raise HTTPException(409, "Не все привязанные матчи подтверждены как final")

    jobs: list[dict[str, Any]] = []
    for match_id in match_ids:
        match = matches[match_id]
        existing = db.scalar(
            select(Job)
            .where(
                Job.type == "evaluate_match",
                Job.board_id == board.id,
                Job.match_id == match.id,
                Job.status.in_(("PENDING", "RUNNING")),
            )
            .order_by(Job.created_at.desc())
            .limit(1)
        )
        if existing:
            jobs.append({"job_id": existing.id, "match_id": str(match.external_match_id), "already_queued": True})
            continue
        job = enqueue_job(
            db,
            "evaluate_match",
            {"board_id": board.id, "match_id": match.id, "admin_retry": True},
            f"admin-evaluate:{board.id}:{match.id}:{secrets.token_hex(6)}",
            max_attempts=max(3, settings.post_match_verification_max_attempts),
            commit=False,
        )
        jobs.append({"job_id": job.id, "match_id": str(match.external_match_id), "already_queued": False})
    db.add(AuditLog(
        user_id=admin.id,
        action="admin.board_verification_retried",
        entity_type="contract_board",
        entity_id=board.id,
        data={"jobs": jobs},
    ))
    db.commit()
    first = jobs[0]
    return {
        "ok": True,
        "jobs": jobs,
        "already_queued": all(bool(item["already_queued"]) for item in jobs),
        "job_id": first["job_id"],
        "match_id": first["match_id"],
    }


@app.get("/api/admin/companions")
def admin_companions(
    query: str = "",
    state: str = "ALL",
    version: str = "ALL",
    limit: int = 150,
    admin: User = Depends(_require_admin),
    db: Session = Depends(get_db),
) -> dict:
    limit = max(1, min(int(limit), 250))
    stmt = select(CompanionDevice, User).join(User, User.id == CompanionDevice.user_id)
    value = query.strip()[:120]
    if value:
        clauses = [User.display_name.ilike(f"%{value}%"), CompanionDevice.device_id.ilike(f"%{value}%")]
        if value.isdigit():
            number_value = int(value)
            clauses.extend((User.steam_id64 == number_value, User.account_id == number_value, CompanionDevice.current_match_id == number_value))
        stmt = stmt.where(or_(*clauses))
    if version.upper() != "ALL":
        stmt = stmt.where(CompanionDevice.version == version)
    online_cutoff = datetime.now(timezone.utc) - timedelta(seconds=settings.companion_online_seconds)
    state_value = state.upper()
    if state_value == "ONLINE":
        stmt = stmt.where(CompanionDevice.revoked_at.is_(None), CompanionDevice.last_seen_at >= online_cutoff)
    elif state_value == "ACTIVE":
        stmt = stmt.where(CompanionDevice.revoked_at.is_(None))
    elif state_value == "REVOKED":
        stmt = stmt.where(CompanionDevice.revoked_at.is_not(None))
    rows = db.execute(stmt.order_by(CompanionDevice.created_at.desc()).limit(limit)).all()
    versions = {str(key or "UNKNOWN"): int(count) for key, count in db.execute(select(CompanionDevice.version, func.count()).group_by(CompanionDevice.version)).all()}
    return {"items": [{"id": device.id, "device_id": device.device_id, "user": {"id": user.id, "display_name": user.display_name, "steam_id64": str(user.steam_id64 or "")}, "status": serialize_device(device), "created_at": device.created_at.isoformat() if device.created_at else None, "revoked_at": device.revoked_at.isoformat() if device.revoked_at else None} for device, user in rows], "version_counts": versions}


@app.post("/api/admin/companions/{device_record_id}/revoke", dependencies=[Depends(require_csrf)])
def admin_revoke_companion_device(device_record_id: UUID, admin: User = Depends(_require_admin), db: Session = Depends(get_db)) -> dict:
    device = db.scalar(select(CompanionDevice).where(CompanionDevice.id == str(device_record_id)).with_for_update())
    if not device:
        raise HTTPException(404, "Companion не найден")
    if device.revoked_at is None:
        device.revoked_at = datetime.now(timezone.utc)
    db.add(AuditLog(user_id=admin.id, action="admin.companion_device_revoked", entity_type="companion_device", entity_id=device.id, data={"device_id": device.device_id, "owner_user_id": device.user_id}))
    db.commit()
    return {"ok": True}


@app.get("/api/admin/missions")
def admin_missions(
    query: str = "",
    mode: str = "ALL",
    status: str = "ALL",
    limit: int = 250,
    admin: User = Depends(_require_admin),
    db: Session = Depends(get_db),
) -> dict:
    limit = max(1, min(int(limit), 500))
    stmt = select(MissionDefinition)
    value = query.strip()[:120]
    if value:
        stmt = stmt.where(or_(MissionDefinition.key.ilike(f"%{value}%"), MissionDefinition.title.ilike(f"%{value}%"), MissionDefinition.metric.ilike(f"%{value}%")))
    if mode.upper() in GAME_MODES:
        stmt = stmt.where(MissionDefinition.game_match_mode == mode.upper())
    if status.upper() != "ALL":
        stmt = stmt.where(MissionDefinition.status == status.upper())
    items = list(db.scalars(stmt.order_by(MissionDefinition.game_match_mode, MissionDefinition.key, MissionDefinition.version.desc()).limit(limit)).all())
    return {"items": [_admin_mission_payload(item) for item in items], "mode_counts": _group_counts(db, MissionDefinition, MissionDefinition.game_match_mode), "status_counts": _group_counts(db, MissionDefinition, MissionDefinition.status), "difficulty_counts": _group_counts(db, MissionDefinition, MissionDefinition.difficulty), "rarity_counts": _group_counts(db, MissionDefinition, MissionDefinition.rarity)}


@app.patch("/api/admin/missions/{mission_id}", dependencies=[Depends(require_csrf)])
def admin_update_mission(mission_id: UUID, payload: AdminMissionUpdateRequest, owner: User = Depends(_require_owner), db: Session = Depends(get_db)) -> dict:
    if not payload.model_fields_set:
        raise HTTPException(422, "Нет изменений")
    item = db.scalar(select(MissionDefinition).where(MissionDefinition.id == str(mission_id)).with_for_update())
    if not item:
        raise HTTPException(404, "Шаблон контракта не найден")
    allowed = {"title", "description", "title_en", "description_en", "target", "reward_xp", "base_xp", "difficulty", "rarity", "drop_weight", "drop_chance_pct", "category", "status"}
    before = {name: getattr(item, name) for name in allowed}
    semantic_fields = set(payload.model_fields_set) - {"status"}
    if item.status == "PUBLISHED" and semantic_fields:
        version = int(
            db.scalar(select(func.max(MissionDefinition.version)).where(MissionDefinition.key == item.key))
            or item.version
        ) + 1
        draft = MissionDefinition(
            key=item.key,
            version=version,
            title=item.title,
            description=item.description,
            title_en=item.title_en,
            description_en=item.description_en,
            metric=item.metric,
            operator=item.operator,
            target=item.target,
            reward_xp=item.reward_xp,
            base_xp=item.base_xp,
            difficulty=item.difficulty,
            rarity=item.rarity,
            drop_weight=item.drop_weight,
            drop_chance_pct=item.drop_chance_pct,
            category=item.category,
            required_capabilities=list(item.required_capabilities or []),
            game_match_mode=item.game_match_mode,
            ranked_policy=item.ranked_policy,
            status="DRAFT",
            safety_classification=item.safety_classification,
            published_at=item.published_at,
        )
        for name in semantic_fields:
            value = getattr(payload, name)
            if name in allowed and value is not None:
                setattr(draft, name, value)
        db.add(draft)
        db.flush()
        db.add(AuditLog(
            user_id=owner.id,
            action="admin.mission_draft_created",
            entity_type="mission_definition",
            entity_id=draft.id,
            data={"key": item.key, "base_version": item.version, "draft_version": draft.version},
        ))
        db.commit()
        db.refresh(draft)
        return {"mission": _admin_mission_payload(draft), "created_as_draft": True}
    for name in payload.model_fields_set:
        if name in allowed:
            value = getattr(payload, name)
            if value is not None:
                setattr(item, name, value)
    after = {name: getattr(item, name) for name in allowed}
    changed = {name: {"from": before[name], "to": after[name]} for name in allowed if before[name] != after[name]}
    if not changed:
        raise HTTPException(422, "Фактических изменений нет")
    if item.status == "PUBLISHED":
        if not item.title_en or not item.description_en:
            raise HTTPException(422, "Для публикации обязательны RU и EN название/описание")
        db.execute(
            MissionDefinition.__table__.update()
            .where(
                MissionDefinition.key == item.key,
                MissionDefinition.id != item.id,
                MissionDefinition.status == "PUBLISHED",
            )
            .values(status="DISABLED")
        )
        item.published_at = datetime.now(timezone.utc)
    db.add(AuditLog(user_id=owner.id, action="admin.mission_updated", entity_type="mission_definition", entity_id=item.id, data={"key": item.key, "version": item.version, "changes": changed}))
    db.commit()
    db.refresh(item)
    return {"mission": _admin_mission_payload(item)}


@app.post("/api/admin/generator/preview", dependencies=[Depends(require_csrf)])
def admin_generator_preview(payload: AdminGeneratorPreviewRequest, admin: User = Depends(_require_admin), db: Session = Depends(get_db)) -> dict:
    missions = list(db.scalars(select(MissionDefinition).where(MissionDefinition.status == "PUBLISHED", MissionDefinition.version == 2, MissionDefinition.game_match_mode == payload.mode).order_by(MissionDefinition.key)).all())
    if len({item.metric for item in missions}) < 6:
        raise HTTPException(409, f"Для {payload.mode} недостаточно разных безопасных метрик для Contracts 2.0")
    boards = []
    frequency: Counter[str] = Counter()
    category_frequency: Counter[str] = Counter()
    rarity_frequency: Counter[str] = Counter()
    difficulty_frequency: Counter[str] = Counter()
    condition_count_frequency: Counter[str] = Counter()
    fingerprints: set[str] = set()
    duplicates = 0
    recent_fingerprints: set[str] = set()
    recent_signatures: set[str] = set()
    for index in range(payload.boards):
        seed = f"{payload.seed_prefix}:{payload.mode}:{index}"
        selected = generate_contracts_v2(
            missions,
            seed,
            board_size=6,
            recent_fingerprints=recent_fingerprints,
            recent_metric_signatures=recent_signatures,
        )
        board_fingerprint = "|".join(sorted(item.fingerprint for item in selected))
        if board_fingerprint in fingerprints:
            duplicates += 1
        fingerprints.add(board_fingerprint)
        for item in selected:
            recent_fingerprints.add(item.fingerprint)
            signature = str(item.generator_meta.get("metric_signature") or "")
            if signature:
                recent_signatures.add(signature)
            frequency[item.base_key] += 1
            category_frequency[item.category] += 1
            rarity_frequency[item.rarity] += 1
            difficulty_frequency[item.difficulty] += 1
            condition_count_frequency[str(len(item.conditions))] += 1
        boards.append({"seed": seed, "fingerprint": board_fingerprint, "contracts": [preview_payload(item) for item in selected]})
    slots = payload.boards * 6
    return {
        "mode": payload.mode,
        "generator_version": GENERATOR_VERSION,
        "boards": boards,
        "stats": {
            "templates_available": len(missions),
            "metrics_available": len({item.metric for item in missions}),
            "boards_generated": payload.boards,
            "unique_boards": len(fingerprints),
            "duplicate_boards": duplicates,
            "contract_frequency": [{"key": key, "count": count, "slot_pct": round(count * 100.0 / slots, 1)} for key, count in frequency.most_common()],
            "categories": dict(category_frequency),
            "rarities": dict(rarity_frequency),
            "difficulties": dict(difficulty_frequency),
            "condition_counts": dict(condition_count_frequency),
        },
    }


def _outbox_health(
    db: Session,
    now: datetime | None = None,
) -> dict:
    now = now or datetime.now(timezone.utc)

    active_where = (
        OutboxEvent.published_at.is_(None),
        OutboxEvent.dead_lettered_at.is_(None),
    )

    pending = int(
        db.scalar(
            select(func.count())
            .select_from(OutboxEvent)
            .where(
                *active_where,
                OutboxEvent.attempts == 0,
            )
        )
        or 0
    )

    retrying = int(
        db.scalar(
            select(func.count())
            .select_from(OutboxEvent)
            .where(
                *active_where,
                OutboxEvent.attempts > 0,
            )
        )
        or 0
    )

    dead_letter = int(
        db.scalar(
            select(func.count())
            .select_from(OutboxEvent)
            .where(OutboxEvent.dead_lettered_at.is_not(None))
        )
        or 0
    )

    oldest = db.scalar(
        select(OutboxEvent.created_at)
        .where(*active_where)
        .order_by(OutboxEvent.created_at.asc())
        .limit(1)
    )

    oldest_pending_seconds: int | None = None
    if oldest is not None:
        if oldest.tzinfo is None:
            oldest = oldest.replace(tzinfo=timezone.utc)

        oldest_pending_seconds = max(
            0,
            int((now - oldest).total_seconds()),
        )

    return {
        "pending": pending,
        "retrying": retrying,
        "dead_letter": dead_letter,
        "oldest_pending_seconds": oldest_pending_seconds,
    }


def _serialize_outbox_event(item: OutboxEvent) -> dict:
    if item.published_at is not None:
        state = "PUBLISHED"
    elif item.dead_lettered_at is not None:
        state = "DEAD_LETTER"
    elif int(item.attempts or 0) > 0:
        state = "RETRYING"
    else:
        state = "PENDING"
    return {
        "id": item.id,
        "event_type": item.event_type,
        "aggregate_id": item.aggregate_id,
        "state": state,
        "attempts": int(item.attempts or 0),
        "run_after": item.run_after.isoformat() if item.run_after else None,
        "published_at": item.published_at.isoformat() if item.published_at else None,
        "dead_lettered_at": item.dead_lettered_at.isoformat() if item.dead_lettered_at else None,
        "last_error": item.last_error,
        "payload": item.payload,
        "created_at": item.created_at.isoformat() if item.created_at else None,
    }

@app.get("/api/admin/system")
def admin_system(admin: User = Depends(_require_admin), db: Session = Depends(get_db)) -> dict:
    now = datetime.now(timezone.utc)
    return {
        "release": {"name": settings.app_name, "version": settings.app_version, "environment": settings.app_env, "service_role": settings.service_role, "contract_generator": GENERATOR_VERSION},
        "database": {"dialect": engine.dialect.name},
        "provider": {"name": settings.provider, "base_url": settings.deadlock_api_base_url, "force_refetch": settings.deadlock_force_refetch, "adapter_version": settings.adapter_version, "mode_classifier_version": settings.mode_classifier_version, "evaluator_version": settings.evaluator_version},
        "contracts": {"board_reset_hour_utc": settings.board_reset_hour_utc, "case_max_attempts": settings.case_max_attempts, "case_ttl_hours": settings.case_ttl_hours, "discovery_retry_seconds": settings.discovery_retry_seconds, "max_discovery_attempts": settings.max_discovery_attempts},
        "companion": {"online_seconds": settings.companion_online_seconds, "pairing_ttl_minutes": settings.companion_pairing_ttl_minutes, "event_retention_days": settings.companion_event_retention_days, "download_configured": bool(settings.companion_download_url), "ingest_enabled": settings.companion_ingest_enabled, "ads_enabled": settings.companion_ads_enabled},
        "kill_switches": {"reward_settlement_enabled": settings.reward_settlement_enabled, "companion_ingest_enabled": settings.companion_ingest_enabled, "companion_ads_enabled": settings.companion_ads_enabled, "announcements_enabled": settings.announcements_enabled, "announcements_site_enabled": settings.announcements_site_enabled, "announcements_companion_enabled": settings.announcements_companion_enabled, "announcements_telegram_mirror_enabled": settings.announcements_telegram_mirror_enabled},
        "security": {"totp_configured": bool(settings.admin_totp_secret), "owner_allowlist_count": len(settings.admin_steam_ids), "admin_session_ttl_minutes": settings.admin_session_ttl_minutes, "docs_enabled": settings.docs_enabled, "demo_auth": settings.allow_demo_auth, "dev_endpoints": settings.allow_dev_endpoints, "cookie_secure": settings.cookie_secure, "trusted_hosts": list(settings.trusted_hosts)},
        "limits": {"global_rate_limit_per_minute": settings.global_rate_limit_per_minute, "auth_rate_limit_per_10_minutes": settings.auth_rate_limit_per_10_minutes, "sync_rate_limit_per_hour": settings.sync_rate_limit_per_hour, "max_request_body_bytes": settings.max_request_body_bytes, "max_provider_response_bytes": settings.max_provider_response_bytes},
        "counts": {"users": int(db.scalar(select(func.count()).select_from(User)) or 0), "missions": int(db.scalar(select(func.count()).select_from(MissionDefinition)) or 0), "matches": int(db.scalar(select(func.count()).select_from(Match)) or 0), "boards": int(db.scalar(select(func.count()).select_from(ContractBoard)) or 0), "jobs": int(db.scalar(select(func.count()).select_from(Job)) or 0), "audit": int(db.scalar(select(func.count()).select_from(AuditLog)) or 0), "announcements": int(db.scalar(select(func.count()).select_from(SystemAnnouncement)) or 0)},
        "outbox": _outbox_health(db, now),
        "server_time": now.isoformat(),
    }


@app.get("/api/admin/outbox")
def admin_outbox(
    state: Literal["ALL", "PENDING", "RETRYING", "DEAD_LETTER", "PUBLISHED"] = "ALL",
    event_type: str = "ALL",
    query: str = "",
    offset: int = 0,
    limit: int = 100,
    admin: User = Depends(_require_admin),
    db: Session = Depends(get_db),
) -> dict:
    del admin
    offset = max(0, min(int(offset), 100_000))
    limit = max(1, min(int(limit), 250))
    stmt = select(OutboxEvent)
    if state == "PENDING":
        stmt = stmt.where(OutboxEvent.published_at.is_(None), OutboxEvent.dead_lettered_at.is_(None), OutboxEvent.attempts == 0)
    elif state == "RETRYING":
        stmt = stmt.where(OutboxEvent.published_at.is_(None), OutboxEvent.dead_lettered_at.is_(None), OutboxEvent.attempts > 0)
    elif state == "DEAD_LETTER":
        stmt = stmt.where(OutboxEvent.dead_lettered_at.is_not(None))
    elif state == "PUBLISHED":
        stmt = stmt.where(OutboxEvent.published_at.is_not(None))
    if event_type.upper() != "ALL":
        stmt = stmt.where(OutboxEvent.event_type == event_type.strip()[:100])
    value = query.strip()[:180]
    if value:
        stmt = stmt.where(
            or_(
                OutboxEvent.id.ilike(f"%{value}%"),
                OutboxEvent.aggregate_id.ilike(f"%{value}%"),
                OutboxEvent.event_type.ilike(f"%{value}%"),
                OutboxEvent.last_error.ilike(f"%{value}%"),
            )
        )
    total = int(db.scalar(select(func.count()).select_from(stmt.order_by(None).subquery())) or 0)
    items = list(db.scalars(stmt.order_by(OutboxEvent.created_at.desc()).offset(offset).limit(limit)).all())
    return {
        "items": [_serialize_outbox_event(item) for item in items],
        "total": total,
        "offset": offset,
        "limit": limit,
        "health": _outbox_health(db),
    }


@app.post("/api/admin/outbox/{event_id}/replay", dependencies=[Depends(require_csrf)])
def admin_replay_outbox(
    event_id: UUID,
    payload: AdminOutboxReplayRequest,
    admin: User = Depends(_require_admin),
    db: Session = Depends(get_db),
) -> dict:
    item = db.scalar(select(OutboxEvent).where(OutboxEvent.id == str(event_id)).with_for_update())
    if not item:
        raise HTTPException(404, "Outbox event не найден")
    if item.published_at is not None:
        raise HTTPException(409, "Уже опубликованное событие нельзя воспроизвести")
    if item.dead_lettered_at is None:
        raise HTTPException(409, "Replay разрешён только для dead-letter события")
    previous = {
        "attempts": int(item.attempts or 0),
        "dead_lettered_at": item.dead_lettered_at.isoformat(),
        "last_error": item.last_error,
    }
    item.attempts = 0
    item.run_after = datetime.now(timezone.utc)
    item.dead_lettered_at = None
    item.last_error = None
    db.add(AuditLog(
        user_id=admin.id,
        action="admin.outbox_replayed",
        entity_type="outbox_event",
        entity_id=item.id,
        data={"reason": payload.reason, "previous": previous},
    ))
    db.commit()
    db.refresh(item)
    return {"ok": True, "event": _serialize_outbox_event(item)}


@app.get("/api/admin/auto-reviews")
def admin_auto_reviews(
    status: Literal[
        "OPEN",
        "ALL",
        "PENDING",
        "NEEDS_INFO",
        "RESOLVED",
        "REJECTED",
    ] = "OPEN",
    mode: str = "ALL",
    claim: Literal["ALL", "FREE", "MINE", "CLAIMED"] = "ALL",
    settlement_source: str = "ALL",
    audit_status: str = "ALL",
    priority: Literal["ALL", "HIGH", "NORMAL"] = "ALL",
    age: Literal["ALL", "15M", "1H", "6H", "24H"] = "ALL",
    reason: str = "",
    claimed_by: str = "",
    query: str = "",
    offset: int = 0,
    limit: int = 100,
    admin: User = Depends(_require_permission("reviews.read")),
    db: Session = Depends(get_db),
) -> dict:
    redact = not role_has_permission(
        _effective_access_role(admin),
        "users.read",
    )
    offset = max(0, min(int(offset), 100_000))
    limit = max(1, min(int(limit), 250))
    now = datetime.now(timezone.utc)

    stmt = (
        select(AutoReviewCase)
        .join(ContractBoard, ContractBoard.id == AutoReviewCase.board_id)
        .join(Match, Match.id == AutoReviewCase.match_id)
        .join(User, User.id == AutoReviewCase.user_id)
    )

    if status == "OPEN":
        stmt = stmt.where(
            AutoReviewCase.status.in_(("PENDING", "NEEDS_INFO"))
        )
    elif status != "ALL":
        stmt = stmt.where(AutoReviewCase.status == status)

    normalized_mode = mode.strip().upper()
    if normalized_mode in GAME_MODES:
        stmt = stmt.where(
            ContractBoard.game_match_mode == normalized_mode
        )

    normalized_source = settlement_source.strip().upper()
    if normalized_source != "ALL":
        stmt = stmt.where(
            Match.settlement_source == normalized_source
        )

    normalized_audit = audit_status.strip().upper()
    if normalized_audit != "ALL":
        stmt = stmt.where(Match.audit_status == normalized_audit)

    if priority == "HIGH":
        stmt = stmt.where(AutoReviewCase.priority <= 25)
    elif priority == "NORMAL":
        stmt = stmt.where(AutoReviewCase.priority > 25)

    age_delta = {
        "15M": timedelta(minutes=15),
        "1H": timedelta(hours=1),
        "6H": timedelta(hours=6),
        "24H": timedelta(hours=24),
    }.get(age)
    if age_delta is not None:
        stmt = stmt.where(
            AutoReviewCase.created_at <= now - age_delta
        )

    active_claim = and_(
        AutoReviewCase.claimed_by_user_id.is_not(None),
        AutoReviewCase.claim_expires_at.is_not(None),
        AutoReviewCase.claim_expires_at > now,
    )
    free_claim = or_(
        AutoReviewCase.claimed_by_user_id.is_(None),
        AutoReviewCase.claim_expires_at.is_(None),
        AutoReviewCase.claim_expires_at <= now,
    )
    if claim == "FREE":
        stmt = stmt.where(free_claim)
    elif claim == "MINE":
        stmt = stmt.where(
            active_claim,
            AutoReviewCase.claimed_by_user_id == admin.id,
        )
    elif claim == "CLAIMED":
        stmt = stmt.where(active_claim)

    reason_value = reason.strip()[:120]
    if reason_value:
        stmt = stmt.where(
            cast(AutoReviewCase.reasons, String).ilike(
                f"%{reason_value}%"
            )
        )

    claimant_value = claimed_by.strip()[:120]
    if claimant_value:
        claimant_ids = list(
            db.scalars(
                select(User.id).where(
                    or_(
                        User.id == claimant_value,
                        User.display_name.ilike(
                            f"%{claimant_value}%"
                        ),
                    )
                )
            ).all()
        )
        if claimant_ids:
            stmt = stmt.where(
                AutoReviewCase.claimed_by_user_id.in_(
                    claimant_ids
                )
            )
        else:
            stmt = stmt.where(AutoReviewCase.id == "")

    value = query.strip()[:180]
    if value:
        clauses = [
            AutoReviewCase.id.ilike(f"%{value}%"),
            AutoReviewCase.board_id.ilike(f"%{value}%"),
            User.display_name.ilike(f"%{value}%"),
        ]
        if value.isdigit():
            number_value = int(value)
            clauses.append(Match.external_match_id == number_value)
            if not redact:
                clauses.extend(
                    (
                        User.steam_id64 == number_value,
                        User.account_id == number_value,
                    )
                )
        stmt = stmt.where(or_(*clauses))

    total = int(
        db.scalar(
            select(func.count()).select_from(
                stmt.order_by(None).subquery()
            )
        )
        or 0
    )
    items = list(
        db.scalars(
            stmt.order_by(
                AutoReviewCase.priority.asc(),
                AutoReviewCase.created_at.asc(),
            )
            .offset(offset)
            .limit(limit)
        ).all()
    )

    oldest = db.scalar(
        select(AutoReviewCase.created_at)
        .where(
            AutoReviewCase.status.in_(("PENDING", "NEEDS_INFO"))
        )
        .order_by(AutoReviewCase.created_at.asc())
        .limit(1)
    )
    if oldest and oldest.tzinfo is None:
        oldest = oldest.replace(tzinfo=timezone.utc)

    open_where = AutoReviewCase.status.in_(
        ("PENDING", "NEEDS_INFO")
    )
    free_count = int(
        db.scalar(
            select(func.count())
            .select_from(AutoReviewCase)
            .where(open_where, free_claim)
        )
        or 0
    )
    claimed_count = int(
        db.scalar(
            select(func.count())
            .select_from(AutoReviewCase)
            .where(open_where, active_claim)
        )
        or 0
    )
    mine_count = int(
        db.scalar(
            select(func.count())
            .select_from(AutoReviewCase)
            .where(
                open_where,
                active_claim,
                AutoReviewCase.claimed_by_user_id == admin.id,
            )
        )
        or 0
    )

    return {
        "items": [
            _serialize_auto_review(db, item, redact=redact)
            for item in items
        ],
        "total": total,
        "offset": offset,
        "limit": limit,
        "status_counts": _group_counts(
            db,
            AutoReviewCase,
            AutoReviewCase.status,
        ),
        "claim_counts": {
            "free": free_count,
            "claimed": claimed_count,
            "mine": mine_count,
        },
        "oldest_open_seconds": (
            max(0, int((now - oldest).total_seconds()))
            if oldest
            else None
        ),
        "server_time": now.isoformat(),
    }


@app.get("/api/admin/auto-reviews/{review_id}")
def admin_auto_review_detail(
    review_id: UUID,
    admin: User = Depends(_require_permission("reviews.read")),
    db: Session = Depends(get_db),
) -> dict:
    item = db.get(AutoReviewCase, str(review_id))
    if item is None:
        raise HTTPException(404, "Внутренняя заявка не найдена")
    redact = not role_has_permission(
        _effective_access_role(admin),
        "users.read",
    )
    return {
        "review": _serialize_auto_review(
            db,
            item,
            redact=redact,
        )
    }


@app.post(
    "/api/admin/auto-reviews/{review_id}/claim",
    dependencies=[Depends(require_csrf)],
)
def admin_claim_auto_review(
    review_id: UUID,
    payload: AutoReviewClaimRequest,
    admin: User = Depends(_require_permission("reviews.claim")),
    db: Session = Depends(get_db),
) -> dict:
    role = _effective_access_role(admin)
    if payload.force and role not in {"OWNER", "ADMIN"}:
        raise HTTPException(
            403,
            "Принудительный перехват доступен только ADMIN/OWNER",
        )
    try:
        claim_payload = claim_review(
            db,
            review_id=str(review_id),
            actor_user_id=admin.id,
            force=payload.force,
        )
    except ReviewClaimError as exc:
        raise HTTPException(exc.status_code, exc.detail) from exc

    item = db.get(AutoReviewCase, str(review_id))
    if item is None:
        raise HTTPException(404, "Внутренняя заявка не найдена")
    redact = not role_has_permission(role, "users.read")
    return {
        "claim": claim_payload,
        "review": _serialize_auto_review(
            db,
            item,
            redact=redact,
        ),
    }


@app.post(
    "/api/admin/auto-reviews/{review_id}/release",
    dependencies=[Depends(require_csrf)],
)
def admin_release_auto_review(
    review_id: UUID,
    payload: AutoReviewClaimRequest,
    admin: User = Depends(_require_permission("reviews.claim")),
    db: Session = Depends(get_db),
) -> dict:
    role = _effective_access_role(admin)
    if payload.force and role not in {"OWNER", "ADMIN"}:
        raise HTTPException(
            403,
            "Принудительное освобождение доступно только ADMIN/OWNER",
        )
    try:
        claim_payload = release_review(
            db,
            review_id=str(review_id),
            actor_user_id=admin.id,
            force=payload.force,
        )
    except ReviewClaimError as exc:
        raise HTTPException(exc.status_code, exc.detail) from exc

    item = db.get(AutoReviewCase, str(review_id))
    if item is None:
        raise HTTPException(404, "Внутренняя заявка не найдена")
    redact = not role_has_permission(role, "users.read")
    return {
        "claim": claim_payload,
        "review": _serialize_auto_review(
            db,
            item,
            redact=redact,
        ),
    }


@app.post(
    "/api/admin/auto-reviews/{review_id}/needs-info",
    dependencies=[Depends(require_csrf)],
)
def admin_auto_review_needs_info(
    review_id: UUID,
    payload: AutoReviewNeedsInfoRequest,
    admin: User = Depends(_require_permission("reviews.decide")),
    db: Session = Depends(get_db),
) -> dict:
    try:
        item = mark_review_needs_info(
            db,
            review_id=str(review_id),
            actor_user_id=admin.id,
            note=payload.note,
        )
    except ReviewClaimError as exc:
        raise HTTPException(exc.status_code, exc.detail) from exc

    redact = not role_has_permission(
        _effective_access_role(admin),
        "users.read",
    )
    return {
        "review": _serialize_auto_review(
            db,
            item,
            redact=redact,
        )
    }


@app.post(
    "/api/admin/auto-reviews/{review_id}/decision-preview",
    dependencies=[Depends(require_csrf)],
)
def preview_auto_review_decision(
    review_id: UUID,
    payload: AutoReviewDecisionRequest,
    admin: User = Depends(_require_permission("reviews.decide")),
    db: Session = Depends(get_db),
) -> dict:
    try:
        result = preview_review_decision(
            db,
            review_id=str(review_id),
            actor_user_id=admin.id,
            source="WEB",
            case_status=payload.status,
            reason_code=payload.reason_code,
            reviewer_note=payload.reviewer_note,
            options=[entry.model_dump(mode="json") for entry in payload.options],
            required_claim_by=admin.id,
        )
    except ModerationError as exc:
        raise HTTPException(exc.status_code, exc.detail) from exc

    return {"decision": result.to_dict()}


@app.post(
    "/api/admin/auto-reviews/{review_id}/decision",
    dependencies=[Depends(require_csrf)],
)
def decide_auto_review(
    review_id: UUID,
    payload: AutoReviewDecisionRequest,
    admin: User = Depends(_require_permission("reviews.decide")),
    db: Session = Depends(get_db),
) -> dict:
    try:
        result = decide_review(
            db,
            review_id=str(review_id),
            actor_user_id=admin.id,
            source="WEB",
            case_status=payload.status,
            reason_code=payload.reason_code,
            reviewer_note=payload.reviewer_note,
            options=[entry.model_dump(mode="json") for entry in payload.options],
            required_claim_by=admin.id,
        )
    except ModerationError as exc:
        raise HTTPException(exc.status_code, exc.detail) from exc

    item = db.get(AutoReviewCase, result.review_id)
    if item is None:
        raise HTTPException(404, "Внутренняя заявка не найдена")

    redact = not role_has_permission(
        _effective_access_role(admin),
        "users.read",
    )
    return {
        "review": _serialize_auto_review(db, item, redact=redact),
        "decision": result.to_dict(),
    }


@app.post("/api/matches/sync", dependencies=[Depends(require_csrf)])
def sync_matches(mode: str = "STANDARD", user: User = Depends(require_user), db: Session = Depends(get_db)) -> dict:
    try:
        board = ensure_daily_board(db, user, normalize_mode(mode))
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    if board.status == "OFFERED":
        raise HTTPException(409, "Сначала зафиксируйте контракты этого режима")
    if board.status == "SETTLED":
        return {"queued": False, "reason": "board_settled"}

    now = datetime.now(timezone.utc)
    candidates = list(
        db.scalars(
            select(Job)
            .where(
                Job.type == "discover_match",
                Job.board_id == board.id,
                Job.status.in_(("PENDING", "RUNNING")),
            )
            .order_by(Job.created_at.asc())
            .limit(1)
        ).all()
    )
    job = candidates[0] if candidates else None
    if job:
        if job.status == "PENDING":
            job.run_after = now
            job.last_error = None
            job.max_attempts = max(job.max_attempts, settings.max_discovery_attempts)
            db.commit()
    else:
        job = enqueue_job(
            db,
            "discover_match",
            {"board_id": board.id},
            f"discover:{board.id}:attempt:{min(board.attempts_used + 1, board.max_attempts)}",
            max_attempts=settings.max_discovery_attempts,
        )
    db.add(AuditLog(user_id=user.id, action="match.sync_requested", entity_type="board", entity_id=board.id, data={"deduplicated": True, "mode": board.game_match_mode}))
    db.commit()
    return {"queued": True, "job_id": job.id, "status": job.status, "next_check_at": job.run_after.isoformat() if job.status == "PENDING" else None}


def _mock_stats(scenario: str, mode: str) -> dict:
    short = mode == "STREET_BRAWL"
    duration = 720 if short else 1950
    base = {"won": True, "kills": 30 if not short else 20, "deaths": 2, "assists": 30 if not short else 24, "net_worth": 65000 if not short else 30000, "hero_damage": 70000 if not short else 40000, "object_damage": 25000 if not short else 0, "healing": 18000 if not short else 9000, "duration_s": duration, "mode": mode}
    if scenario == "failure":
        base.update({"won": False, "kills": 2, "deaths": 11, "assists": 3, "net_worth": 12000, "hero_damage": 7000, "object_damage": 800, "healing": 300})
    elif scenario == "mixed":
        base.update({"won": True, "kills": 7, "deaths": 5, "assists": 14, "net_worth": 28500, "hero_damage": 26000, "object_damage": 6200, "healing": 7500})
    elif scenario == "unknown_mode":
        base["mode"] = "UNKNOWN"
    elif scenario == "missing_data":
        base["healing"] = None
    return base


@app.post("/api/dev/mock-match", dependencies=[Depends(require_csrf)])
def create_mock_match(payload: MockMatchRequest, user: User = Depends(require_user), db: Session = Depends(get_db)) -> dict:
    if not settings.allow_dev_endpoints:
        raise HTTPException(404, "Служебные endpoints отключены")
    board = db.scalar(
        select(ContractBoard)
        .options(selectinload(ContractBoard.options))
        .where(
            ContractBoard.user_id == user.id,
            ContractBoard.board_date == today_utc(),
            ContractBoard.game_match_mode == payload.mode,
        )
    )
    if not board or not board.locked_at:
        raise HTTPException(409, "Сначала выберите и зафиксируйте контракты этого режима")
    if board.status == "SETTLED":
        raise HTTPException(409, "Дело этого режима уже закрыто")
    stats = _mock_stats(payload.scenario, payload.mode)
    mock_time_ms = int(
        datetime.now(timezone.utc).timestamp() * 1000
    )

    for _ in range(16):
        # Keep mock Match IDs time-sortable while giving every millisecond
        # its own non-overlapping 20-bit random namespace.
        external_id = (
            (mock_time_ms << 20)
            | secrets.randbits(20)
        )

        existing_match_id = db.scalar(
            select(Match.id).where(
                Match.external_match_id == external_id
            )
        )

        if existing_match_id is None:
            break
    else:
        raise HTTPException(
            503,
            "Не удалось сгенерировать уникальный тестовый Match ID",
        )
    locked_at = board.locked_at if board.locked_at.tzinfo else board.locked_at.replace(tzinfo=timezone.utc)
    started_at = locked_at + timedelta(seconds=5)
    capabilities = [
        "summary.result", "summary.kills", "summary.deaths", "summary.assists",
        "summary.net_worth", "summary.hero_damage", "summary.object_damage",
        "summary.healing", "summary.duration",
    ]
    if payload.scenario == "missing_data":
        capabilities = ["summary.duration"]
    match = Match(
        external_match_id=external_id, provider="mock", started_at=started_at,
        ended_at=started_at + timedelta(seconds=stats["duration_s"]), duration_s=stats["duration_s"],
        game_match_mode=stats["mode"], provider_mode_raw=f"mock:{stats['mode']}",
        mode_classifier_version=settings.mode_classifier_version, mode_confidence="HIGH" if stats["mode"] != "UNKNOWN" else "LOW",
        scoring_status="SCORED", game_version="local-fixture-v3", is_final=True, capabilities=capabilities,
        raw_summary={"scenario": payload.scenario, "mode": payload.mode},
    )
    db.add(match); db.flush()
    db.add(MatchParticipant(
        match_id=match.id, account_id=user.account_id or 0, steam_id64=user.steam_id64, hero_id=1, team=0, won=stats["won"],
        kills=stats["kills"], deaths=stats["deaths"], assists=stats["assists"], net_worth=stats["net_worth"],
        hero_damage=stats["hero_damage"], object_damage=stats["object_damage"], healing=stats["healing"],
    ))
    db.commit()
    job = enqueue_job(db, "bind_match", {"board_id": board.id, "match_id": match.id}, f"bind:{board.id}:{match.id}")
    return {"created": True, "match_id": str(external_id), "job_id": job.id, "scenario": payload.scenario, "mode": payload.mode}


@app.get("/api/history")
def history(
    limit: int = 100,
    offset: int = 0,
    user: User = Depends(require_user),
    db: Session = Depends(get_db),
) -> dict:
    safe_limit = max(1, min(200, int(limit)))
    safe_offset = max(0, int(offset))
    total_cases = int(
        db.scalar(
            select(func.count(func.distinct(ContractBoard.id)))
            .select_from(ContractBoard)
            .join(BoardOption, BoardOption.board_id == ContractBoard.id)
            .where(
                ContractBoard.user_id == user.id,
                BoardOption.selected.is_(True),
            )
        )
        or 0
    )
    total_assignments = int(
        db.scalar(
            select(func.count())
            .select_from(BoardOption)
            .join(ContractBoard, ContractBoard.id == BoardOption.board_id)
            .where(
                ContractBoard.user_id == user.id,
                BoardOption.selected.is_(True),
            )
        )
        or 0
    )
    cases = _history_cases(db, user, safe_limit, safe_offset)
    items = [item for case in cases for item in case["items"]]
    return {
        "cases": cases,
        "items": items,
        "total": total_cases,
        "total_cases": total_cases,
        "total_assignments": total_assignments,
        "offset": safe_offset,
        "limit": safe_limit,
        "has_more": safe_offset + len(cases) < total_cases,
    }


@app.get("/api/xp-ledger")
def xp_ledger(user: User = Depends(require_user), db: Session = Depends(get_db)) -> dict:
    entries = list(
        db.scalars(
            select(RewardLedgerEntry)
            .where(RewardLedgerEntry.user_id == user.id)
            .order_by(RewardLedgerEntry.created_at.desc())
            .limit(100)
        ).all()
    )
    return {
        "balance": user.xp,
        "items": [
            {
                "id": entry.id,
                "delta": entry.delta,
                "balance_after": entry.balance_after,
                "source_type": entry.source_type,
                "source_id": entry.source_id,
                "created_at": entry.created_at.isoformat(),
            }
            for entry in entries
        ],
    }


@app.post("/api/account/delete", dependencies=[Depends(require_csrf)])
def delete_account(
    payload: DeleteAccountRequest,
    response: Response,
    request: Request,
    user: User = Depends(require_user),
    db: Session = Depends(get_db),
) -> dict:
    leave_for_account_deletion(db, user.id)
    from .services.arena_privacy import purge_account_battles
    purge_account_battles(db, user.id)
    from .services.foundation_analytics import purge_account_events
    purge_account_events(db, user.id)
    from .models import ArchiveCard
    db.execute(delete(ArchiveCard).where(ArchiveCard.creator_id == user.id, ArchiveCard.status.notin_(["PUBLISHED", "ARCHIVED"])))
    account_id = user.account_id
    submissions = list(db.scalars(select(EvidenceSubmission).where(EvidenceSubmission.user_id == user.id)).all())
    if submissions:
        submission_ids = [item.id for item in submissions]
        evidence_files = list(db.scalars(select(EvidenceFile).where(EvidenceFile.submission_id.in_(submission_ids))).all())
        for evidence in evidence_files:
            (Path(settings.evidence_dir) / evidence.storage_name).unlink(missing_ok=True)
    db.add(AuditLog(user_id=None, action="account.deleted", entity_type="user", entity_id=user.id, data={}))
    if account_id is not None:
        db.execute(delete(MatchParticipant).where(MatchParticipant.account_id == account_id))
    db.delete(user)
    db.commit()
    response.delete_cookie(COOKIE_NAME, path="/", secure=settings.cookie_secure, samesite="lax")
    return {"deleted": True}


@app.get("/api/dev/jobs")
def jobs(user: User = Depends(require_user), db: Session = Depends(get_db)) -> dict:
    if not settings.allow_dev_endpoints:
        raise HTTPException(404, "Служебные endpoints отключены")
    items = list(db.scalars(select(Job).order_by(Job.created_at.desc()).limit(30)).all())
    return {
        "items": [
            {
                "id": job.id,
                "type": job.type,
                "status": job.status,
                "attempts": job.attempts,
                "max_attempts": job.max_attempts,
                "run_after": job.run_after.isoformat(),
                "last_error": job.last_error,
            }
            for job in items
        ]
    }


@app.api_route("/api/{path:path}", methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"], include_in_schema=False)
def unknown_api(path: str) -> None:
    del path
    raise HTTPException(404, "API endpoint не найден")


@app.api_route("/auth/{path:path}", methods=["GET", "POST"], include_in_schema=False)
def unknown_auth(path: str) -> None:
    del path
    raise HTTPException(404, "Endpoint авторизации не найден")


@app.get("/openapi.json", include_in_schema=False)
def disabled_openapi() -> None:
    raise HTTPException(404, "Документация API отключена")


@app.get("/docs", include_in_schema=False)
def disabled_docs() -> None:
    raise HTTPException(404, "Документация API отключена")


@app.get("/redoc", include_in_schema=False)
def disabled_redoc() -> None:
    raise HTTPException(404, "Документация API отключена")


source_brand = STATIC.parent.parent / "frontend" / "public" / "brand"
if source_brand.is_dir():
    app.mount("/static/brand", StaticFiles(directory=source_brand), name="brand")
app.mount("/static", StaticFiles(directory=STATIC), name="static")


@app.api_route("/favicon.ico", methods=["GET", "HEAD"], include_in_schema=False)
def favicon() -> RedirectResponse:
    return RedirectResponse("/static/brand/favicon.ico")


@app.api_route("/robots.txt", methods=["GET", "HEAD"], include_in_schema=False)
def robots_txt() -> PlainTextResponse:
    return PlainTextResponse(seo.robots(settings.app_base_url))


@app.api_route("/sitemap.xml", methods=["GET", "HEAD"], include_in_schema=False)
def sitemap_xml() -> Response:
    return Response(content=seo.sitemap(settings.app_base_url), media_type="application/xml")


@app.api_route("/llms.txt", methods=["GET", "HEAD"], include_in_schema=False)
def llms_txt() -> PlainTextResponse:
    return PlainTextResponse(seo.llms_summary(settings.app_base_url), headers={"X-Robots-Tag": "noindex"})


@app.get("/reviewer", include_in_schema=False)
def reviewer_page() -> FileResponse:
    if not reviewer_access_available():
        raise HTTPException(404, "Not found")
    return FileResponse(
        STATIC / "reviewer.html",
        headers={
            "Cache-Control": "no-store, max-age=0",
            "X-Robots-Tag": "noindex, nofollow, noarchive",
        },
    )


@app.get("/pair", include_in_schema=False)
def companion_pairing_page() -> FileResponse:
    return FileResponse(
        STATIC / "pair.html",
        headers={"Cache-Control": "private, no-store", "Referrer-Policy": "no-referrer", "X-Robots-Tag": "noindex, nofollow, noarchive"},
    )


def _legal_response(request: Request, language: str | None = None) -> HTMLResponse:
    selected = language or request_language(request.headers.get("accept-language"))
    slug = request.url.path.rstrip("/").rsplit("/", 1)[-1]
    return HTMLResponse(
        seo.render_legal_page(slug, selected, settings.app_base_url),
        headers={"Vary": "Accept-Language"} if language is None else None,
    )


@app.get("/privacy", include_in_schema=False)
@app.head("/privacy", include_in_schema=False)
def privacy_page(request: Request) -> HTMLResponse:
    return _legal_response(request)


@app.get("/terms", include_in_schema=False)
@app.head("/terms", include_in_schema=False)
def terms_page(request: Request) -> HTMLResponse:
    return _legal_response(request)


@app.get("/support", include_in_schema=False)
@app.head("/support", include_in_schema=False)
def support_page(request: Request) -> HTMLResponse:
    return _legal_response(request)


@app.get("/status", include_in_schema=False)
@app.head("/status", include_in_schema=False)
def public_status_page(request: Request) -> HTMLResponse:
    return _legal_response(request)


@app.get("/changelog", include_in_schema=False)
@app.head("/changelog", include_in_schema=False)
def changelog_page(request: Request) -> HTMLResponse:
    return _legal_response(request)


@app.get("/data-sources", include_in_schema=False)
@app.head("/data-sources", include_in_schema=False)
def data_sources_page(request: Request) -> HTMLResponse:
    return _legal_response(request)


@app.get("/ru/privacy", include_in_schema=False)
@app.head("/ru/privacy", include_in_schema=False)
@app.get("/ru/terms", include_in_schema=False)
@app.head("/ru/terms", include_in_schema=False)
@app.get("/ru/support", include_in_schema=False)
@app.head("/ru/support", include_in_schema=False)
@app.get("/ru/status", include_in_schema=False)
@app.head("/ru/status", include_in_schema=False)
@app.get("/ru/changelog", include_in_schema=False)
@app.head("/ru/changelog", include_in_schema=False)
@app.get("/ru/data-sources", include_in_schema=False)
@app.head("/ru/data-sources", include_in_schema=False)
@app.get("/en/privacy", include_in_schema=False)
@app.head("/en/privacy", include_in_schema=False)
@app.get("/en/terms", include_in_schema=False)
@app.head("/en/terms", include_in_schema=False)
@app.get("/en/support", include_in_schema=False)
@app.head("/en/support", include_in_schema=False)
@app.get("/en/status", include_in_schema=False)
@app.head("/en/status", include_in_schema=False)
@app.get("/en/changelog", include_in_schema=False)
@app.head("/en/changelog", include_in_schema=False)
@app.get("/en/data-sources", include_in_schema=False)
@app.head("/en/data-sources", include_in_schema=False)
def localized_legal_page(request: Request) -> HTMLResponse:
    language = request.url.path.split("/", 2)[1]
    return _legal_response(request, language)


@app.api_route("/social-preview.jpg", methods=["GET", "HEAD"], include_in_schema=False)
def social_preview() -> FileResponse:
    image = STATIC / "social-preview.jpg"
    if not image.is_file():
        image = Path(__file__).resolve().parent.parent / "frontend/src/imports/vnext/brand-hero.jpg"
    return FileResponse(image, media_type="image/jpeg", headers={"Cache-Control": "public, max-age=86400"})


@app.api_route("/u/{slug}/card.jpg", methods=["GET", "HEAD"], include_in_schema=False)
def public_profile_card(slug: str, db: Session = Depends(get_db)) -> Response:
    # Link unfurlers can fetch this image without crawling the disallowed /api tree.
    row = _published_profile(db, slug, artwork=True)
    if not row:
        raise HTTPException(404, "Image not found", headers=profile_design.MEDIA_HEADERS)
    profile, user = row
    return profile_design.calling_card(db, profile, user.display_name)


@app.api_route("/u/{slug}", methods=["GET", "HEAD"], include_in_schema=False)
@app.api_route("/u/{slug}/", methods=["GET", "HEAD"], include_in_schema=False)
def public_profile_document(slug: str, request: Request, db: Session = Depends(get_db)) -> Response:
    visible = _published_profile(db, slug)
    headers = {"X-Robots-Tag": "noindex, follow", "Cache-Control": "private, no-store"}
    if not visible:
        return HTMLResponse(seo.render_not_found(settings.app_base_url), status_code=404, headers=headers)
    if request.url.path.endswith("/"):
        return RedirectResponse(f"/u/{slug}", status_code=308, headers=headers)
    profile, user = visible
    return HTMLResponse(seo.render_document(
        title=f"{user.display_name} (@{slug}) | Deadlock Contracts",
        description=profile.headline or "Публичное досье игрока Deadlock Contracts.",
        image_path=f"/u/{slug}/card.jpg?r={profile.design_revision}",
        body='<main class="public-document"><h1>Профиль игрока</h1><p>Публичное досье загружается…</p></main>',
        language="ru", base=settings.app_base_url, path=f"/u/{slug}", index=False), headers=headers)


@app.api_route("/{path:path}", methods=["GET", "HEAD"], include_in_schema=False)
def spa(path: str) -> Response:
    if seo.valid_indexnow_key(settings.indexnow_key) and path == settings.indexnow_key + ".txt":
        return PlainTextResponse(settings.indexnow_key, headers={"X-Robots-Tag": "noindex", "Cache-Control": "public, max-age=300"})
    if path in {"admin/reviews/", "admin/announcements/"}:
        return RedirectResponse("/" + path.rstrip("/"), status_code=308,
                                headers={"X-Robots-Tag": "noindex, follow", "Cache-Control": "private, no-store"})
    if path in {"admin/reviews", "admin/announcements"}:
        return HTMLResponse(seo.render_document(
            title="Кабинет | Deadlock Contracts", description="Вход в кабинет Deadlock Contracts.",
            body='<main class="public-document"><h1>Кабинет</h1><a href="/auth/steam">Войти через Steam</a></main>',
            language="ru", base=settings.app_base_url, path=None, index=False),
            headers={"X-Robots-Tag": "noindex, follow", "Cache-Control": "private, no-store"})
    resolved = seo.resolve_public_path("/" + path)
    if resolved:
        page, language, redirect = resolved
        if redirect:
            return RedirectResponse(redirect, status_code=308)
        headers = {} if seo.PAGES[page]["index"] else {"X-Robots-Tag": "noindex, follow"}
        return HTMLResponse(seo.render_public_page(page, language, settings.app_base_url), headers=headers)
    # Known service URLs with a redundant trailing slash keep working.
    trimmed = path.rstrip("/")
    parts = trimmed.split("/")
    if path != trimmed and (trimmed in seo.LEGAL or len(parts) == 2 and parts[0] in seo.LANGUAGES and parts[1] in seo.LEGAL):
        return RedirectResponse("/" + trimmed, status_code=308)
    language = "en" if path.startswith("en/") else "ru"
    return HTMLResponse(seo.render_not_found(settings.app_base_url, language), status_code=404,
                        headers={"X-Robots-Tag": "noindex, follow"})

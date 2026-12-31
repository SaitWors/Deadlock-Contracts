from __future__ import annotations

from datetime import datetime, time, timedelta, timezone
from typing import Literal

from pydantic import ValidationError
from sqlalchemy import case, func, or_, select, tuple_
from sqlalchemy.orm import Session, load_only

from ..config import settings
from ..journey_models import JourneyAward, JourneyPolicy, JourneyPreference, JourneyRank
from ..models import (
    ArchiveCard,
    ArchiveItem,
    ArchiveShowcase,
    BoardOption,
    ContractBoard,
    Evaluation,
    Match,
    PublicProfile,
    RewardLedgerEntry,
    User,
)
from .progression import progression_from_xp
from .public_badges import stored_public_badges

LeaderboardScope = Literal["all_time", "today", "rare", "mastery"]
TRUSTED_REWARD_SOURCES = ("assignment", "AUTO_REVIEW", "MANUAL_EVIDENCE")


def _eligible_players(db: Session) -> list[tuple[User, PublicProfile]]:
    return list(
        db.execute(
            select(User, PublicProfile)
            .join(PublicProfile, PublicProfile.user_id == User.id)
            .options(
                load_only(User.id, User.display_name, User.avatar_url, User.xp, User.public_badges),
                load_only(PublicProfile.user_id, PublicProfile.slug, PublicProfile.headline,
                          PublicProfile.design, PublicProfile.design_revision, PublicProfile.theme,
                          PublicProfile.is_public, PublicProfile.show_stats,
                          PublicProfile.show_achievements, PublicProfile.show_showcase),
            )
            .where(
                User.status == "ACTIVE",
                PublicProfile.is_public.is_(True),
                PublicProfile.show_stats.is_(True),
            )
        ).all()
    )


def _gep_attested_assignment_ids(
    db: Session,
    user_ids: list[str],
) -> list[str]:
    """Return only assignments settled from CLIENT_ATTESTED_GEP matches.

    Legacy assignment ledger rows may not have a BoardOption/Evaluation link
    at all, so they must not disappear from the public leaderboard merely
    because the new Alpha.11 GEP policy exists.
    """

    if (
        not user_ids
        or settings.gep_settlement_leaderboard_eligible
    ):
        return []

    return list(
        db.scalars(
            select(BoardOption.id)
            .join(
                ContractBoard,
                ContractBoard.id == BoardOption.board_id,
            )
            .join(
                Evaluation,
                Evaluation.id == BoardOption.final_evaluation_id,
            )
            .join(
                Match,
                Match.id == Evaluation.match_id,
            )
            .where(
                ContractBoard.user_id.in_(user_ids),
                BoardOption.selected.is_(True),
                BoardOption.status == "COMPLETED",
                Match.integrity_status == "CLIENT_ATTESTED_GEP",
            )
        ).all()
    )


def _positive_verified_xp(
    db: Session,
    user_ids: list[str],
    excluded_gep_assignments: list[str],
    today_start: datetime,
) -> dict[str, tuple[int, int]]:
    if not user_ids:
        return {}

    assignment_filter = (
        RewardLedgerEntry.source_type == "assignment"
    )
    if excluded_gep_assignments:
        assignment_filter = (
            assignment_filter
            & RewardLedgerEntry.source_id.not_in(
                excluded_gep_assignments
            )
        )

    eligible_source = or_(
        RewardLedgerEntry.source_type.in_(
            ("AUTO_REVIEW", "MANUAL_EVIDENCE")
        ),
        assignment_filter,
    )

    statement = (
        select(
            RewardLedgerEntry.user_id,
            func.sum(RewardLedgerEntry.delta),
            func.sum(case(
                (RewardLedgerEntry.created_at >= today_start, RewardLedgerEntry.delta),
                else_=0,
            )),
        )
        .where(
            RewardLedgerEntry.user_id.in_(user_ids),
            RewardLedgerEntry.asset == "XP",
            RewardLedgerEntry.delta > 0,
            eligible_source,
        )
        .group_by(RewardLedgerEntry.user_id)
    )

    return {
        user_id: (int(total), int(today))
        for user_id, total, today in db.execute(statement)
    }


def _completion_stats(
    db: Session,
    user_ids: list[str],
    excluded_gep_assignments: list[str],
) -> dict[str, dict[str, int]]:
    if not user_ids:
        return {}

    statement = (
        select(
            ContractBoard.user_id,
            func.count(BoardOption.id).label("completed"),
            func.coalesce(
                func.sum(
                    case(
                        (BoardOption.rarity == "EPIC", 2),
                        (BoardOption.rarity == "RARE", 1),
                        else_=0,
                    )
                ),
                0,
            ).label("rare_score"),
            func.coalesce(
                func.sum(
                    case(
                        (BoardOption.difficulty == "EXTREME", 2),
                        (BoardOption.difficulty == "HARD", 1),
                        else_=0,
                    )
                ),
                0,
            ).label("mastery_score"),
        )
        .join(
            ContractBoard,
            ContractBoard.id == BoardOption.board_id,
        )
        .where(
            ContractBoard.user_id.in_(user_ids),
            BoardOption.selected.is_(True),
            BoardOption.status == "COMPLETED",
        )
        .group_by(ContractBoard.user_id)
    )

    if excluded_gep_assignments:
        statement = statement.where(
            BoardOption.id.not_in(excluded_gep_assignments)
        )

    rows = db.execute(statement).all()

    return {
        str(user_id): {
            "completed": int(completed or 0),
            "rare_score": int(rare_score or 0),
            "mastery_score": int(mastery_score or 0),
        }
        for user_id, completed, rare_score, mastery_score in rows
    }


def _published_titles(db: Session, profiles: list[PublicProfile]) -> dict[str, dict[str, str]]:
    """Fetch only the published title slot and its live entitlement, never private progress."""
    # Journey's legacy achievements depend on this module's eligibility rules.
    from .journey_view import CATALOGUE, can_display, rewards

    permitted = [profile.user_id for profile in profiles if can_display(profile)]
    if not permitted:
        return {}
    statement = (
        select(JourneyPreference.user_id, JourneyPreference.title_id)
        .join(JourneyAward, (JourneyAward.user_id == JourneyPreference.user_id)
              & (JourneyAward.achievement_id == JourneyPreference.title_id))
        .outerjoin(JourneyPolicy, JourneyPolicy.achievement_id == JourneyPreference.title_id)
        .where(
            JourneyPreference.user_id.in_(permitted),
            JourneyPreference.publish.is_(True),
            JourneyPolicy.reward_enabled.is_not(False),
        )
    )
    return {
        user_id: title.title
        for user_id, key in db.execute(statement)
        if (title := CATALOGUE.get(key)) and "title" in rewards(title)
    }


def _public_card_art(db: Session, user_ids: list[str]) -> dict[str, str]:
    """First owned card in each public showcase, in slot order. Leave artwork bytes deferred."""
    if not user_ids:
        return {}
    slots = db.execute(select(ArchiveShowcase.user_id, ArchiveShowcase.card_ids).where(
        ArchiveShowcase.user_id.in_(user_ids), ArchiveShowcase.is_public.is_(True),
    ))
    pairs = [(user_id, card_id) for user_id, card_ids in slots for card_id in card_ids]
    if not pairs:
        return {}
    owned = set(db.execute(
        select(ArchiveItem.user_id, ArchiveItem.card_id).distinct()
        .join(ArchiveCard, ArchiveCard.id == ArchiveItem.card_id)
        .where(
            tuple_(ArchiveItem.user_id, ArchiveItem.card_id).in_(pairs),
            ArchiveItem.state == "OWNED", ArchiveItem.scope == "REAL",
            ArchiveCard.image_data.is_not(None),
        )
    ))
    first = {}
    for user_id, card_id in pairs:
        if (user_id, card_id) in owned:
            first.setdefault(user_id, card_id)
    return first


def _decorate(db: Session, rows: list[dict], players: list[tuple[User, PublicProfile]]) -> None:
    """Rows are shared by the page, leaders and viewer context. Enrich each just once."""
    from .profile_design import Appearance, presentation

    by_slug = {row["slug"]: row for row in rows}
    visible = [(user, profile) for user, profile in players if profile.slug in by_slug]
    titles = _published_titles(db, [profile for _, profile in visible])
    card_rows = {}
    for user, profile in visible:
        row = by_slug[profile.slug]
        try:
            design = presentation(profile, private=False)
        except ValidationError:
            # A stale saved design must not break rank observations or reveal a hidden Steam avatar.
            design = {"appearance": Appearance(avatar="initials", cover="plain").model_dump()}
        appearance = design["appearance"]
        row.update(
            level=progression_from_xp(user.xp)["level"],
            headline=profile.headline,
            badges=sorted(stored_public_badges(user)),
            title=titles.get(user.id),
            appearance=appearance,
            cover_url=design.get("cover_url"),
            avatar_url=user.avatar_url if appearance["avatar"] == "steam" else design.get("avatar_url"),
        )
        if "card" in (appearance["cover"], appearance["avatar"]):
            card_rows[user.id] = row
    for user_id, card_id in _public_card_art(db, list(card_rows)).items():
        row = card_rows[user_id]
        for kind in ("cover", "avatar"):
            if row["appearance"][kind] == "card":
                row[kind + "_url"] = f"/api/public/players/{row['slug']}/archive/cards/{card_id}/image"


def _standing(rows: list[dict], mine: dict) -> dict:
    rank = mine["rank"]
    above = rows[rank - 2] if rank > 1 else None
    below = rows[rank] if rank < len(rows) else None
    target = next((rows[place - 1] for place in (10, 3, 1) if rank > place), None)
    # Equal scores still use the existing tie-breaks. One point more beats every tie.
    return {
        "above": above,
        "below": below,
        "to_pass": above["score"] - mine["score"] + 1 if above else None,
        "milestone": {
            "rank": target["rank"],
            "score": target["score"],
            "to_pass": target["score"] - mine["score"] + 1,
        } if target else None,
    }


def public_leaderboard(
    db: Session,
    scope: LeaderboardScope,
    *,
    limit: int = 50,
    offset: int = 0,
    now: datetime | None = None,
    viewer: User | None = None,
) -> dict:
    now = now or datetime.now(timezone.utc)
    now = now.astimezone(timezone.utc) if now.tzinfo else now.replace(tzinfo=timezone.utc)
    players = _eligible_players(db)
    user_ids = [user.id for user, _ in players]
    today_start = datetime.combine(
        now.date(),
        time.min,
        tzinfo=timezone.utc,
    )
    excluded = _gep_attested_assignment_ids(db, user_ids)
    xp = _positive_verified_xp(db, user_ids, excluded, today_start)
    completion_stats = _completion_stats(db, user_ids, excluded)

    scoring = {
        "all_time": {
            "label": "VERIFIED XP",
            "description": (
                "Server-awarded contract XP only. "
                "Administrative XP adjustments are excluded."
            ),
        },
        "today": {
            "label": "XP TODAY",
            "description": (
                "Verified contract XP earned since 00:00 UTC."
            ),
        },
        "rare": {
            "label": "RARE SCORE",
            "description": (
                "RARE completion = 1 point, "
                "EPIC completion = 2 points."
            ),
        },
        "mastery": {
            "label": "MASTERY SCORE",
            "description": (
                "HARD completion = 1 point, "
                "EXTREME completion = 2 points."
            ),
        },
    }[scope]

    rows: list[dict] = []

    for user, profile in players:
        stats = completion_stats.get(
            user.id,
            {
                "completed": 0,
                "rare_score": 0,
                "mastery_score": 0,
            },
        )

        verified_xp, today_xp = xp.get(user.id, (0, 0))
        score = {
            "all_time": verified_xp,
            "today": today_xp,
            "rare": stats["rare_score"],
            "mastery": stats["mastery_score"],
        }[scope]

        if score <= 0:
            continue

        rows.append(
            {
                "slug": profile.slug,
                "display_name": user.display_name,
                "score": int(score),
                "verified_xp": verified_xp,
                "contracts_completed": stats["completed"],
            }
        )

    rows.sort(
        key=lambda item: (
            -item["score"],
            -item["verified_xp"],
            -item["contracts_completed"],
            item["display_name"].casefold(),
            item["slug"],
        )
    )

    for index, row in enumerate(rows, start=1):
        row["rank"] = index

    viewer_profile = next((profile for user, profile in players if viewer and user.id == viewer.id), None)
    mine = next((row for row in rows if viewer_profile and row["slug"] == viewer_profile.slug), None)
    offset = max(0, int(offset))
    page = rows[offset:offset + max(1, min(int(limit), 100))]
    leaders = rows[:3]
    result = {
        "scope": scope,
        "generated_at": now.isoformat(),
        "reset_at": (
            today_start + timedelta(days=1)
        ).isoformat()
        if scope == "today"
        else None,
        "scoring": scoring,
        "eligibility": (
            "Public profile + public stats enabled + "
            "at least one scoring result for this board."
        ),
        "offset": offset,
        "rows": page,
        "leaders": leaders,
        "total": len(rows),
    }
    visible = leaders + page
    if viewer and mine:
        standing = _standing(rows, mine)
        visible.extend(row for row in (mine, standing["above"], standing["below"]) if row)
        result["me"] = {"row": mine, "reason": None, **standing}
        if scope == "all_time":
            from .journey_view import iso

            best = db.get(JourneyRank, viewer.id)
            result["me"]["best_observed"] = {
                "rank": best.rank,
                "observed_at": iso(best.observed_at),
            } if best else None
    elif viewer:
        result["me"] = {"row": None, "reason": "NO_SCORE" if viewer_profile else "PRIVATE_PROFILE"}
    _decorate(db, visible, players)
    return result

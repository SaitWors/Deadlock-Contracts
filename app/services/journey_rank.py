"""Sample the public all-time top 100 for private Journey records."""

from datetime import datetime, timezone

from sqlalchemy import case, literal, select, text
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert

from ..journey_models import JourneyRank, JourneyState
from ..models import PublicProfile, User, utcnow
from .archive import aware
from .leaderboard import public_leaderboard


def observe_ranks(factory, *, now: datetime | None = None) -> None:
    with factory.begin() as db:
        # The public board identifies players by mutable slugs. Read the
        # standings and resolve those slugs from the same database snapshot.
        if db.get_bind().dialect.name == "postgresql":
            db.execute(text("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ"))
            insert = pg_insert
        else:
            connection = db.connection()
            if not connection.connection.driver_connection.in_transaction:
                connection.exec_driver_sql("BEGIN")
            insert = sqlite_insert

        at = aware(now or utcnow()).astimezone(timezone.utc)
        board = public_leaderboard(db, "all_time", limit=100, now=at)
        ranks = {row["slug"]: row["rank"] for row in board["rows"]}
        if not ranks:
            return

        # Apply Journey eligibility after ranking to preserve the true places.
        rows = (select(JourneyState.user_id, case(ranks, value=PublicProfile.slug), literal(at))
                .join(PublicProfile, PublicProfile.user_id == JourneyState.user_id)
                .join(User, User.id == JourneyState.user_id)
                .where(PublicProfile.slug.in_(ranks), PublicProfile.is_public.is_(True),
                       PublicProfile.show_stats.is_(True), User.status == "ACTIVE")
                .order_by(JourneyState.user_id))
        candidate = insert(JourneyRank).from_select(["user_id", "rank", "observed_at"], rows)
        db.execute(candidate.on_conflict_do_update(
            index_elements=["user_id"],
            set_={"rank": candidate.excluded.rank, "observed_at": candidate.excluded.observed_at},
            where=candidate.excluded.rank < JourneyRank.rank,
        ))

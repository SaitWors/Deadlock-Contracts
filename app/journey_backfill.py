"""Bounded operator replay. Run `python -m app.journey_backfill --help` in the release image."""
from __future__ import annotations

import argparse
import json
import time
from collections import Counter

from sqlalchemy import select, text

from .db import SessionLocal
from .models import User
from .services.journey_engine import reconcile


def replay(factory, *, after="", limit=100, batch_size=20, pause_ms=500, apply=False):
    """Emit a restart cursor only after each user's transaction succeeds.

    Replaying the same interval is safe. A concurrent live invalidation stays in
    the queue. A dry run never changes the snapshot or claims a pending job.
    """
    if not (1 <= batch_size <= 100 and 1 <= limit <= 10000 and 0 <= pause_ms <= 60000):
        raise ValueError("Check batch-size (1–100), limit (1–10000) and pause-ms (0–60000)")
    totals = Counter()
    while totals["players"] < limit:
        with factory() as db:
            ids = db.scalars(select(User.id).where(User.id > after, User.status == "ACTIVE")
                             .order_by(User.id).limit(min(batch_size, limit - totals["players"]))).all()
        if not ids:
            break
        for user_id in ids:
            with factory.begin() as db:
                if not apply and db.get_bind().dialect.name == "postgresql":
                    db.execute(text("SET TRANSACTION READ ONLY"))
                result = reconcile(db, user_id, dry_run=not apply)
            totals.update(result)
            totals["players"] += 1
            after = user_id
            print(json.dumps({"dry_run": not apply, "after": after, **totals}), flush=True)
        if len(ids) < batch_size or totals["players"] == limit:
            break
        time.sleep(pause_ms / 1000)
    return after, dict(totals)


def main():
    parser = argparse.ArgumentParser(description="Review Journey changes before a separately authorized replay.")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--dry-run", action="store_true", help="Calculate only (default)")
    mode.add_argument("--apply", action="store_true", help="Write confirmed progress and cosmetic awards")
    parser.add_argument("--after", default="", help="Last completed player ID in the previous log")
    parser.add_argument("--limit", type=int, default=100, help="Maximum players in this invocation (1–10000)")
    parser.add_argument("--batch-size", type=int, default=20, help="Players between pauses (1–100)")
    parser.add_argument("--pause-ms", type=int, default=500, help="Delay between batches (0–60000 ms)")
    args = parser.parse_args()
    cursor, totals = replay(SessionLocal, after=args.after, limit=args.limit, batch_size=args.batch_size,
                            pause_ms=args.pause_ms, apply=args.apply)
    print(json.dumps({"finished": True, "dry_run": not args.apply, "after": cursor, **totals}))


if __name__ == "__main__":
    main()

"""Fetch real climate data once (for cron, or for a historical backfill).

    python scripts/sync_climate.py                                  # recent days, plus preliminary days now final
    python scripts/sync_climate.py --start 2014-01-01 --end 2020-12-31

A backfill runs at roughly 2 to 3 days of data per second and resumes where it stopped.
"""

from __future__ import annotations

import argparse
import sys
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.db import SessionLocal  # noqa: E402
from app.services import climate  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--start", type=date.fromisoformat)
    ap.add_argument("--end", type=date.fromisoformat)
    a = ap.parse_args()
    db = SessionLocal()
    try:
        runs = climate.run_locked(db, climate.sync_all, a.start, a.end)
    except climate.SyncBusy as e:
        print(e)
        return 0
    finally:
        db.close()
    for r in runs:
        print(f"{r.filename}: {r.status}, {r.rows_accepted:,} sector-days, {(r.issue_counts or {}).get('_summary')}"
              + (f" ({r.error_message})" if r.error_message else ""))
    return 1 if any(r.status == "failed" for r in runs) else 0


if __name__ == "__main__":
    sys.exit(main())

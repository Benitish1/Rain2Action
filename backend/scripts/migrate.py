"""Bring an existing database up to the current schema without touching its data.

    python scripts/migrate.py

Safe to run at every deployment: it only adds missing tables, columns and indexes,
and loads the public road and facility layer when that is missing. (scripts/seed.py, in
contrast, drops everything and rebuilds the demonstration.)
"""

from __future__ import annotations

import sys
from pathlib import Path

from sqlalchemy import inspect, text

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.db import engine, init_db  # noqa: E402

STATEMENTS = [
    "ALTER TABLE users ADD COLUMN IF NOT EXISTS password_changed_at timestamptz",
    "CREATE INDEX IF NOT EXISTS ix_impact_event_area ON impact_reports (event_time, area_id)",
    "CREATE INDEX IF NOT EXISTS ix_audit_action_time ON audit_logs (action, created_at)",
]


def main() -> int:
    before = set(inspect(engine).get_table_names())
    init_db()
    with engine.begin() as conn:
        for s in STATEMENTS:
            conn.execute(text(s))
    from app.db import SessionLocal
    from app.services import infrastructure

    with SessionLocal() as db:
        empty = not db.scalar(text("SELECT EXISTS (SELECT 1 FROM infrastructure_assets)"))
        if empty and db.scalar(text("SELECT EXISTS (SELECT 1 FROM geographic_areas)")):
            print(f"Loaded roads and facilities: {infrastructure.load(db)}")
    added = sorted(set(inspect(engine).get_table_names()) - before)
    print("Schema is up to date." + (f" Added tables: {', '.join(added)}" if added else ""))
    return 0


if __name__ == "__main__":
    sys.exit(main())

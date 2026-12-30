"""Load data/processed/infrastructure.geojson.gz and sector_exposure.json into the database.

    python scripts/load_infrastructure.py

Safe to repeat. Run it once after scripts/migrate.py on a database seeded before this layer existed.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.db import SessionLocal  # noqa: E402
from app.services.infrastructure import load  # noqa: E402

if __name__ == "__main__":
    with SessionLocal() as db:
        print(load(db))

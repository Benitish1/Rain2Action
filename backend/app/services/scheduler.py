"""Background worker inside the API process: message retries, and climate data sync when enabled."""

from __future__ import annotations

import logging
import threading
import time

from ..config import get_settings
from ..db import SessionLocal
from . import climate, delivery

log = logging.getLogger("rain2action.scheduler")
_stop = threading.Event()


def _loop() -> None:
    s = get_settings()
    next_sync = time.monotonic() + 60  # let the API start first
    while not _stop.wait(60):
        delivery.deliver_pending()
        if s.scheduler_enabled and time.monotonic() >= next_sync:
            next_sync = time.monotonic() + s.climate_sync_hours * 3600
            db = SessionLocal()
            try:
                climate.run_locked(db, climate.sync_all)
            except climate.SyncBusy:
                pass  # another process is doing it
            except Exception:
                log.exception("Scheduled climate sync failed")
            finally:
                db.close()


def start() -> None:
    _stop.clear()
    threading.Thread(target=_loop, daemon=True, name="r2a-scheduler").start()


def stop() -> None:
    _stop.set()

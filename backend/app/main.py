import threading
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware

from .api import (
    areas,
    assessments,
    auth,
    climate,
    dashboard,
    data,
    geo,
    models_api,
    notifications,
    rainfall,
    recommendations,
    reports,
    scenarios,
    users,
)
from .config import get_settings
from .services import scheduler

DESCRIPTION = """
Rain2Action AI: weather intelligence and climate-impact decision support for Rwanda.

**Not an official warning service.** Outputs are decision-support estimates for review by
authorised personnel. In demo mode, rainfall, forecasts and impact records are
**simulated** and labelled as such in every response (`data_kind`).
"""

def _warm_caches() -> None:
    """Build the static boundary GeoJSON once at startup so the first map view is fast."""
    import json

    from .db import SessionLocal

    db = SessionLocal()
    try:
        for level, tol in (("sector", 0.0006), ("district", 0.001), ("province", 0.001)):
            areas._GEO_CACHE[(level, tol)] = json.dumps(
                areas._build_geojson(db, level, tol), default=float, separators=(",", ":")).encode()
    except Exception:  # database not ready yet: built lazily on first request instead
        pass
    finally:
        db.close()


@asynccontextmanager
async def lifespan(_: FastAPI):
    get_settings().check_production()
    threading.Thread(target=_warm_caches, daemon=True).start()
    scheduler.start()
    yield
    scheduler.stop()


app = FastAPI(title="Rain2Action AI API", version="0.2.0", description=DESCRIPTION,
              docs_url="/api/docs", openapi_url="/api/openapi.json", lifespan=lifespan)

app.add_middleware(GZipMiddleware, minimum_size=2000)
app.add_middleware(
    CORSMiddleware,
    allow_origins=get_settings().cors_origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.middleware("http")
async def security_headers(request: Request, call_next):
    res = await call_next(request)
    res.headers.setdefault("X-Content-Type-Options", "nosniff")
    res.headers.setdefault("X-Frame-Options", "DENY")
    res.headers.setdefault("Referrer-Policy", "same-origin")
    if request.url.path.startswith("/api/") and "cache-control" not in res.headers:
        res.headers["Cache-Control"] = "no-store"  # answers depend on who is signed in
    return res


for r in (auth, users, areas, dashboard, rainfall, assessments, recommendations, notifications, data, models_api,
          climate, geo, reports, scenarios):
    app.include_router(r.router, prefix="/api")
app.include_router(notifications.webhooks, prefix="/api")


@app.get("/api/health")
def health():
    s = get_settings()
    return {"status": "ok", "demo_mode": s.demo_mode, "reference_date": s.reference_date,
            "public_reporting": s.public_reporting}

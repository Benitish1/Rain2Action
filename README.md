# Rain2Action AI

**Weather intelligence and climate-impact decision support for Rwanda.**

**Live demo:** https://rain2action-ai.vercel.app (frontend). Sign-in works only once the API is running on Render; see [Deployment](#deployment-vercel--render--postgres).

Rain2Action AI turns rainfall observations and forecasts into sector-level estimates of the likelihood of significant impacts from heavy rain: flooding, landslides and infrastructure damage. It explains each estimate, compares it with history, and drafts preparedness actions for authorised staff to review.

> **Status: prototype for discussion with Meteo Rwanda and MINEMA.**
> It is **not an official warning service**. In this build, **rainfall, forecasts and impact records are simulated**. Boundaries, terrain, population and facility locations are real public datasets. Every screen, API response and model record labels which is which (`data_kind`: `simulated`, `observed`, `forecast`, `reference`). Risk cut-offs, rainfall thresholds and recommendation rules are **placeholders** that the responsible institutions must set and approve.

---

## Contents

1. [What it does](#what-it-does)
2. [Quick start (local development)](#quick-start-local-development)
3. [Quick start (Docker)](#quick-start-docker)
4. [Deployment (Vercel + Render + Postgres)](#deployment-vercel--render--postgres)
5. [Demo accounts and walkthrough](#demo-accounts-and-walkthrough)
6. [Architecture](#architecture)
7. [Data sources and licences](#data-sources-and-licences)
8. [The impact model](#the-impact-model)
9. [Moving from demo to real data](#moving-from-demo-to-real-data)
10. [Testing](#testing)
11. [Limitations](#limitations)
12. [Project layout](#project-layout)

---

## What it does

| Area | What is implemented |
|---|---|
| **Risk assessment** (FR-019 to FR-026) | For each of Rwanda's 416 sectors: the likelihood of at least one significant rainfall impact in the 72 hours after the issue date. It is shown as a category (Low, Moderate, High, Very High), and as **Insufficient Data** when inputs are missing, never as a silent Low. Each assessment includes confidence, a forecast-uncertainty range, and a per-input explanation. |
| **Interactive map** (FR-010 to FR-013) | Sector, district and province views, filters, and hatched Insufficient Data areas. Clicking a sector opens its assessment. |
| **Rainfall analysis** (FR-014 to FR-018) | Area-weighted series, accumulations over a chosen period, comparison with the same calendar window in every past year (percentile, rank, anomaly), and configurable thresholds. Only a meteorologist can approve thresholds. |
| **Recommendations** (FR-027 to FR-030) | Drawn from a rules table (`backend/app/rules/recommendation_rules.yaml`). Each recommendation cites the rule and the evidence that triggered it, and stays *pending* until a person approves, edits or rejects it. |
| **Notifications** (FR-031 to FR-033) | In-app digests to the relevant roles. District authorities receive only notifications about their own district. |
| **Historical validation** (FR-036, FR-041) | Daily hits, misses and false alarms for past assessments, plus a map comparing any past issue date with what was later reported. |
| **Model performance** (FR-040 to FR-043) | Versioned models, chronological train, validation and test splits, a spatial hold-out, calibration, performance at each threshold and by region, candidate comparison, and a check that every input pushes risk in the physically expected direction. Analysts can retrain and activate a model from the UI. |
| **Data management** (FR-005 to FR-009) | A dataset registry with source and licence, and imports for station observations, area rainfall, forecasts, impact reports (CSV, JSON, GeoJSON) and rainfall grids (NetCDF, GeoTIFF). Every import produces a row-level validation report. Failed imports stay on record. |
| **Usability** | Light and dark themes (saved per browser; printing always uses light). Quick search with **Ctrl+K** or **/** to jump to any sector, district or page. A printable situation briefing (or save as PDF) and CSV export of the sectors needing attention; both carry the simulated-data label and the not-an-official-warning note. Installable as a web app. |
| **Access control and audit** (NFR-011 to NFR-016) | Six roles (admin, meteorologist, disaster officer, district authority, researcher, viewer), JWT sign-in, bcrypt passwords, and an audit log of sign-ins, runs, reviews, imports and model changes. |

## Quick start (local development)

**Requirements:** Docker (for PostgreSQL + PostGIS), Python 3.12, and Node 22 or newer.

```bash
# 1. Database (PostGIS on port 5433)
docker compose up -d db

# 2. Backend
cd backend
python -m venv .venv
.venv/Scripts/activate            # Windows (Git Bash);  on Linux/macOS: source .venv/bin/activate
pip install -r requirements.txt
python scripts/seed.py            # builds the full demo database: about 20 minutes, see below
uvicorn app.main:app --port 8000  # API docs at http://localhost:8000/api/docs

# 3. Frontend (second terminal)
cd frontend
npm install
npm run dev                       # http://localhost:5173 (proxies /api to port 8000)
```

`seed.py` drops all tables and rebuilds them. The steps are:

1. Load the real geography and exposure layer from `backend/data/processed/areas.geojson`, which is committed, so no downloads are needed.
2. Simulate 13 years of daily sector rainfall, 72-hour forecasts and impact reports, about 2 million rows each for rainfall and forecasts.
3. Create the placeholder thresholds and demo users.
4. Train and select the model.
5. Run 60 days of backtest assessments and today's operational assessment.

Use `--no-backtest` for a faster build without validation history.

The demo is pinned to **8 December 2026** (`R2A_REFERENCE_DATE`) so that the scenario below is reproducible.

### Configuration

Settings come from environment variables with the `R2A_` prefix, or from `backend/.env`:

| Variable | Default | Notes |
|---|---|---|
| `R2A_DATABASE_URL` | `postgresql+psycopg://rain2action:rain2action@localhost:5433/rain2action` | |
| `R2A_JWT_SECRET` | development value | **Set a long random value outside local development.** |
| `R2A_DEMO_MODE` | `true` | Shows the demonstration banner and the demo-account buttons on the sign-in page, and caps confidence at Medium. |
| `R2A_REFERENCE_DATE` | `2026-12-08` | The platform's "today" in demo mode. |
| `R2A_STALE_AFTER_HOURS` | `36` | Assessments older than this are flagged as stale (NFR-007). |
| `R2A_CORS_ORIGINS` | `["http://localhost:5173", ...]` | |

## Quick start (Docker)

```bash
docker compose up -d db
docker compose --profile full run --rm api python scripts/seed.py   # once; about 20 minutes
docker compose --profile full up -d --build
```

Open http://localhost:8080. Nginx serves the built frontend and proxies `/api` to the API container. Trained models are written to `backend/model_store/`, which is mounted into the container.

## Deployment (Vercel + Render + Postgres)

| Part | Host | Config |
|---|---|---|
| Frontend | Vercel, https://rain2action-ai.vercel.app | `frontend/vercel.json`. Vercel forwards `/api/*` to the Render service, so the browser sees a single origin. |
| API | Render (Docker web service) | `render.yaml` (Blueprint), built from `backend/Dockerfile` |
| Database | Any Postgres with PostGIS: Neon, Render Postgres or Supabase | Set `R2A_DATABASE_URL` on Render |

**Steps:**

1. **Push this repository to GitHub.**
2. **Create the database.** For example, create a Neon project and copy its connection string. Change the scheme to `postgresql+psycopg://` and keep `?sslmode=require`.
3. **Seed it from your machine.** Run `R2A_DATABASE_URL=<that url> python scripts/seed.py` inside `backend/`. This takes about 20 minutes, plus upload time. The trained model is stored in the database, so the API container needs no disk.
4. **Create the API on Render.** Choose *New → Blueprint*, select the repository, and paste the same `R2A_DATABASE_URL` when asked. Render generates `R2A_JWT_SECRET`.
5. **Check the service URL.** If Render names it anything other than `rain2action-api.onrender.com`, update the `/api` rewrite in `frontend/vercel.json` and redeploy the frontend: run `vercel deploy --prod` inside `frontend/`.

> **Always deploy the frontend from `frontend/`.** Run from the repository root, Vercel finds no `package.json` and the build fails (`npm run build exited with 254`).

**Sizing (the full demo data):**

- **Database size.** The database is about 1.1 GB: 13 years of daily rainfall and forecasts for 416 sectors. That is larger than the Neon free tier (0.5 GB) and Render's free Postgres (1 GB). On a free tier, seed a shorter simulated history with `python scripts/seed.py --start-year 2024` (about 3 years). The model then trains on 2024, validates on 2025 and tests on 2026.
- **API memory.** Viewing pages fits in 512 MB. **Running an assessment or retraining** loads the whole rainfall history into memory and needs about 2 GB (Render *Standard*). On a 512 MB instance, use the precomputed demo runs and avoid the *Run assessment* button.
- **Free-tier sleep.** Render's free instances sleep when idle. The first request afterwards can take about a minute, and Vercel may time out while it waits, so reload the page once.

## Demo accounts and walkthrough

Every demo account uses the password **`Rain2Action!demo`**. In demo mode, the sign-in page also has one-click buttons.

| Account | Role | Sees |
|---|---|---|
| `admin@rain2action.demo` | Administrator | Everything, including users and the audit log |
| `meteorologist@rain2action.demo` | Meteorologist | Runs assessments, approves thresholds, reviews recommendations, imports data |
| `officer@rain2action.demo` | Disaster management officer | Runs assessments, reviews recommendations |
| `rubavu@rain2action.demo` | District authority (Rubavu) | National picture, plus details and notifications for Rubavu only |
| `analyst@rain2action.demo` | Researcher / data analyst | Analysis, data management, model training |
| `viewer@rain2action.demo` | General viewer | Risk categories only, without detailed explanations |

**The simulated scenario for 8 December 2026:**

- **North-west wet spell.** About 200 mm fell over the past week in Rutsiro, Rubavu, Nyabihu and Musanze, with heavy rain forecast for 9 to 11 December. Steep, wet sectors such as Nyabirasi come out Very High.
- **A weaker system in the south-west**, giving Moderate and High sectors.
- **A rain-gauge outage in Nyamasheke**, with no observations for the last 9 days. Its 15 sectors are shown as Insufficient Data, so the outage is visible on the map instead of hiding as Low risk.

**A five-minute tour:**

1. **Dashboard.** Category counts, the data-quality warning for Nyamasheke, and the locations needing attention.
2. **Risk map.** Filter by province or category, then click a Very High sector.
3. **Assessment detail.** Why the estimate is high (the contribution of each input), the forecast range, exposure, thresholds, draft actions to approve or reject, and the sector's history.
4. **Historical validation.** Pick a past date and compare what was assessed with what was later reported.
5. **Model performance.** Test-period metrics, calibration, and the candidate comparison.
6. **Data management.** Download `station_observations.csv` from *Sample files*, register a dataset, and import the file. The validation report lists the deliberate errors planted in it.
7. Sign in as `rubavu@` or `viewer@` to see how access changes.

## Architecture

```
React + TypeScript (Vite)          FastAPI (Python 3.12)                    PostgreSQL 16 + PostGIS 3.4
  ├─ Leaflet map, Plotly charts  ─▶  ├─ api/        REST endpoints, RBAC  ─▶  geography, rainfall, forecasts,
  ├─ TanStack Query                  ├─ services/   ingestion, features,      assessments, recommendations,
  └─ role-aware navigation           │              model, assessment,        notifications, audit log
                                     │              recommendations
                                     ├─ rules/      YAML: categories, data-quality rules,
                                     │              recommendation rules (placeholders)
                                     └─ model_store/ versioned model artifacts (joblib)
```

**How an assessment is produced:**

1. For each sector, load the 72-hour forecast, the observed rainfall for 7 and 30 days, and terrain and population exposure.
2. Apply the data-quality rules. A sector with too few recent observations, no forecast, or no terrain data becomes **Insufficient Data**.
3. Run the active model to get a likelihood, then rerun it with the forecast scaled by ×0.7 and ×1.4 to give a range.
4. Map the likelihood to a category using the placeholder cut-offs in `rules/risk_config.yaml`.
5. Build the explanation (per-input contributions), the confidence level, and the text describing potential impact.
6. Generate draft recommendations from the rules table and notify the relevant roles.

The interactive API documentation is at `/api/docs`.

## Data sources and licences

| Layer | Source | Licence | Status |
|---|---|---|---|
| Province, district and sector boundaries (5 / 30 / 416) | [geoBoundaries](https://www.geoboundaries.org) gbOpen, RWA ADM1 to ADM3 | CC BY 4.0 | **Real** |
| Elevation, slope, steep-terrain share | [Copernicus GLO-90 DEM](https://registry.opendata.aws/copernicus-dem/) | Copernicus DEM licence (free, attribution required) | **Real** |
| Population (12.9 million total) | [WorldPop](https://www.worldpop.org) 2020, 100 m, UN-adjusted | CC BY 4.0 | **Real** |
| Health facilities (868) and schools (548) | OpenStreetMap via Overpass | ODbL | **Real**, completeness varies |
| Main roads | OpenStreetMap | ODbL | Not loaded: the Overpass download timed out, so the field shows "not available" |
| Daily rainfall, 72-hour forecasts, impact reports | Generated by `app/services/simulation.py` | n/a | **Simulated** |
| Basemap | OpenStreetMap tiles | ODbL | Real |

To rebuild the geography layer from source:

```bash
cd backend
python scripts/download_public_data.py   # about 40 MB into data/raw/; OSM is optional (--skip-osm)
python scripts/prepare_geodata.py        # writes data/processed/areas.geojson
```

The simulation produces bimodal rainy seasons (March to May and September to December) and spatially correlated rain, with more rain over the western highlands. Simulated impacts depend on rain over several days, slope and population. The simulation is calibrated only to look plausible. **It is not a climatology of Rwanda**, and no figure derived from it should be quoted as fact.

## The impact model

- **Target:** whether at least one significant impact is reported in a sector during the 72 hours after the issue date.
- **Inputs:** 72-hour forecast rainfall and its percentile against the local climatology for that time of year, observed rainfall over 7 and 30 days, elevation, mean slope, steep-terrain share, and log population density. Land cover and drainage are listed as *not yet available*.
- **Candidates:** logistic regression (the baseline) and XGBoost with monotone constraints. Selection uses validation PR-AUC, considering only candidates in which every input pushes risk in its physically expected direction.
- **Splits:** chronological. Train runs to 2021, validation covers 2022 to 2023, and test runs from 2024. A Western Province spatial hold-out is reported separately.
- **Current result (simulated data):**
  - Test ROC-AUC 0.96 and PR-AUC 0.39, against a 0.74% base rate.
  - High or above catches 58% of impact windows; about 69% of High-or-above flags are false alarms.
  - **These numbers show that the pipeline works end to end. They say nothing about skill on real events.**

## Moving from demo to real data

1. **Rainfall observations.** Import station data or gridded products (for example CHIRPS, or Meteo Rwanda's ENACTS) through *Data management*. Grids are averaged per sector automatically.
2. **Forecasts.** Import 72-hour sector forecasts from Meteo Rwanda's operational models (CSV format, see `data/samples/forecasts_72h.csv`).
3. **Impact records.** Import MINEMA's historical disaster records as GeoJSON points or with sector codes. These become the training labels.
4. **Retrain.** Use *Model performance* → *Retrain as candidate*, review the metrics, then activate.
5. **Approve the operating rules.** Meteo Rwanda and MINEMA set and approve the category cut-offs (`rules/risk_config.yaml`), rainfall thresholds (in the UI) and recommendation rules (`rules/recommendation_rules.yaml`).
6. **Turn off demo mode** with `R2A_DEMO_MODE=false`, and set a real `R2A_JWT_SECRET`.

## Testing

```bash
cd backend
pytest                 # unit tests, plus API tests when the seeded demo database is reachable
```

- **Unit tests** (18) cover rainfall accumulation and historical comparison, feature helpers, categorisation (missing data is never Low), model evaluation, recommendation rules, passwords and tokens, import validation, and the simulation's reproducibility.
- **API tests** (11) cover sign-in, role restrictions, district scoping, dashboard and assessment payloads, recommendation review and audit, threshold approval, and successful and failed imports. They clean up after themselves.

## Limitations

- Rainfall, forecasts and impacts are simulated, so the model's measured skill is not evidence of real-world performance.
- Impact labels depend on reporting: unreported events count as "no impact".
- Averages at sector level hide very local hazards, such as a single steep slope or a blocked culvert.
- GLO-90 is a surface model that includes trees and buildings, so slopes are approximate.
- OpenStreetMap facility coverage is incomplete in places, and road data is not loaded.
- Notifications are in-app only. SMS and email delivery are not implemented.
- The prototype runs as a single API process, with no background job queue: retraining runs in a thread.

## Project layout

```
backend/
  app/
    api/            REST endpoints (auth, areas, rainfall, assessments, recommendations, ...)
    services/       simulation, features, risk_model, assessment, recommendations, rainfall, ingestion
    rules/          risk_config.yaml, recommendation_rules.yaml  (placeholders pending approval)
    models.py       SQLAlchemy / GeoAlchemy2 schema
    security.py     roles, permissions, JWT, audit
  scripts/          download_public_data.py, prepare_geodata.py, seed.py
  data/processed/   real geography + exposure layer (committed)
  data/samples/     example import files, including deliberate errors
  tests/
frontend/
  src/pages/        Dashboard, RiskMapPage, AssessmentDetail, RainfallAnalysis, History,
                    Recommendations, Notifications, DataManagement, ModelPerformance, Users
  src/components/   Layout, RiskMap, Chart, shared UI
docker-compose.yml  db (always); api + web with --profile full
```

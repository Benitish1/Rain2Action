"""Database entities (SRS section 8), on PostgreSQL + PostGIS.

Every record that holds weather or impact information carries a ``data_kind``
(observed / forecast / simulated / reported / derived / reference) so that the
distinction required by SRS 5.4(7) survives every step of the pipeline.
"""

from datetime import date, datetime, timezone

from geoalchemy2 import Geometry
from sqlalchemy import (
    Boolean,
    Date,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    LargeBinary,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from .db import Base


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


# --------------------------------------------------------------------------- users


class User(Base):
    __tablename__ = "users"

    user_id: Mapped[int] = mapped_column(Integer, primary_key=True)
    full_name: Mapped[str] = mapped_column(String(200))
    email: Mapped[str] = mapped_column(String(254), unique=True, index=True)
    password_hash: Mapped[str] = mapped_column(String(200))
    role: Mapped[str] = mapped_column(String(40))
    account_status: Mapped[str] = mapped_column(String(20), default="active")
    # A district authority only sees its own district (and the sectors in it).
    area_id: Mapped[int | None] = mapped_column(ForeignKey("geographic_areas.area_id"), nullable=True)
    organization: Mapped[str | None] = mapped_column(String(200), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    last_login_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # Tokens issued before this moment are refused, so a password change signs out every session.
    password_changed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    area: Mapped["GeographicArea | None"] = relationship()


class AuditLog(Base):
    __tablename__ = "audit_logs"

    log_id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int | None] = mapped_column(ForeignKey("users.user_id"), nullable=True)
    action: Mapped[str] = mapped_column(String(80))
    entity: Mapped[str | None] = mapped_column(String(80), nullable=True)
    entity_id: Mapped[str | None] = mapped_column(String(80), nullable=True)
    details: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, index=True)


# ------------------------------------------------------------------ data provenance


class Dataset(Base):
    """Registry of every imported dataset (SRS 5.4)."""

    __tablename__ = "datasets"

    dataset_id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(200), unique=True)
    category: Mapped[str] = mapped_column(String(40))  # rainfall, forecast, boundaries, terrain, population, infrastructure, impacts
    data_kind: Mapped[str] = mapped_column(String(20))  # observed, forecast, simulated, reported, derived, reference
    source: Mapped[str] = mapped_column(String(300))
    source_url: Mapped[str | None] = mapped_column(String(500), nullable=True)
    license: Mapped[str | None] = mapped_column(String(200), nullable=True)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    spatial_coverage: Mapped[str | None] = mapped_column(String(200), nullable=True)
    spatial_resolution: Mapped[str | None] = mapped_column(String(200), nullable=True)
    temporal_coverage_start: Mapped[date | None] = mapped_column(Date, nullable=True)
    temporal_coverage_end: Mapped[date | None] = mapped_column(Date, nullable=True)
    temporal_resolution: Mapped[str | None] = mapped_column(String(100), nullable=True)
    collected_at: Mapped[date | None] = mapped_column(Date, nullable=True)
    suitable_for_training: Mapped[bool] = mapped_column(Boolean, default=False)
    training_notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class DataImport(Base):
    """One import attempt, successful or not (NFR-004, NFR-005)."""

    __tablename__ = "data_imports"

    import_id: Mapped[int] = mapped_column(Integer, primary_key=True)
    dataset_id: Mapped[int | None] = mapped_column(ForeignKey("datasets.dataset_id"), nullable=True)
    import_type: Mapped[str] = mapped_column(String(40))
    filename: Mapped[str] = mapped_column(String(300))
    file_format: Mapped[str] = mapped_column(String(20))
    status: Mapped[str] = mapped_column(String(20))  # success, partial, failed
    rows_total: Mapped[int] = mapped_column(Integer, default=0)
    rows_accepted: Mapped[int] = mapped_column(Integer, default=0)
    rows_rejected: Mapped[int] = mapped_column(Integer, default=0)
    issue_counts: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
    issues: Mapped[list | None] = mapped_column(JSONB, nullable=True)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    imported_by: Mapped[int | None] = mapped_column(ForeignKey("users.user_id"), nullable=True)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    dataset: Mapped[Dataset | None] = relationship()


# ------------------------------------------------------------------------ geography


class GeographicArea(Base):
    __tablename__ = "geographic_areas"

    area_id: Mapped[int] = mapped_column(Integer, primary_key=True)
    code: Mapped[str] = mapped_column(String(60), unique=True)
    area_name: Mapped[str] = mapped_column(String(120), index=True)
    administrative_level: Mapped[str] = mapped_column(String(20), index=True)  # province, district, sector
    parent_area_id: Mapped[int | None] = mapped_column(ForeignKey("geographic_areas.area_id"), nullable=True, index=True)
    geometry = mapped_column(Geometry("MULTIPOLYGON", srid=4326))
    centroid = mapped_column(Geometry("POINT", srid=4326))
    dataset_id: Mapped[int | None] = mapped_column(ForeignKey("datasets.dataset_id"), nullable=True)

    parent: Mapped["GeographicArea | None"] = relationship(remote_side=[area_id])
    exposure: Mapped["ExposureFeature | None"] = relationship(back_populates="area", uselist=False)


class ExposureFeature(Base):
    __tablename__ = "exposure_features"

    feature_id: Mapped[int] = mapped_column(Integer, primary_key=True)
    area_id: Mapped[int] = mapped_column(ForeignKey("geographic_areas.area_id"), unique=True)
    area_km2: Mapped[float | None] = mapped_column(Float, nullable=True)
    elevation: Mapped[float | None] = mapped_column(Float, nullable=True)  # metres, zonal mean
    elevation_range: Mapped[float | None] = mapped_column(Float, nullable=True)
    slope: Mapped[float | None] = mapped_column(Float, nullable=True)  # degrees, zonal mean
    steep_area_fraction: Mapped[float | None] = mapped_column(Float, nullable=True)  # share of area with slope >= 15 deg
    land_cover: Mapped[str | None] = mapped_column(String(80), nullable=True)
    drainage_information: Mapped[str | None] = mapped_column(Text, nullable=True)
    population_estimate: Mapped[float | None] = mapped_column(Float, nullable=True)
    population_density: Mapped[float | None] = mapped_column(Float, nullable=True)  # people per km2
    health_facilities: Mapped[int | None] = mapped_column(Integer, nullable=True)
    schools: Mapped[int | None] = mapped_column(Integer, nullable=True)
    main_roads_km: Mapped[float | None] = mapped_column(Float, nullable=True)
    infrastructure_information: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
    sources: Mapped[dict | None] = mapped_column(JSONB, nullable=True)  # field -> dataset name
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    area: Mapped[GeographicArea] = relationship(back_populates="exposure")


# -------------------------------------------------------------------------- weather


class WeatherStation(Base):
    __tablename__ = "weather_stations"

    station_id: Mapped[int] = mapped_column(Integer, primary_key=True)
    code: Mapped[str] = mapped_column(String(60), unique=True)
    name: Mapped[str] = mapped_column(String(200))
    location = mapped_column(Geometry("POINT", srid=4326))
    elevation: Mapped[float | None] = mapped_column(Float, nullable=True)
    area_id: Mapped[int | None] = mapped_column(ForeignKey("geographic_areas.area_id"), nullable=True)
    data_kind: Mapped[str] = mapped_column(String(20), default="observed")
    dataset_id: Mapped[int | None] = mapped_column(ForeignKey("datasets.dataset_id"), nullable=True)


class WeatherObservation(Base):
    __tablename__ = "weather_observations"
    __table_args__ = (UniqueConstraint("station_id", "observation_time", name="uq_obs_station_time"),)

    observation_id: Mapped[int] = mapped_column(Integer, primary_key=True)
    station_id: Mapped[int] = mapped_column(ForeignKey("weather_stations.station_id"), index=True)
    location = mapped_column(Geometry("POINT", srid=4326))
    observation_time: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    rainfall_amount: Mapped[float | None] = mapped_column(Float, nullable=True)
    temperature: Mapped[float | None] = mapped_column(Float, nullable=True)
    humidity: Mapped[float | None] = mapped_column(Float, nullable=True)
    data_source: Mapped[str] = mapped_column(String(200))
    data_kind: Mapped[str] = mapped_column(String(20), default="observed")
    quality_status: Mapped[str] = mapped_column(String(20), default="valid")  # valid, suspect
    quality_flags: Mapped[list | None] = mapped_column(JSONB, nullable=True)
    dataset_id: Mapped[int | None] = mapped_column(ForeignKey("datasets.dataset_id"), nullable=True)
    import_id: Mapped[int | None] = mapped_column(ForeignKey("data_imports.import_id"), nullable=True)


class AreaRainfallDaily(Base):
    """Daily areal rainfall per administrative area (from gridded products such as
    CHIRPS, from station aggregation, or simulated in demo mode)."""

    __tablename__ = "area_rainfall_daily"
    __table_args__ = (Index("ix_area_rainfall_dataset", "dataset_id"),)

    area_id: Mapped[int] = mapped_column(ForeignKey("geographic_areas.area_id"), primary_key=True)
    date: Mapped[date] = mapped_column(Date, primary_key=True, index=True)
    rainfall_mm: Mapped[float | None] = mapped_column(Float, nullable=True)
    data_kind: Mapped[str] = mapped_column(String(20))
    source: Mapped[str] = mapped_column(String(200))
    quality_status: Mapped[str] = mapped_column(String(20), default="valid")
    dataset_id: Mapped[int | None] = mapped_column(ForeignKey("datasets.dataset_id"), nullable=True)
    import_id: Mapped[int | None] = mapped_column(ForeignKey("data_imports.import_id"), nullable=True)


class WeatherForecast(Base):
    __tablename__ = "weather_forecasts"
    __table_args__ = (
        UniqueConstraint("area_id", "issue_time", "valid_start", "valid_end", "forecast_source", name="uq_forecast"),
        Index("ix_forecast_area_issue", "area_id", "issue_time"),
        Index("ix_forecast_issue_time", "issue_time"),
        Index("ix_forecast_dataset", "dataset_id"),
    )

    forecast_id: Mapped[int] = mapped_column(Integer, primary_key=True)
    area_id: Mapped[int | None] = mapped_column(ForeignKey("geographic_areas.area_id"), nullable=True)
    location = mapped_column(Geometry("POINT", srid=4326), nullable=True)
    issue_time: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    valid_start: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    valid_end: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    forecast_horizon: Mapped[int] = mapped_column(Integer)  # hours covered by the accumulation
    rainfall_estimate: Mapped[float | None] = mapped_column(Float, nullable=True)
    forecast_source: Mapped[str] = mapped_column(String(200))
    data_kind: Mapped[str] = mapped_column(String(20), default="forecast")
    dataset_id: Mapped[int | None] = mapped_column(ForeignKey("datasets.dataset_id"), nullable=True)
    import_id: Mapped[int | None] = mapped_column(ForeignKey("data_imports.import_id"), nullable=True)


class RainfallThreshold(Base):
    """Configurable thresholds (FR-018). Only meteorological personnel may approve them;
    unapproved thresholds are always shown as placeholders."""

    __tablename__ = "rainfall_thresholds"

    threshold_id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(120))
    accumulation_hours: Mapped[int] = mapped_column(Integer)
    threshold_mm: Mapped[float] = mapped_column(Float)
    level: Mapped[str] = mapped_column(String(30))  # advisory, watch, warning-criteria
    approval_status: Mapped[str] = mapped_column(String(20), default="placeholder")  # placeholder, approved, retired
    approved_by: Mapped[int | None] = mapped_column(ForeignKey("users.user_id"), nullable=True)
    approved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


# ---------------------------------------------------------------------- assessments


class ModelVersion(Base):
    __tablename__ = "model_versions"

    model_id: Mapped[int] = mapped_column(Integer, primary_key=True)
    model_name: Mapped[str] = mapped_column(String(120))
    version: Mapped[str] = mapped_column(String(40))
    algorithm: Mapped[str] = mapped_column(String(80))
    target_definition: Mapped[str] = mapped_column(Text)
    features: Mapped[list] = mapped_column(JSONB)
    training_dataset: Mapped[dict] = mapped_column(JSONB)
    evaluation_metrics: Mapped[dict] = mapped_column(JSONB)
    deployment_status: Mapped[str] = mapped_column(String(20), default="candidate")  # active, candidate, archived
    artifact_path: Mapped[str] = mapped_column(String(400))
    # Copy of the artifact, so hosts without a persistent disk can restore the model file.
    artifact_blob: Mapped[bytes | None] = mapped_column(LargeBinary, nullable=True, deferred=True)
    trained_on_simulated_data: Mapped[bool] = mapped_column(Boolean, default=True)
    known_limitations: Mapped[list | None] = mapped_column(JSONB, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class AssessmentRun(Base):
    __tablename__ = "assessment_runs"

    run_id: Mapped[int] = mapped_column(Integer, primary_key=True)
    issue_date: Mapped[date] = mapped_column(Date, index=True)
    valid_from: Mapped[date] = mapped_column(Date)
    valid_to: Mapped[date] = mapped_column(Date)
    mode: Mapped[str] = mapped_column(String(20), default="operational")  # operational, backtest
    model_id: Mapped[int | None] = mapped_column(ForeignKey("model_versions.model_id"), nullable=True)
    status: Mapped[str] = mapped_column(String(20), default="running")  # running, completed, failed
    n_areas: Mapped[int] = mapped_column(Integer, default=0)
    category_counts: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
    data_kind: Mapped[str] = mapped_column(String(20), default="simulated")
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    triggered_by: Mapped[int | None] = mapped_column(ForeignKey("users.user_id"), nullable=True)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    model: Mapped[ModelVersion | None] = relationship()


class RiskAssessment(Base):
    __tablename__ = "risk_assessments"
    __table_args__ = (
        Index("ix_assessment_area_time", "area_id", "assessment_time"),
        # covering index: verification queries read only these columns
        Index("ix_assessment_run_area_cat", "run_id", "area_id", postgresql_include=["risk_category"]),
    )

    assessment_id: Mapped[int] = mapped_column(Integer, primary_key=True)
    run_id: Mapped[int] = mapped_column(ForeignKey("assessment_runs.run_id", ondelete="CASCADE"), index=True)
    area_id: Mapped[int] = mapped_column(ForeignKey("geographic_areas.area_id"))
    assessment_time: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    valid_from: Mapped[date] = mapped_column(Date)
    valid_to: Mapped[date] = mapped_column(Date)
    risk_score: Mapped[float | None] = mapped_column(Float, nullable=True)
    risk_category: Mapped[str] = mapped_column(String(30), index=True)
    confidence_level: Mapped[str | None] = mapped_column(String(20), nullable=True)
    confidence_information: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
    contributing_factors: Mapped[list | None] = mapped_column(JSONB, nullable=True)
    feature_values: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
    impact_summary: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
    model_version: Mapped[str | None] = mapped_column(String(80), nullable=True)
    data_quality_status: Mapped[str] = mapped_column(String(20))  # complete, partial, insufficient
    data_kind: Mapped[str] = mapped_column(String(20), default="simulated")

    area: Mapped[GeographicArea] = relationship()
    run: Mapped[AssessmentRun] = relationship()
    recommendations: Mapped[list["Recommendation"]] = relationship(back_populates="assessment", cascade="all, delete-orphan")


class Recommendation(Base):
    __tablename__ = "recommendations"

    recommendation_id: Mapped[int] = mapped_column(Integer, primary_key=True)
    assessment_id: Mapped[int] = mapped_column(ForeignKey("risk_assessments.assessment_id", ondelete="CASCADE"), index=True)
    rule_id: Mapped[str] = mapped_column(String(60))
    recommendation_text: Mapped[str] = mapped_column(Text)
    generated_text: Mapped[str] = mapped_column(Text)
    rationale: Mapped[str] = mapped_column(Text)
    recommendation_category: Mapped[str] = mapped_column(String(60))
    priority: Mapped[int] = mapped_column(Integer, default=2)
    rule_approval_status: Mapped[str] = mapped_column(String(30))
    review_status: Mapped[str] = mapped_column(String(20), default="pending", index=True)  # pending, approved, rejected
    reviewed_by: Mapped[int | None] = mapped_column(ForeignKey("users.user_id"), nullable=True)
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    review_note: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    assessment: Mapped[RiskAssessment] = relationship(back_populates="recommendations")
    reviewer: Mapped[User | None] = relationship()


class ImpactReport(Base):
    __tablename__ = "impact_reports"

    report_id: Mapped[int] = mapped_column(Integer, primary_key=True)
    area_id: Mapped[int | None] = mapped_column(ForeignKey("geographic_areas.area_id"), nullable=True, index=True)
    event_time: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    impact_category: Mapped[str] = mapped_column(String(60))  # flooding, landslide, infrastructure_damage, ...
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    severity: Mapped[str | None] = mapped_column(String(20), nullable=True)
    verification_status: Mapped[str] = mapped_column(String(20))  # verified, unverified, simulated
    data_source: Mapped[str] = mapped_column(String(200))
    data_kind: Mapped[str] = mapped_column(String(20), default="reported")
    location = mapped_column(Geometry("POINT", srid=4326), nullable=True)
    dataset_id: Mapped[int | None] = mapped_column(ForeignKey("datasets.dataset_id"), nullable=True)
    import_id: Mapped[int | None] = mapped_column(ForeignKey("data_imports.import_id"), nullable=True)

    area: Mapped[GeographicArea | None] = relationship()


class Notification(Base):
    __tablename__ = "notifications"

    notification_id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.user_id"), index=True)
    assessment_id: Mapped[int | None] = mapped_column(ForeignKey("risk_assessments.assessment_id", ondelete="CASCADE"), nullable=True)
    run_id: Mapped[int | None] = mapped_column(ForeignKey("assessment_runs.run_id", ondelete="CASCADE"), nullable=True)
    title: Mapped[str] = mapped_column(String(200))
    notification_message: Mapped[str] = mapped_column(Text)
    priority: Mapped[str] = mapped_column(String(20), default="high")
    status: Mapped[str] = mapped_column(String(20), default="pending", index=True)  # pending, reviewed, resolved
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    status_changed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    assessment: Mapped[RiskAssessment | None] = relationship()


# --------------------------------------------------------------- real climate products (Phase 1)


class RainfallProduct(Base):
    """Daily sector rainfall from each real source, kept side by side.

    ``area_rainfall_daily`` is the single operational series used by assessments; this table keeps every
    product separately, so real data can be compared with it and never mixes silently with simulated rainfall.
    """

    __tablename__ = "rainfall_products"

    product: Mapped[str] = mapped_column(String(40), primary_key=True)  # chirps_v3, meteo_rwanda
    area_id: Mapped[int] = mapped_column(ForeignKey("geographic_areas.area_id"), primary_key=True)
    date: Mapped[date] = mapped_column(Date, primary_key=True)
    rainfall_mm: Mapped[float] = mapped_column(Float)
    stage: Mapped[str] = mapped_column(String(20))  # final, preliminary
    quality_status: Mapped[str] = mapped_column(String(20), default="valid")
    dataset_id: Mapped[int | None] = mapped_column(ForeignKey("datasets.dataset_id"), nullable=True)
    import_id: Mapped[int | None] = mapped_column(ForeignKey("data_imports.import_id"), nullable=True)


class DataSource(Base):
    """State of one automated source: drives freshness monitoring."""

    __tablename__ = "data_sources"

    source_key: Mapped[str] = mapped_column(String(40), primary_key=True)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    last_attempt_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_success_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    consecutive_failures: Mapped[int] = mapped_column(Integer, default=0)


# ------------------------------------------------------------------- infrastructure (Phase 2)


class InfrastructureAsset(Base):
    """Roads, rivers and facilities split by sector, with the terrain they stand on."""

    __tablename__ = "infrastructure_assets"
    __table_args__ = (Index("ix_asset_area_kind", "area_id", "kind"),)

    asset_id: Mapped[int] = mapped_column(Integer, primary_key=True)
    area_id: Mapped[int] = mapped_column(ForeignKey("geographic_areas.area_id"))
    kind: Mapped[str] = mapped_column(String(20))  # road, health, school
    asset_class: Mapped[str | None] = mapped_column(String(40), nullable=True)
    name: Mapped[str | None] = mapped_column(String(200), nullable=True)
    length_km: Mapped[float | None] = mapped_column(Float, nullable=True)
    slope_deg: Mapped[float | None] = mapped_column(Float, nullable=True)
    river_distance_m: Mapped[float | None] = mapped_column(Float, nullable=True)
    geometry = mapped_column(Geometry("GEOMETRY", srid=4326))


# ---------------------------------------------------------------- community reports (Phase 4)


class CommunityReport(Base):
    __tablename__ = "community_reports"

    report_id: Mapped[int] = mapped_column(Integer, primary_key=True)
    reference: Mapped[str] = mapped_column(String(20), unique=True)
    area_id: Mapped[int] = mapped_column(ForeignKey("geographic_areas.area_id"), index=True)
    location = mapped_column(Geometry("POINT", srid=4326), nullable=True)
    event_time: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    impact_category: Mapped[str] = mapped_column(String(60))
    severity: Mapped[str] = mapped_column(String(20))
    description: Mapped[str] = mapped_column(Text)
    submitted_by: Mapped[int | None] = mapped_column(ForeignKey("users.user_id"), nullable=True)
    reporter_name: Mapped[str | None] = mapped_column(String(120), nullable=True)
    reporter_contact: Mapped[str | None] = mapped_column(String(120), nullable=True)
    status: Mapped[str] = mapped_column(String(20), default="submitted", index=True)
    # submitted, under_review, verified, rejected, duplicate
    reviewed_by: Mapped[int | None] = mapped_column(ForeignKey("users.user_id"), nullable=True)
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    review_note: Mapped[str | None] = mapped_column(Text, nullable=True)
    impact_report_id: Mapped[int | None] = mapped_column(
        ForeignKey("impact_reports.report_id", ondelete="SET NULL"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, index=True)

    area: Mapped[GeographicArea] = relationship()
    reviewer: Mapped[User | None] = relationship(foreign_keys=[reviewed_by])
    evidence: Mapped[list["ReportEvidence"]] = relationship(cascade="all, delete-orphan")


class ReportEvidence(Base):
    """Photos are re-encoded on upload, which drops EXIF data such as the phone's GPS position."""

    __tablename__ = "report_evidence"

    evidence_id: Mapped[int] = mapped_column(Integer, primary_key=True)
    report_id: Mapped[int] = mapped_column(ForeignKey("community_reports.report_id", ondelete="CASCADE"), index=True)
    content_type: Mapped[str] = mapped_column(String(40))
    size_bytes: Mapped[int] = mapped_column(Integer)
    sha256: Mapped[str] = mapped_column(String(64), index=True)
    content: Mapped[bytes] = mapped_column(LargeBinary, deferred=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


# ------------------------------------------------------------- notification delivery (Phase 5)


class NotificationPreference(Base):
    """Opt-in per user and channel: nothing leaves the platform without one."""

    __tablename__ = "notification_preferences"

    user_id: Mapped[int] = mapped_column(ForeignKey("users.user_id", ondelete="CASCADE"), primary_key=True)
    channel: Mapped[str] = mapped_column(String(10), primary_key=True)  # email, sms
    destination: Mapped[str] = mapped_column(String(254))
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    min_priority: Mapped[str] = mapped_column(String(20), default="high")  # high, urgent


class NotificationDelivery(Base):
    """One message on one channel, with its full delivery history."""

    __tablename__ = "notification_deliveries"
    __table_args__ = (UniqueConstraint("notification_id", "channel", name="uq_delivery_channel"),)

    delivery_id: Mapped[int] = mapped_column(Integer, primary_key=True)
    notification_id: Mapped[int] = mapped_column(
        ForeignKey("notifications.notification_id", ondelete="CASCADE"), index=True)
    channel: Mapped[str] = mapped_column(String(10))
    destination: Mapped[str] = mapped_column(String(254))
    provider: Mapped[str | None] = mapped_column(String(40), nullable=True)
    status: Mapped[str] = mapped_column(String(20), default="queued", index=True)
    # queued, sending, sent, delivered, failed, dry_run
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    next_attempt_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    provider_message_id: Mapped[str | None] = mapped_column(String(200), nullable=True, index=True)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    delivered_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    notification: Mapped[Notification] = relationship()


# --------------------------------------------------------------------------- scenarios (Phase 6)


class Scenario(Base):
    __tablename__ = "scenarios"

    scenario_id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(120))
    parameters: Mapped[dict] = mapped_column(JSONB)
    summary: Mapped[dict] = mapped_column(JSONB)
    run_id: Mapped[int | None] = mapped_column(ForeignKey("assessment_runs.run_id", ondelete="SET NULL"), nullable=True)
    created_by: Mapped[int] = mapped_column(ForeignKey("users.user_id"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    author: Mapped[User] = relationship()

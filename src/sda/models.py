"""Data models for the SDA collision predictor."""

from __future__ import annotations

import enum
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field, field_validator, model_validator

from sda.screening import classify_regime_from_line2

ScreeningMethod = Literal["auto", "allpairs", "spatial"]
OrbitRegime = Literal["LEO", "MEO", "GEO", "HEO", "OTHER"]


class RiskLevel(enum.StrEnum):
    CRITICAL = "CRITICAL"
    HIGH = "HIGH"
    MODERATE = "MODERATE"
    LOW = "LOW"
    NEGLIGIBLE = "NEGLIGIBLE"


class TLERecord(BaseModel):
    norad_id: int
    name: str
    line1: str
    line2: str
    epoch: datetime

    @field_validator("line1")
    @classmethod
    def validate_line1(cls, v: str) -> str:
        if not v.startswith("1 "):
            raise ValueError("TLE line 1 must start with '1 '")
        return v

    @field_validator("line2")
    @classmethod
    def validate_line2(cls, v: str) -> str:
        if not v.startswith("2 "):
            raise ValueError("TLE line 2 must start with '2 '")
        return v


class StateVector(BaseModel):
    position_km: tuple[float, float, float]
    velocity_km_s: tuple[float, float, float]
    epoch: datetime


class CollisionProbability(BaseModel):
    probability: float
    miss_distance_km: float
    combined_sigma_km: float
    mahalanobis_distance: float
    hard_body_radius_km: float


class ConjunctionEvent(BaseModel):
    primary: int
    secondary: int
    primary_name: str = ""
    secondary_name: str = ""
    tca: datetime
    miss_distance_km: float
    relative_velocity_km_s: float
    risk: RiskLevel
    collision_probability: CollisionProbability | None = None
    # Screening metadata. All optional with defaults so existing payloads and
    # existing callers keep working unchanged.
    risk_score: float | None = None       # composite 0-100 score (sda.screening)
    formation_excluded: bool = False      # known co-orbiting set, kept not dropped
    formation_label: str | None = None    # which formation rule matched
    screening_method: str | None = None   # "allpairs" or "spatial"
    regime: str | None = None             # shared orbit regime, or "MIXED"
    # "docked" (identical element sets) or "co-orbiting" (too slow for the
    # short-encounter 2D Pc). Pc is then None, never 0, and pc_note says why.
    co_orbiting: str | None = None
    pc_note: str | None = None


class ConjunctionRequest(BaseModel):
    norad_ids: list[int] | None = None
    hours: float = Field(default=24.0, gt=0, le=168.0)
    threshold_km: float = Field(default=10.0, gt=0, le=200.0)
    method: ScreeningMethod = Field(
        default="auto",
        description="Coarse screening strategy: auto, allpairs or spatial",
    )
    include_formations: bool = Field(
        default=True,
        description="Keep events flagged as known co-orbiting formations",
    )


class RegimeSurveyRequest(BaseModel):
    """All-vs-all survey restricted to one orbit regime."""

    regime: OrbitRegime = "LEO"
    hours: float = Field(default=24.0, gt=0, le=168.0)
    threshold_km: float | None = Field(
        default=None, gt=0, le=200.0,
        description="Overrides the per-regime default coarse threshold",
    )
    method: ScreeningMethod = "auto"
    include_formations: bool = True
    limit: int = Field(default=100, ge=1, le=1000)


class RegimeSurveyResult(BaseModel):
    """Ranked survey output plus the parameters actually used."""

    regime: str
    threshold_km: float
    hours: float
    objects_screened: int
    screening_method: str
    events: list[ConjunctionEvent]


class ManeuverRequest(BaseModel):
    primary_norad_id: int
    secondary_norad_id: int
    tca: datetime
    target_miss_km: float = Field(default=5.0, gt=0)
    lead_times_hours: list[float] | None = None


class MonteCarloRequest(BaseModel):
    primary_norad_id: int
    secondary_norad_id: int
    tca: datetime
    n_samples: int = Field(default=500, ge=1, le=5000)
    bstar_sigma_fraction: float = Field(default=0.1, ge=0.0, le=1.0)


class DecayForecastUse(BaseModel):
    """How a daily F10.7 and Ap forecast entered a decay estimate."""
    first_day: str | None = Field(description="First forecast day integrated (ISO date)")
    last_day: str | None = Field(description="Last forecast day integrated (ISO date)")
    days_used: int = Field(
        description="Calendar days integrated inside the forecast window before reentry or "
        "window end, gap days between listed days included; a day only partly spent (the "
        "epoch day, the reentry day) counts as one"
    )
    reentry_within_window: bool
    reentry_before_forecast: bool = Field(
        description="Reentry falls before the first forecast day, so the forecast was not reached"
    )
    f107_min: float | None
    f107_max: float | None
    peak_ap: float | None
    storm_days: int = Field(
        description="Integrated days with daily Ap at or above 30 (minor storm); a day only "
        "partly spent counts as one"
    )
    f107_after_window: float
    ap_after_window: float = Field(description="Daily Ap after the forecast window (Ap 8)")
    ap_reference: float
    ap_scaling: str
    tle_epoch: str = Field(description="Instant the integration starts: the TLE epoch (ISO)")
    counted_from: str = Field(
        description="Instant the lifetime is counted from: the later of the TLE epoch and start"
    )
    tle_age_days: float = Field(description="Days from the TLE epoch to counted_from")
    reentry_before_counted_from: bool = Field(
        description="The elements predict reentry before counted_from (lifetime floored at 1 day)"
    )


class DecayEstimate(BaseModel):
    """Orbital decay and lifetime estimate."""
    norad_id: int
    name: str
    altitude_km: float
    perigee_km: float
    apogee_km: float
    eccentricity: float
    period_min: float
    bstar: float
    decay_rate_km_per_day: float
    estimated_lifetime_days: float
    estimated_lifetime_category: str
    reentry_risk: str
    solar_activity_note: str
    space_weather_forecast: DecayForecastUse | None = None


class ManeuverOption(BaseModel):
    """A candidate avoidance maneuver."""
    direction: str
    delta_v_m_s: float
    burn_time: datetime
    lead_time_hours: float
    new_miss_distance_km: float
    fuel_mass_kg: float | None = None


class ManeuverPlan(BaseModel):
    """Complete maneuver plan for a conjunction event."""
    conjunction: ConjunctionEvent
    target_miss_km: float
    options: list[ManeuverOption]
    recommended: ManeuverOption | None
    warning: str | None = None


class MonteCarloResult(BaseModel):
    """Results from Monte Carlo miss distance analysis."""
    mean_miss_km: float
    std_miss_km: float
    median_miss_km: float
    percentile_5_km: float
    percentile_95_km: float
    min_miss_km: float
    max_miss_km: float
    n_samples: int
    miss_distances: list[float]
    collision_probability_mc: float


class CDMObjectState(BaseModel):
    """State and covariance for one object in a parsed CDM."""
    designator: str | None = None
    name: str | None = None
    position_km: tuple[float, float, float] | None = None
    velocity_km_s: tuple[float, float, float] | None = None
    cov_rtn_km2: list[list[float]] | None = None  # 3x3 position covariance, RTN frame


class ParsedCDM(BaseModel):
    """Fields extracted from a CCSDS 508.0-B-1 Conjunction Data Message."""
    message_id: str | None = None
    originator: str | None = None
    tca: datetime | None = None
    miss_distance_km: float | None = None
    relative_speed_km_s: float | None = None
    relative_position_rtn_km: tuple[float, float, float] | None = None
    relative_velocity_rtn_km_s: tuple[float, float, float] | None = None
    stated_collision_probability: float | None = None
    object1: CDMObjectState = Field(default_factory=CDMObjectState)
    object2: CDMObjectState = Field(default_factory=CDMObjectState)


class CDMPcResult(BaseModel):
    """Collision probability computed from a parsed CDM's real covariances."""
    probability_foster: float
    probability_chan: float
    miss_distance_km: float
    mahalanobis_distance: float
    hard_body_radius_km: float
    stated_collision_probability: float | None = None
    frame: str  # "ECI" (per-object states) or "RTN_OBJECT1" (relative state fallback)
    assumptions: list[str] = Field(default_factory=list)


class CDMIngestRequest(BaseModel):
    cdm_text: str
    hard_body_radius_km: float = Field(default=0.020, gt=0, le=1.0)


class CDMIngestResult(BaseModel):
    parsed: ParsedCDM
    pc: CDMPcResult


class SatelliteSummary(BaseModel):
    norad_id: int
    name: str
    epoch: datetime
    regime: str | None = None


class TLEFreshness(BaseModel):
    norad_id: int
    name: str
    epoch: datetime
    age_hours: float
    age_days: float
    freshness: str  # "FRESH", "AGING", "STALE", "EXPIRED"
    accuracy_warning: str | None = None


class SatelliteDetail(BaseModel):
    norad_id: int
    name: str
    line1: str
    line2: str
    epoch: datetime
    current_state: StateVector | None = None
    freshness: TLEFreshness | None = None
    regime: str | None = None

    @model_validator(mode="after")
    def fill_regime(self) -> SatelliteDetail:
        """Derive the orbit regime from the TLE mean elements when not supplied."""
        if self.regime is None:
            self.regime = classify_regime_from_line2(self.line2)
        return self

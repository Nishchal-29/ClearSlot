"""Public request and response contracts for activity planning."""

from datetime import timedelta
from typing import Literal

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, model_validator

from backend.schemas import Latitude, Longitude, utc
from backend.spatial.schemas import LocationForecast, Mode, Reliability, Score, TemporalRequest

Activity = Literal["cricket", "football", "running", "walking", "cycling", "outdoor_exercise",
                   "outdoor_event", "other"]
Strategy = Literal["lowest_predicted_pollution", "conservative"]
Metric = Literal["mean_pm25", "upper_bound"]
WindowSource = Literal["local_ml_estimate", "regional_api_fallback", "mixed"]
ComparisonStrength = Literal["overlapping_bounds", "nonoverlapping_bounds", "point_estimate_only",
                              "single_window", "equivalent_grid"]


class Venue(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    location_id: str = Field(min_length=1, max_length=80)
    location_name: str | None = Field(default=None, min_length=1, max_length=160)
    latitude: Latitude
    longitude: Longitude


class OriginalPlan(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    location_id: str = Field(min_length=1, max_length=80)
    start_time: AwareDatetime


class RecommendationRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    activity_type: Activity
    duration_minutes: int = Field(ge=60, le=660, strict=True, multiple_of=60)
    earliest_start: AwareDatetime
    latest_end: AwareDatetime
    locations: list[Venue] = Field(min_length=1, max_length=10)
    forecast_mode: Mode = "auto"
    ranking_strategy: Strategy = "lowest_predicted_pollution"
    original_plan: OriginalPlan | None = None
    top_k: int = Field(default=3, ge=1, le=10, strict=True, description="Maximum alternatives per ranking.")

    def temporal(self):
        return TemporalRequest(start_time=self.earliest_start, end_time=self.latest_end,
                               forecast_mode=self.forecast_mode)

    @model_validator(mode="after")
    def validate_constraints(self):
        grid = self.temporal()
        self.earliest_start, self.latest_end = grid.start_time, grid.end_time
        ids = {venue.location_id for venue in self.locations}
        if len(ids) != len(self.locations):
            raise ValueError("Locations must have unique IDs")
        if len({(venue.latitude, venue.longitude) for venue in self.locations}) != len(self.locations):
            raise ValueError("Duplicate venue coordinates")
        if self.original_plan:
            start = TemporalRequest(target_time=self.original_plan.start_time).target_time
            if (self.original_plan.location_id not in ids or start < self.earliest_start
                or start + timedelta(minutes=self.duration_minutes) > self.latest_end):
                raise ValueError("Original plan must fit the requested activity at a candidate venue")
            self.original_plan.start_time = utc(start)
        return self


class WindowTimes(BaseModel):
    location_id: str
    start_time: AwareDatetime
    end_time: AwareDatetime
    start_time_ist: AwareDatetime
    end_time_ist: AwareDatetime


class RejectedWindow(WindowTimes):
    reason: Literal["forecast_unavailable", "source_incompatible", "ranking_metric_unavailable"]
    forecast_completeness: Score
    missing_targets: list[AwareDatetime] = Field(default_factory=list)
    details: list[str] = Field(default_factory=list)
    explanation: str


class ActivityWindow(WindowTimes):
    location_name: str | None
    mean_pm25: float
    peak_pm25: float
    cumulative_exposure: float
    exposure_unit: Literal["ug*h/m3"] = "ug*h/m3"
    lower_bound: float | None
    upper_bound: float | None
    min_evidence_score: Score | None
    mean_evidence_score: Score | None
    max_observation_age_hours: float | None
    reliability: Reliability | None
    forecast_completeness: Score = 1
    forecast_source: WindowSource
    model_version: str | None
    forecast_issue_times: list[AwareDatetime]
    equivalent_location_ids: list[str] = Field(default_factory=list)
    ranking_score: float | None = None
    explanation: str = ""


class OriginalComparison(BaseModel):
    original_plan: OriginalPlan
    status: Literal["comparable", "comparison_limited", "original_unavailable", "recommendation_unavailable"]
    original_mean_pm25: float | None = None
    absolute_reduction: float | None = None
    predicted_reduction_percent: float | None = None
    reason: str | None = None


class Ranking(BaseModel):
    forecast_source: WindowSource
    ranking_strategy_used: Strategy
    ranking_metric: Metric
    comparison_strength: ComparisonStrength
    uncertainty_overlap: bool | None = None
    ranking_warnings: list[str]
    recommendation: ActivityWindow
    alternatives: list[ActivityWindow]
    eligible_window_count: int
    original_plan_comparison: OriginalComparison | None = None


class RecommendationResponse(BaseModel):
    status: Literal["success", "partial_success", "no_feasible_window", "insufficient_forecast_data",
                    "comparison_limited"]
    activity_type: Activity
    duration_minutes: int
    earliest_start: AwareDatetime
    latest_end: AwareDatetime
    earliest_start_ist: AwareDatetime
    latest_end_ist: AwareDatetime
    requested_at: AwareDatetime
    forecast_issue_at: AwareDatetime
    generated_at: AwareDatetime
    forecast_mode: Mode
    ranking_strategy: Strategy
    ranking_strategy_used: Strategy | None = None
    ranking_metric: Metric | None = None
    comparison_scope: Literal["comparable_local_forecasts", "comparable_regional_forecasts",
                              "separate_rankings", "unavailable"]
    comparison_strength: ComparisonStrength | None = None
    uncertainty_overlap: bool | None = None
    unit: Literal["ug/m3"] = "ug/m3"
    recommendation: ActivityWindow | None = None
    alternatives: list[ActivityWindow] = Field(default_factory=list)
    rankings: list[Ranking] = Field(default_factory=list)
    original_plan_comparison: OriginalComparison | None = None
    forecast_series: list[LocationForecast] = Field(default_factory=list)
    evaluated_window_count: int = 0
    eligible_window_count: int = 0
    rejected_windows: list[RejectedWindow] = Field(default_factory=list)
    unavailable_reason: str | None = None
    warnings: list[str] = Field(default_factory=list)
    explanation: str
    processing_ms: float = 0

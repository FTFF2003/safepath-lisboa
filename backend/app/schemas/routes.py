from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator


class LonLat(BaseModel):
    model_config = ConfigDict(extra="forbid")
    lat: float = Field(ge=-90, le=90)
    lon: float = Field(ge=-180, le=180)


class Weights(BaseModel):
    model_config = ConfigDict(extra="forbid")
    perceived_safety: float = Field(ge=0, le=1000)
    accessibility: float = Field(ge=0, le=1000)
    road_safety: float = Field(ge=0, le=1000)
    comfort: float = Field(ge=0, le=1000)

    @model_validator(mode="after")
    def at_least_one_positive(self) -> "Weights":
        if sum(self.model_dump().values()) <= 0:
            raise ValueError("at least one weight must be greater than 0")
        return self


class BikeWeights(BaseModel):
    """(v0.3 Phase 5) Weights of the cycling mode's dimensions (not validated)."""
    model_config = ConfigDict(extra="forbid")
    cycling_infrastructure: float = Field(ge=0, le=1000)
    road_safety: float = Field(ge=0, le=1000)
    slope: float = Field(ge=0, le=1000)
    surface: float = Field(ge=0, le=1000)
    perceived_safety: float = Field(0, ge=0, le=1000)

    @model_validator(mode="after")
    def at_least_one_positive(self) -> "BikeWeights":
        if sum(self.model_dump().values()) <= 0:
            raise ValueError("at least one weight must be greater than 0")
        return self


class RouteOptions(BaseModel):
    model_config = ConfigDict(extra="forbid")
    step_free: bool = False


class RouteRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    origin: LonLat
    destination: LonLat
    weights: Weights | BikeWeights | None = None   # walking or cycling dimensions (must match the mode)
    period: Literal["day", "night"] | None = None  # None -> scoring.default_period (night)
    mode: str | None = None  # travel mode; None -> modes.default (walk)
    options: RouteOptions = RouteOptions()


class SnappedPoint(BaseModel):
    lat: float
    lon: float
    snap_distance_m: float


class Route(BaseModel):
    route_id: str
    route_type: Literal["shortest", "best_score", "most_accessible"]
    distance_m: float
    duration_min: float
    detour_ratio: float
    geometry: dict
    overall_score: float | None
    perceived_safety_score: float | None
    accessibility_score: float | None
    road_safety_score: float | None
    comfort_score: float | None
    data_completeness: float | None
    unavailable_dimensions: list[str]
    warnings: list[str]
    explanation: str
    composition: dict  # length by segment kind, steps, crossings — computed, not scored
    lambda_used: float | None = None
    same_as: str | None = None          # route_id of an earlier route this one effectively duplicates
    same_reason: Literal["corridor", "small_gain"] | None = None  # why same_as was set
    comparison: dict = {}               # vs shortest: extra_m, extra_pct, overall_gain, overlap shares
    # v0.3 Phase 5
    mode: str = "walk"
    dimension_scores: dict[str, float | None] = {}   # the mode's dimensions (walking: same as the fields above)
    climb_m: float | None = None                     # accumulated climb along the route (LiDAR)
    elevation_profile: list[list[float]] | None = None  # [[distance m, altitude m], ...]
    cycling: dict | None = None                      # cycling summary (not validated); None for walking


class RouteResponse(BaseModel):
    mode: str = "walk"
    period: Literal["day", "night"]
    origin: SnappedPoint
    destination: SnappedPoint
    routes: list[Route]
    notes: list[str]

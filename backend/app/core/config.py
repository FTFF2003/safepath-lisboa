"""Load and validate the configuration (config/base.yaml + profiles/<profile>.yaml). Single source of tunable parameters."""

from __future__ import annotations

import os
from functools import lru_cache
from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, Field, model_validator

PROJECT_ROOT = Path(__file__).resolve().parents[3]
BASE_CONFIG_PATH = PROJECT_ROOT / "config" / "base.yaml"
PROFILES_DIR = PROJECT_ROOT / "profiles"
DEFAULT_PROFILE = "lisboa"


class LatLon(BaseModel):
    lat: float = Field(ge=-90, le=90)
    lon: float = Field(ge=-180, le=180)


class Boundaries(BaseModel):
    """Official administrative boundaries (CAOP, DGT)."""
    version: str
    caop_zip: Path
    caop_gpkg: Path
    municipalities_layer: str
    parishes_layer: str


class StudyArea(BaseModel):
    place_name: str
    # geocode: polygon from the geocoder for place_name (v0.1 behaviour, kept for the areeiro profile);
    # caop_municipality: official CAOP polygon of caop_municipality, plus its parishes.
    source: Literal["geocode", "caop_municipality"] = "geocode"
    caop_municipality: str | None = None
    fallback_center: LatLon
    fallback_radius_m: float = Field(gt=0)
    network_buffer_m: float = Field(ge=0)


class CRS(BaseModel):
    projected: str
    geographic: str


class NetworkValidation(BaseModel):
    zero_length_m: float = Field(ge=0)
    max_realistic_length_m: float = Field(gt=0)
    length_mismatch_share: float = Field(gt=0)
    length_mismatch_min_m: float = Field(ge=0)


class PedestrianExclusionRule(BaseModel):
    """Roads verified to have no pedestrian use, matched by name and highway class."""
    name: str
    highway: list[str] = []
    reason: str


class PedestrianExclusions(BaseModel):
    """(decision 2026-11-26) Remove from the walking network the ways OSM marks as closed to pedestrians:
    motorroad=yes, foot=no|use_sidepath, access=no|private on fast roads and links (trunk, *_link, motorway),
    each without foot=yes|designated|permissive; plus manual rules."""
    enabled: bool = False
    manual: list[PedestrianExclusionRule] = []


class Network(BaseModel):
    network_type: str
    graph_file: Path
    boundary_file: Path
    segments_file: Path
    features_file: Path
    snap_max_distance_m: float = Field(gt=0)
    exclude_motor_tunnels: bool
    metadata_file: Path
    raw_graph_file: Path
    raw_features_file: Path
    osmnx_cache_folder: Path
    validation: NetworkValidation
    pedestrian_exclusions: PedestrianExclusions = PedestrianExclusions()


class CmlLighting(BaseModel):
    source_zip: Path
    extract_dir: Path
    member_prefixes: dict[str, str]
    assumed_crs: str
    data_date: str
    licence: str | None
    licence_verified: bool
    previous_version_zip: Path | None = None


class CmlTrees(BaseModel):
    item_id: str
    layer: int = Field(ge=0)
    raw_dir: Path
    page_size: int = Field(gt=0)


class External(BaseModel):
    clip_buffer_m: float = Field(ge=0)
    cml_lighting: CmlLighting
    cml_trees: CmlTrees


class NightActivity(BaseModel):
    """(decision 2026-11-26) Experimental night activity: night categories unless their opening_hours say closed at
    the cutoff; other activity points only if their opening_hours say open then."""
    enabled: bool = True
    categories: list[str] = ["bar", "pub", "restaurant", "fast_food", "food_court"]
    cutoff: str = "22:00"


class CyclingNetwork(BaseModel):
    """(v0.3 Phase 4) Cycling network built by scripts/build_bike_network.py from OSM (+ CML for contraflow and for
    paths/footways that are part of the CML cycling network)."""
    raw_graph_file: Path = Path("data/{profile}/raw/bike_raw_unsimplified.graphml")
    graph_file: Path = Path("data/{profile}/networks/bike.graphml")
    excluded_highways: list[str] = ["trunk", "trunk_link", "motorway", "motorway_link"]
    # ways for pedestrians or off-road: only with explicit bicycle access (or on the CML cycling network)
    pedestrian_highways: list[str] = ["footway", "pedestrian", "path", "track"]
    bicycle_allowed: list[str] = ["yes", "designated", "permissive", "dismount"]
    cml_match_m: float = Field(8.0, gt=0)
    cml_match_share: float = Field(0.5, gt=0, le=1)
    cml_match_max_angle_deg: float = 30.0


class Cycling(BaseModel):
    """(v0.3 Phase 4) Cycling mode: network, files, speeds, penalties and normalization (not validated)."""
    network: CyclingNetwork = CyclingNetwork()
    scored_file: Path = Path("data/{profile}/processed/scored_segments_bike.gpkg")
    slopes_file: Path = Path("data/{profile}/processed/edge_slopes_bike.csv")
    cycling_file: Path = Path("data/{profile}/processed/cycling.gpkg")
    base_speed_kmh: float = Field(15.0, gt=0)
    dismount_speed_kmh: float = Field(5.0, gt=0)
    dismount_cost_factor: float = Field(2.0, ge=1)
    min_speed_kmh: float = Field(4.0, gt=0)
    ebike_base_speed_kmh: float = Field(18.0, gt=0)
    ebike_uphill_speed_loss_per_pct: float = Field(0.02, ge=0)
    ebike_min_speed_kmh: float = Field(10.0, gt=0)
    # speed factor per % of uphill grade (1 − k × grade, not below min_speed); rough surfaces multiply the speed
    uphill_speed_loss_per_pct: float = Field(0.08, ge=0)
    rough_surface_speed_factor: float = Field(0.75, gt=0, le=1)
    unpaved_speed_factor: float = Field(0.8, gt=0, le=1)
    tram_rails_m: float = Field(3.0, gt=0)
    tram_rails_min_share: float = Field(0.3, gt=0, le=1)
    normalization: dict = {}


class DisabledStation(BaseModel):
    """A GIRA station checked as out of service: kept on the stations layer (another colour), left out of the routes."""
    ref: str
    name: str = ""
    checked: str = ""                               # date of the check (YYYY-MM-DD)
    note: str = "verificado na app GIRA"


class Gira(BaseModel):
    """(v0.3, GIRA) Lisbon's public bike-sharing stations in the cycling mode. Illustrative, not validated.
    Locations only: no public documented source of bikes and free docks (decision 2026-11-30). Source: OpenStreetMap
    (decision 2026-12-01: the EMEL open-data file had about 74% of the network); the EMEL file is a check only, nothing
    is copied from it."""
    overpass_url: str = "https://overpass-api.de/api/interpreter"
    osm_filter: str = '["amenity"="bicycle_rental"]["network"="Gira"]'
    emel_check_url: str = ("https://dados.emel.pt/dataset/57181518-0708-4fb5-a7d1-69875dee8478/resource/"
                           "d1950d9d-26be-4ced-b1c4-9af65c8d2c70/download/girastations.json")
    raw_dir: Path = Path("data/{profile}/raw/osm_gira")
    stations_file: Path = Path("data/{profile}/processed/gira_stations.gpkg")
    attribution: str = "Estações GIRA: © contribuidores do OpenStreetMap (ODbL)"
    disabled_stations: list[DisabledStation] = []
    candidates: int = Field(4, ge=1, le=10)        # stations tried near the origin and near the destination
    max_walk_m: float = Field(800, gt=0)            # walking distance to a station, at most
    walk_factor: float = Field(2.0, ge=1)           # walking minutes weigh this much more than cycling minutes
    pickup_min: float = Field(1.0, ge=0)            # taking the bicycle out of the dock
    return_min: float = Field(1.0, ge=0)            # returning it
    min_saving_min: float = Field(3.0, ge=0)        # GIRA is worth it only if it saves at least this
    min_saving_share: float = Field(0.15, ge=0, le=1)  #   and at least this share of the walking time
    electric_default: bool = True
    open_from: str = "06:00"                        # stations closed from 02:00 to 06:00
    open_until: str = "02:00"
    availability_note: str = "Confirma na app GIRA se há bicicletas e lugares livres."


class Modes(BaseModel):
    """(v0.3 Phase 3) Travel modes. The top-level scoring, weights and routing sections are the walking mode's;
    overrides.<mode> is deep-merged over them for another mode (safepath_core.params.for_mode)."""
    default: str = "walk"
    enabled: list[str] = ["walk"]
    overrides: dict[str, dict] = {}

    @model_validator(mode="after")
    def default_enabled(self) -> "Modes":
        if self.default not in self.enabled:
            raise ValueError(f"modes.default '{self.default}' must be in modes.enabled {self.enabled}")
        return self


class Slopes(BaseModel):
    """(v0.3 Phase 2) Longitudinal slopes from the DGT LiDAR terrain model (scripts/calculate_slopes.py)."""
    enabled: bool = False
    terrain_dir: Path = Path("data/{profile}/raw/dgt_lidar/mdt_2m")
    output_file: Path = Path("data/{profile}/processed/edge_slopes.csv")
    short_edge_baseline_m: float = Field(10.0, gt=0)
    window_m: float = Field(10.0, gt=0)
    sample_step_m: float = Field(1.0, gt=0)


class Proxies(BaseModel):
    activity_amenities: list[str]
    activity_exclude_shops: list[str]
    night_activity: NightActivity = NightActivity()


class Estimation(BaseModel):
    sidewalk_inference_buffer_m: float = Field(gt=0)
    sidewalk_inference_min_share: float = Field(gt=0, le=1)
    carriageway_inherits_sidewalk_scores: bool = True
    inherited_dimensions: list[str] = ["accessibility", "road_safety"]
    maxspeed_fallback_kmh: float = Field(gt=0)
    # v0.2 (decision 2026-11-18): the separate sidewalk must also run roughly parallel to the road (degrees);
    # None keeps the v0.1 rule (length within the buffer only).
    sidewalk_inference_max_angle_deg: float | None = Field(default=None, gt=0, le=90)


class Audit(BaseModel):
    report_file: Path
    summary_file: Path
    usable_min_share: float = Field(gt=0, le=1)
    limited_min_share: float = Field(ge=0, le=1)
    grid_cell_m: float = Field(gt=0)
    proximity_m: float = Field(gt=0)

    @model_validator(mode="after")
    def ordered(self) -> "Audit":
        if self.limited_min_share > self.usable_min_share:
            raise ValueError("limited_min_share must not exceed usable_min_share")
        return self


class Weights(BaseModel):
    perceived_safety: float = Field(ge=0)
    accessibility: float = Field(ge=0)
    road_safety: float = Field(ge=0)
    comfort: float = Field(ge=0)

    @model_validator(mode="after")
    def at_least_one_positive(self) -> "Weights":
        if sum(self.model_dump().values()) <= 0:
            raise ValueError("at least one weight must be greater than 0")
        return self


Breakpoints = list[tuple[float, float]]


class Normalization(BaseModel):
    lamp_distance_m: Breakpoints
    lamp_density_per_100m: Breakpoints
    lamp_search_m: float = Field(gt=0)
    sample_step_m: float = Field(gt=0)
    min_density_length_m: float = Field(gt=0)
    activity_count: Breakpoints
    activity_search_m: float = Field(gt=0)
    activity_min_score: float = Field(ge=0, le=100)
    trees_per_100m: Breakpoints
    tree_search_m: float = Field(gt=0)
    park_share: Breakpoints
    park_search_m: float = Field(ge=0)
    maxspeed_kmh: Breakpoints
    lanes: Breakpoints
    road_adjacency_m: float = Field(gt=0)
    surface: dict[str, float]
    kerb: dict[str, float]
    crossing_accessibility: dict[str, float]
    crossing_road_safety: dict[str, float]
    road_class: dict[str, float]
    pedestrian_way: float
    living_street_way: float
    road_with_sidewalk_tag: float
    road_without_sidewalk_tag: float
    road_with_parallel_sidewalk: float
    footway_along_road_base: float
    footway_along_road_share: float
    road_with_parallel_sidewalk_factor: float
    slope_grade_pct: Breakpoints = [(0, 100), (5, 100), (6, 70), (8, 40), (12, 0)]

    @model_validator(mode="after")
    def sorted_breakpoints(self) -> "Normalization":
        for name, value in self:
            if isinstance(value, list):
                xs = [x for x, _ in value]
                if len(xs) < 2 or xs != sorted(xs):
                    raise ValueError(f"{name}: breakpoints need >= 2 points in increasing order")
        return self


class LampDistanceIndicatorConfig(BaseModel):
    """(decision 2026-11-26) Map indicator "distância à iluminação pública (inventário CML 2020)", not a score.
    The only category marked is "sem candeeiros públicos próximos" (mean distance above far_threshold_m)."""
    name: str = "distância à iluminação pública (inventário CML 2020)"
    category: str = "sem candeeiros públicos próximos"
    far_threshold_m: float = Field(default=60, gt=0)
    mask_trusted_distance_m: float = Field(default=20, gt=0)
    status: str | None = None  # shown with the indicator while it is being validated; null once validated
    # (decision 2026-11-26, third check inconclusive) the category is not drawn; the indicator only describes the data
    show_category: bool = True


class Scoring(BaseModel):
    completeness_threshold: float = Field(ge=0, le=1)
    neutral_score: float = Field(ge=0, le=100)
    scored_file: Path
    normalization: Normalization
    default_period: Literal["day", "night"]
    periods: dict[Literal["day", "night"], dict[str, list[str]]]
    variable_weights: dict[str, dict[str, float]]
    # Experimental variants, not used by default (lighting, night activity; decisions of 2026-11-26)
    experimental_variants: dict[str, dict[str, dict[str, float]]] = {}
    # v0.2: inventories (CML lighting and trees) are valid only inside this area; outside, their variables are
    # unavailable. "study_area" = the profile's study area (the municipality for lisboa); None = everywhere.
    inventory_coverage: Literal["study_area"] | None = None
    lamp_distance_indicator: LampDistanceIndicatorConfig = LampDistanceIndicatorConfig()
    # A path is in a green area (park, garden, woodland) if at least this share of its length lies inside one.
    green_min_share: float = Field(default=0.5, gt=0, le=1)


class Routing(BaseModel):
    lambda_: float = Field(alias="lambda", ge=0)
    max_detour_ratio: float = Field(ge=1)
    max_overlap_share: float = Field(gt=0, le=1)
    overlap_method: Literal["geometry_buffer"]
    overlap_buffer_m: float = Field(gt=0)
    steps_penalty_factor: float = Field(ge=1)
    min_alternative_gain: float = Field(ge=0, default=2)
    alternative_edge_penalty: float = Field(ge=1)
    # Reproduce the v0.1 defect at origins/destinations snapped onto a node (regression test only).
    v01_endpoints: bool = False


class Sensitivity(BaseModel):
    pairs: int = Field(gt=0)
    seed: int
    min_distance_m: float = Field(ge=0)
    edge_margin_m: float = Field(ge=0)
    lambdas: list[float]
    periods: list[Literal["day", "night"]]
    weight_sets: dict[str, dict[str, float]]
    output_csv: Path
    summary_file: Path


class ParishSensitivity(BaseModel):
    """v0.2 Phase 5 (prepared 2026-11-26, run after the third lighting check): local pairs in each parish."""
    pairs_per_parish: int = Field(default=100, gt=0)
    min_distance_m: float = 500
    max_distance_m: float = 2000
    lambdas: list[float] = [1, 2]
    weight_set: str = "default"
    seed: int = 42
    # Two versions of perceived safety: with the CML lighting variables, and without them (as by day).
    lighting_variants: dict[str, str] = {"sem_iluminacao": "night", "com_iluminacao": "night_lit"}
    output_csv: Path = Path("data/{profile}/processed/parish_sensitivity.csv")
    summary_file: Path = Path("documentation/{profile}/parish_sensitivity_summary.md")


class Survey(BaseModel):
    pairs: int = Field(gt=0)
    candidate_pairs: int = Field(gt=0)
    seed: int
    min_distance_m: float = Field(ge=0)
    period: Literal["day", "night"]
    max_mutual_overlap: float = Field(gt=0, le=1)
    min_overall_gain: float
    selection_lambda: float = Field(ge=0)
    max_overlap_between_pairs: float = Field(gt=0, le=1)
    output_dir: Path


class Api(BaseModel):
    cors_origins: list[str]
    segments_min_zoom: float = 15        # below this zoom the map shows the city view, not segments
    segments_max_features: int = 20000   # a bbox request returning more is refused (zoom in)
    segments_full_max: int = 30000       # GET /api/segments without bbox only for networks up to this size


class BasemapProvider(BaseModel):
    label: str
    type: Literal["raster", "style"]
    tile_url: str | None = None   # raster (may use {bbox-epsg-3857} for WMS)
    style_url: str | None = None  # style
    attribution: str
    max_zoom: int = Field(ge=0, le=24)
    selectable: bool = True
    outline_overlays: bool = False
    # (v0.3) hybrid raster: label layers of a vector style drawn over the raster (only those layers)
    labels_style_url: str | None = None
    labels_attribution: str | None = None
    labels_layers: list[str] = []

    @model_validator(mode="after")
    def url_for_type(self) -> "BasemapProvider":
        if (self.type == "raster" and not self.tile_url) or (self.type == "style" and not self.style_url):
            raise ValueError(f"basemap provider of type {self.type} needs its URL")
        return self


class Basemap(BaseModel):
    provider: str
    providers: dict[str, BasemapProvider]

    @model_validator(mode="after")
    def provider_exists(self) -> "Basemap":
        if self.provider not in self.providers:
            raise ValueError(f"basemap.provider '{self.provider}' is not in basemap.providers")
        return self

    @property
    def active(self) -> BasemapProvider:
        return self.providers[self.provider]


class ManualArea(BaseModel):
    name: str
    lat: float
    lon: float
    radius_m: float = Field(gt=0)
    reason: str


class ManualStreet(BaseModel):
    name: str
    buffer_m: float = Field(default=15, gt=0)
    reason: str


class LightingMask(BaseModel):
    """(decision 2026-11-26) Areas without municipal management of public lighting (port, airport, military,
    religious grounds, campuses): the CML lighting variables are unavailable there, not weak.
    From OSM tags and names, plus manual areas (circles) and streets (buffered) checked by hand."""
    enabled: bool = False
    osm_tags: dict[str, list[str] | bool] = {}
    manual_names: list[str] = []
    manual_areas: list[ManualArea] = []
    manual_streets: list[ManualStreet] = []


class NightClosure(BaseModel):
    """(decision 2026-11-26) Areas closed at night (cemeteries): their paths are left out of night routes and their
    lighting is not applicable (they are closed and unlit, not weakly lit streets)."""
    enabled: bool = False
    osm_tags: dict[str, list[str] | bool] = {}


class Settings(BaseModel):
    profile: str
    boundaries: Boundaries
    study_area: StudyArea
    crs: CRS
    network: Network
    walking_speed_kmh: float = Field(gt=0)
    weights: Weights
    scoring: Scoring
    routing: Routing
    external: External
    proxies: Proxies
    slopes: Slopes = Slopes()
    modes: Modes = Modes()
    cycling: Cycling = Cycling()
    gira: Gira = Gira()
    estimation: Estimation
    audit: Audit
    sensitivity: Sensitivity
    parish_sensitivity: ParishSensitivity = ParishSensitivity()
    survey: Survey
    api: Api
    basemap: Basemap
    lighting_mask: LightingMask = LightingMask()
    night_closure: NightClosure = NightClosure()

    def resolve(self, relative: Path) -> Path:
        """Resolve a project-relative path from config to an absolute path."""
        return relative if relative.is_absolute() else PROJECT_ROOT / relative


def _deep_merge(base: dict, over: dict) -> dict:
    out = dict(base)
    for k, v in over.items():
        out[k] = _deep_merge(out[k], v) if isinstance(v, dict) and isinstance(out.get(k), dict) else v
    return out


def _fill_profile(value, profile: str):
    if isinstance(value, str):
        return value.replace("{profile}", profile)
    if isinstance(value, dict):
        return {k: _fill_profile(v, profile) for k, v in value.items()}
    if isinstance(value, list):
        return [_fill_profile(v, profile) for v in value]
    return value


def available_profiles() -> list[str]:
    return sorted(p.stem for p in PROFILES_DIR.glob("*.yaml"))


def load_settings(path: Path | None = None, profile: str | None = None) -> Settings:
    """Settings for a profile: config/base.yaml merged with profiles/<profile>.yaml.

    profile: argument, else SAFEPATH_PROFILE, else 'lisboa'.
    SAFEPATH_CONFIG (or `path`) points to a single complete YAML file instead (used for test copies);
    its 'profile' key, or the profile chosen as above, fills '{profile}'.
    """
    explicit = path or os.environ.get("SAFEPATH_CONFIG")
    profile = profile or os.environ.get("SAFEPATH_PROFILE") or DEFAULT_PROFILE
    if explicit:
        with open(explicit, encoding="utf-8") as f:
            raw = yaml.safe_load(f)
        profile = raw.get("profile", profile)
    else:
        prof_path = PROFILES_DIR / f"{profile}.yaml"
        if not prof_path.exists():
            raise ValueError(f"unknown profile '{profile}'; available: {', '.join(available_profiles())}")
        with open(BASE_CONFIG_PATH, encoding="utf-8") as f:
            raw = yaml.safe_load(f)
        with open(prof_path, encoding="utf-8") as f:
            raw = _deep_merge(raw, yaml.safe_load(f) or {})
    raw["profile"] = profile
    return Settings.model_validate(_fill_profile(raw, profile))


@lru_cache
def get_settings() -> Settings:
    return load_settings()

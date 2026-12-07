"""Parameters of the scoring model and of the router, as plain dataclasses.

Build them from a nested dict (for example a parsed YAML or JSON file) with `ScoringParams.from_dict` and
`RoutingParams.from_dict`. Unknown keys are ignored, so the full SafePath configuration can be passed as is.
"""

from __future__ import annotations

from dataclasses import dataclass, field, fields
from typing import Any, Mapping

Breakpoints = list  # [[raw, score], ...] in increasing raw order


def _merge(base: Mapping[str, Any], over: Mapping[str, Any]) -> dict:
    out = dict(base)
    for k, v in over.items():
        out[k] = _merge(out[k], v) if isinstance(v, Mapping) and isinstance(out.get(k), Mapping) else v
    return out


def for_mode(cfg: Mapping[str, Any], mode: str | None = None) -> tuple[str, dict]:
    """(mode name, configuration for that mode). The top-level sections are the walking mode's; another mode's
    `modes.overrides.<mode>` is deep-merged over them. mode None = `modes.default` (walking if absent)."""
    modes = cfg.get("modes") or {}
    name = mode or modes.get("default") or "walk"
    over = (modes.get("overrides") or {}).get(name) or {}
    return name, _merge(cfg, over) if over else dict(cfg)


def _pick(cls, d: Mapping[str, Any]) -> dict:
    names = {f.name for f in fields(cls)}
    return {k: v for k, v in d.items() if k in names}


@dataclass
class Normalization:
    lamp_distance_m: Breakpoints
    lamp_density_per_100m: Breakpoints
    lamp_search_m: float
    sample_step_m: float
    min_density_length_m: float
    activity_count: Breakpoints
    activity_search_m: float
    activity_min_score: float
    trees_per_100m: Breakpoints
    tree_search_m: float
    park_share: Breakpoints
    park_search_m: float
    maxspeed_kmh: Breakpoints
    lanes: Breakpoints
    road_adjacency_m: float
    surface: dict
    kerb: dict
    crossing_accessibility: dict
    crossing_road_safety: dict
    road_class: dict
    pedestrian_way: float
    living_street_way: float
    road_with_sidewalk_tag: float
    road_without_sidewalk_tag: float
    road_with_parallel_sidewalk: float
    footway_along_road_base: float
    footway_along_road_share: float
    road_with_parallel_sidewalk_factor: float
    # v0.3: unsigned grade (%) -> score; DL 163/2006, Anexo 4.7.5, 4.7.6 and 2.5 (see config/base.yaml)
    slope_grade_pct: Breakpoints = field(default_factory=lambda: [[0, 100], [5, 100], [6, 70], [8, 40], [12, 0]])


@dataclass
class Estimation:
    sidewalk_inference_buffer_m: float = 15.0
    sidewalk_inference_min_share: float = 0.5
    # None = v0.1 rule (length within the buffer only); a number adds the parallel check (v0.2).
    sidewalk_inference_max_angle_deg: float | None = None
    carriageway_inherits_sidewalk_scores: bool = True
    inherited_dimensions: tuple = ("accessibility", "road_safety", "perceived_safety", "comfort")
    maxspeed_fallback_kmh: float = 50.0


@dataclass
class LampDistanceIndicator:
    """Map indicator "distância à iluminação pública" (not a score). The only category marked is "sem candeeiros
    públicos próximos": mean distance from the segment to the nearest inventory lamp above far_threshold_m.
    mask_trusted_distance_m: inside a lighting mask, a segment keeps its lighting data if inventory lamps are closer
    than this on average (the inventory clearly covers that street)."""
    far_threshold_m: float = 60.0
    mask_trusted_distance_m: float = 20.0


@dataclass
class ScoringParams:
    normalization: Normalization
    estimation: Estimation
    variable_weights: dict
    periods: dict = field(default_factory=lambda: {"night": {"exclude_variables": []},
                                                   "day": {"exclude_variables": ["lamp_distance", "lamp_density"]}})
    dimension_weights: dict = field(default_factory=lambda: {"perceived_safety": 35, "accessibility": 30,
                                                             "road_safety": 20, "comfort": 15})
    green_min_share: float = 0.5   # share of a path's length inside green areas to call it a green-area path
    lamp_indicator: LampDistanceIndicator = field(default_factory=LampDistanceIndicator)
    # experimental variants (not validated): name -> variable weights overriding the defaults, e.g.
    # {"lit": {"perceived_safety": {"lamp_distance": 0.4, ...}}}; columns get a _<name> suffix
    experimental_variants: dict = field(default_factory=dict)
    mode: str = "walk"   # travel mode (safepath_core.modes)
    # cycling mode (v0.3): speeds, penalties and normalization (config section `cycling`)
    cycling: dict = field(default_factory=dict)

    @classmethod
    def from_dict(cls, cfg: Mapping[str, Any], mode: str | None = None) -> "ScoringParams":
        """`cfg` holds `scoring` (with `normalization`, `variable_weights`, `periods`), `estimation` and
        optionally `weights` (default dimension weights) and `modes` (see for_mode)."""
        mode, cfg = for_mode(cfg, mode)
        sc = cfg["scoring"]
        est = Estimation(**_pick(Estimation, cfg.get("estimation", {})))
        est.inherited_dimensions = tuple(est.inherited_dimensions)
        kw = {"normalization": Normalization(**_pick(Normalization, sc["normalization"])), "estimation": est,
              "variable_weights": sc["variable_weights"], "mode": mode}
        if "periods" in sc:
            kw["periods"] = sc["periods"]
        from safepath_core.modes import get_mode
        dims = get_mode(mode).dimension_variables
        if "weights" in cfg:
            # only the mode's dimensions (an override for another mode is merged over the walking weights)
            kw["dimension_weights"] = {d: w for d, w in dict(cfg["weights"]).items() if d in dims}
        # only the mode's dimensions and, in each, the mode's variables
        kw["variable_weights"] = {d: {v: x for v, x in dict(w).items() if v in dims[d]}
                                  for d, w in sc["variable_weights"].items() if d in dims}
        if cfg.get("cycling"):
            kw["cycling"] = dict(cfg["cycling"])
        if sc.get("experimental_variants"):
            # a variant only for the mode's dimensions (a null value removes an inherited walking variant)
            kw["experimental_variants"] = {k: {d: dict(x) for d, x in dict(v).items() if d in dims}
                                           for k, v in sc["experimental_variants"].items() if v}
            kw["experimental_variants"] = {k: v for k, v in kw["experimental_variants"].items() if v}
        if "green_min_share" in sc:
            kw["green_min_share"] = float(sc["green_min_share"])
        if sc.get("lamp_distance_indicator"):
            kw["lamp_indicator"] = LampDistanceIndicator(**_pick(LampDistanceIndicator, sc["lamp_distance_indicator"]))
        return cls(**kw)


@dataclass
class RoutingParams:
    lambda_: float = 1.0
    max_detour_ratio: float = 1.4
    steps_penalty_factor: float = 5.0
    overlap_buffer_m: float = 15.0
    max_overlap_share: float = 0.8
    completeness_threshold: float = 0.5
    neutral_score: float = 50.0
    snap_max_distance_m: float = 50.0
    v01_endpoints: bool = False   # reproduce the v0.1 endpoint defect (regression test only); see graph.py
    mode: str = "walk"            # travel mode (safepath_core.modes)

    @classmethod
    def from_dict(cls, cfg: Mapping[str, Any], mode: str | None = None) -> "RoutingParams":
        """`cfg` holds `routing` (key `lambda` or `lambda_`), `scoring` and optionally `network` and `modes`."""
        mode, cfg = for_mode(cfg, mode)
        r = dict(cfg.get("routing", {}))
        if "lambda" in r:
            r["lambda_"] = r.pop("lambda")
        sc = cfg.get("scoring", {})
        kw = _pick(cls, r)
        kw.update(_pick(cls, {k: sc[k] for k in ("completeness_threshold", "neutral_score") if k in sc}))
        if "snap_max_distance_m" in cfg.get("network", {}):
            kw["snap_max_distance_m"] = cfg["network"]["snap_max_distance_m"]
        kw["mode"] = mode
        return cls(**kw)

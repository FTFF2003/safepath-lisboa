"""The three routes (shortest, best score, most accessible) and route-level scores.

Cost of an edge for the score-based routes:  C_e = L_e * (1 + lambda * (1 - S_e / 100))
  best_score       S_e = overall segment score for the request's weights and period
  most_accessible  S_e = accessibility score; steps excluded (step-free) or multiplied by steps_penalty_factor
Segments with insufficient data (no score, or completeness below the threshold) use the neutral score in the
cost and the route carries a warning. If a route is longer than max_detour_ratio x the shortest, lambda is
halved until it fits (down to lambda / 2^MAX_HALVINGS). Overlap between routes is measured by geometry.
The overall score shown for a route is the length-weighted mean of the same segment scores the cost uses.
"""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np
from shapely.geometry import LineString

from safepath_core.graph import Graph, NoRoute, Path, Searcher, Snap, WalkGraph  # noqa: F401
from safepath_core.modes import get_mode
from safepath_core.normalize import renormalize_weights
from safepath_core.params import RoutingParams
from safepath_core.scoring import ROAD_CLASSES

MAX_HALVINGS = 6


@dataclass
class RouteResult:
    route_type: str
    path: Path
    lambda_requested: float | None = None
    lambda_used: float | None = None
    warnings: list[str] = field(default_factory=list)
    neutral_share: float = 0.0
    steps_excluded: bool = False


# --- segment scores ----------------------------------------------------------------------------------

def is_night(period: str) -> bool:
    return period.startswith("night")


def attr(g: Graph, dim: str, what: str, period: str) -> np.ndarray:
    """Edge attribute for a period: the _day variant (period "day") or an experimental variant <name> (period
    "night_<name>", columns *_<name>) when it exists, else the default (night) one; NaN if absent."""
    suffix = "_day" if period == "day" else ("_" + period[6:] if period.startswith("night_") else None)
    a = g.numeric(f"{dim}_{what}{suffix}") if suffix else None
    if a is None:
        a = g.numeric(f"{dim}_{what}")
    return np.full(g.n_edges, np.nan) if a is None else a


def segment_overall(g: Graph, w: dict[str, float], period: str, threshold: float) -> np.ndarray:
    """Overall score of every edge: weights `w` (renormalized, positive) applied to the dimension scores present,
    renormalized over them. NaN where no dimension has a score or the weighted completeness is below threshold."""
    num = np.zeros(g.n_edges)
    den = np.zeros(g.n_edges)
    comp = np.zeros(g.n_edges)
    for d, wd in w.items():
        s = attr(g, d, "score", period)
        has = ~np.isnan(s)
        num += np.where(has, wd * s, 0.0)
        den += np.where(has, wd, 0.0)
        comp += wd * np.nan_to_num(attr(g, d, "completeness", period))
    with np.errstate(invalid="ignore", divide="ignore"):
        return np.where((den > 0) & (comp >= threshold), num / den, np.nan)


def make_scorer(g: Graph, kind: str, weights: dict[str, float], period: str, p: RoutingParams,
                unavailable=frozenset()) -> np.ndarray:
    """Segment score used in the cost for 'overall' (request weights and period) or 'accessibility';
    NaN = insufficient data."""
    th = p.completeness_threshold
    if kind == "accessibility":
        s = g.numeric("accessibility_score")
        c = g.numeric("accessibility_completeness")
        if s is None:
            return np.full(g.n_edges, np.nan)
        c = np.zeros(g.n_edges) if c is None else np.nan_to_num(c)
        return np.where(~np.isnan(s) & (c >= th), s, np.nan)
    w = renormalize_weights({k: v for k, v in weights.items() if k not in unavailable})
    return segment_overall(g, w, period, th)


def closed_edges(g: Graph, period: str) -> np.ndarray | None:
    """Boolean per edge: closed in this period (areas closed at night), for snapping; None if all open."""
    closed = g.numeric("closed_at_night")
    if not is_night(period) or closed is None or not np.any(closed == 1):
        return None
    return closed == 1


def open_factor(g: Graph, period: str) -> np.ndarray | None:
    """1 where an edge can be walked in this period, NaN where it is closed (areas closed at night); None if all open."""
    closed = g.numeric("closed_at_night")
    if not is_night(period) or closed is None or not np.any(closed == 1):
        return None
    return np.where(closed == 1, np.nan, 1.0)


def cost_factor(g: Graph, score: np.ndarray, lam: float, neutral: float, steps_mode: str | None,
                steps_penalty: float, base: np.ndarray | None = None) -> np.ndarray:
    """Per-edge cost factor (cost = length x factor); NaN excludes the edge. `base` (open_factor) closes edges."""
    sc = np.where(np.isnan(score), neutral, score)
    f = 1 + lam * (1 - sc / 100.0)
    if base is not None:
        f = f * base
    if steps_mode == "exclude":
        f = np.where(g.is_steps, np.nan, f)
    elif steps_mode == "penalty":
        f = np.where(g.is_steps, f * steps_penalty, f)
    return f


def mean_segment_score(path: Path, score: np.ndarray) -> float | None:
    """Length-weighted mean of a per-edge score over the path's edges with sufficient data (non-NaN)."""
    s = score[path.edge_ids]
    L = path.lengths
    m = ~np.isnan(s)
    den = float(L[m].sum())
    return None if den == 0 else float((s[m] * L[m]).sum() / den)


def _neutral_share(path: Path, score: np.ndarray) -> float:
    total = path.length_m or 1.0
    return float(path.lengths[np.isnan(score[path.edge_ids])].sum() / total)


# --- overlap -----------------------------------------------------------------------------------------

def overlap_share(a: LineString, b: LineString, buffer_m: float) -> float:
    """Share of a's length within buffer_m of b."""
    if a.length == 0:
        return 1.0
    return float(a.intersection(b.buffer(buffer_m)).length / a.length)


def mutual_overlap(a: LineString, b: LineString, buffer_m: float) -> float:
    """Routes are 'the same' only when each lies within the other: min of both directions."""
    return min(overlap_share(a, b, buffer_m), overlap_share(b, a, buffer_m))


# --- routes ------------------------------------------------------------------------------------------

def score_route(search: Searcher, shortest: Path, rtype: str, score: np.ndarray, steps_mode: str | None,
                lam0: float, p: RoutingParams, base: np.ndarray | None = None) -> RouteResult:
    """One score-based route with the detour limit (lambda halving) and the score guard."""
    g = search.g
    limit = p.max_detour_ratio * shortest.length_m
    res = RouteResult(rtype, shortest, lambda_requested=lam0, steps_excluded=steps_mode == "exclude")

    def run(lam):
        return search.search(cost_factor(g, score, lam, p.neutral_score, steps_mode, p.steps_penalty_factor, base))

    lam, path = lam0, None
    for i in range(MAX_HALVINGS + 1):
        try:
            path = run(lam)
        except NoRoute:
            path = None
            break
        if path.length_m <= limit + 1e-6:
            break
        lam = lam0 / 2 ** (i + 1)
    if path is None:
        res.warnings.append("No step-free route connects these points." if steps_mode == "exclude"
                            else "No route found with this cost function.")
        res.path, res.lambda_used = shortest, None
    elif path.length_m > limit + 1e-6:
        if steps_mode == "exclude":
            zero = run(0.0)  # cannot fall back to the shortest path (it may contain steps)
            res.path, res.lambda_used = zero, 0.0
            if zero.length_m > limit + 1e-6:
                res.warnings.append(
                    f"The step-free route is {zero.length_m / shortest.length_m:.2f}x the shortest route, "
                    f"above the {p.max_detour_ratio:g}x detour limit, because steps are excluded.")
        else:
            res.path, res.lambda_used = shortest, 0.0
            res.warnings.append(f"No route within the {p.max_detour_ratio:g}x detour limit improves the score; "
                                "the shortest route is used.")
    else:
        res.path, res.lambda_used = path, lam
        if lam < lam0:
            res.warnings.append(f"Lambda lowered from {lam0:g} to {lam:g} to keep the detour within "
                                f"{p.max_detour_ratio:g}x the shortest route.")
    # Score guard: a cheaper route can score lower only through segments costed with the neutral value.
    if steps_mode != "exclude" and res.path is not shortest:
        m_route, m_short = mean_segment_score(res.path, score), mean_segment_score(shortest, score)
        if m_route is not None and m_short is not None and m_route < m_short - 1e-9:
            res.path, res.lambda_used = shortest, 0.0
            res.warnings.append("The score-based route scored below the shortest route on the segments with "
                                "sufficient data (a neutral score was used elsewhere); the shortest route is used.")
    res.neutral_share = _neutral_share(res.path, score)
    if res.neutral_share > 0:
        res.warnings.append(f"{res.neutral_share:.0%} of the length has insufficient data and was given a "
                            f"neutral score ({p.neutral_score:g}) in the cost function.")
    return res


def compute_routes(g: Graph, o: Snap, d: Snap, weights: dict[str, float], period: str, step_free: bool,
                   p: RoutingParams, unavailable=frozenset(), lam: float | None = None,
                   types: tuple[str, ...] = ("best_score", "most_accessible")) -> list[RouteResult]:
    lam0 = p.lambda_ if lam is None else lam
    offered = get_mode(g.mode).route_types
    types = tuple(t for t in types if t in offered)  # a mode offers only its own route types
    search = g.searcher(o, d, p.v01_endpoints)
    base = open_factor(g, period)  # at night, paths in areas closed at night (cemeteries) are left out
    shortest = search.search(base)
    results = [RouteResult("shortest", shortest)]
    # per-edge cost factor of the score routes when the network has one (cycling: walking with the bicycle)
    pen = g.numeric("route_penalty")
    sbase = base if pen is None else (np.where(np.isnan(pen), 1.0, pen) * (1.0 if base is None else base))
    if "best_score" in types:
        results.append(score_route(search, shortest, "best_score",
                                   make_scorer(g, "overall", weights, period, p, unavailable), None, lam0, p, sbase))
    if "most_accessible" in types:
        results.append(score_route(search, shortest, "most_accessible",
                                   make_scorer(g, "accessibility", weights, period, p, unavailable),
                                   "exclude" if step_free else "penalty", lam0, p, sbase))
    return results


def travel_time_min(path: Path, default_speed_kmh: float) -> float:
    """Travel time (minutes): per-edge speeds when the network has them (column speed_kmh, cycling mode), else the
    default speed (walking)."""
    v = path.graph.numeric("speed_kmh")
    if v is None:
        return path.length_m / (default_speed_kmh * 1000 / 60)
    vv = v[path.edge_ids]
    vv = np.where(np.isnan(vv) | (vv <= 0), default_speed_kmh, vv)
    return float((path.lengths / (vv * 1000 / 60)).sum())


def route_scores(path: Path, weights: dict[str, float], threshold: float, unavailable=frozenset(),
                 period: str = "night") -> dict:
    """Dimension scores: length-weighted mean of each dimension along the route. Overall score: length-weighted
    mean of the segments' overall scores (segment_overall), the quantity the best-score cost optimizes."""
    g = path.graph
    L = path.lengths
    total = path.length_m or 1.0
    ids = path.edge_ids
    dimensions = get_mode(g.mode).dimensions
    dims = {}
    for d in dimensions:
        if d in unavailable:
            dims[d] = {"score": None, "completeness": None, "observed_share": None, "scored_share": 0.0}
            continue
        s = attr(g, d, "score", period)[ids]
        has = ~np.isnan(s)
        den = float(L[has].sum())
        num = float((s[has] * L[has]).sum())
        comp = float((np.nan_to_num(attr(g, d, "completeness", period)[ids]) * L).sum())
        obs = float((np.nan_to_num(attr(g, d, "observed_share", period)[ids]) * L).sum())
        dims[d] = {"score": None if den == 0 else num / den, "completeness": comp / total,
                   "observed_share": obs / total, "scored_share": den / total}
    active = {d: w for d, w in weights.items() if d not in unavailable and dims[d]["score"] is not None}
    w = renormalize_weights(active) if any(v > 0 for v in active.values()) else {}
    completeness = sum(w[d] * dims[d]["completeness"] for d in w) if w else 0.0
    seg_w = {d: v for d, v in weights.items() if d not in unavailable and v > 0}
    seg_w = renormalize_weights(seg_w) if seg_w else {}
    overall = mean_segment_score(path, segment_overall(g, seg_w, period, threshold)) if seg_w else None
    reliable = overall is not None and completeness >= threshold
    return {"dimensions": dims, "weights_used": w, "completeness": completeness,
            "overall": overall if reliable else None, "reliable": reliable,
            "unavailable": sorted(set(unavailable) | {d for d in dimensions if dims[d]["score"] is None})}


def composition(path: Path) -> dict:
    """Length on roads, on separately mapped sidewalks and on other pedestrian ways; steps; crossings."""
    g = path.graph
    L = path.lengths
    total = path.length_m or 1.0
    ids = path.edge_ids
    hw = [str(h or "").split(";") for h in g.highway[ids]]
    fw = g.attrs["footway"].astype(object).to_numpy()[ids] if "footway" in g.attrs else np.full(len(ids), None)
    cr = g.attrs["crossing"].astype(object).to_numpy()[ids] if "crossing" in g.attrs else np.full(len(ids), None)
    road = np.array([any(x in ROAD_CLASSES for x in h) for h in hw], dtype=bool)
    steps = np.array(["steps" in h for h in hw], dtype=bool)
    sidewalk = np.array([str(f) == "sidewalk" for f in fw], dtype=bool) & ~road
    crossing = np.array([str(f) == "crossing" or "crossing" in str(c or "") for f, c in zip(fw, cr)], dtype=bool)
    return {
        "road_m": round(float(L[road].sum()), 1),
        "sidewalk_footway_m": round(float(L[sidewalk].sum()), 1),
        "other_pedestrian_m": round(float(L[~road & ~sidewalk].sum()), 1),
        "road_share": round(float(L[road].sum()) / total, 3),
        "steps_m": round(float(L[steps].sum()), 1),
        "steps_segments": int(steps.sum()),
        "crossing_segments": int(crossing.sum()),
        "segments": len(ids),
    }

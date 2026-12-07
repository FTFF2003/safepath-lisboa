from fastapi import APIRouter, HTTPException, Request
from app.api.deps import require_network
from shapely.geometry import mapping

from app import storage
from app.network.service import ModeNotAvailable, OutsideStudyArea, TooFarFromNetwork
from app.routing.alternatives import RouteResult, compute_routes, mutual_overlap, overlap_share
from app.core.core_params import routing_params, scoring_params
from app.routing.describe import composition, explain_shortest, explain_shortest_bike
from app.routing.profiles import climb_m, cycling_summary, elevation_profile
from app.schemas.routes import BikeWeights, Weights
from safepath_core.modes import get_mode
from safepath_core.routing import travel_time_min
from app.routing.paths import NoRoute
from app.routing.scores import NAMES, explain_scores, route_scores
from app.schemas.routes import Route, RouteRequest, RouteResponse, SnappedPoint

router = APIRouter()

LABEL = {"shortest": "Shortest", "best_score": "Best-score", "most_accessible": "Most-accessible"}


def unavailable_dimensions(s) -> set[str]:
    """Dimensions ruled out by the data audit."""
    path = s.resolve(s.audit.summary_file)
    if not path.exists():
        return set()
    summary = storage.read_json(path).get("dimension_summary", {})
    return {d for d, v in summary.items() if not v.get("available", False)}


def _snapped(svc, snap) -> SnappedPoint:
    p = svc.to_geographic(snap.point)
    return SnappedPoint(lat=round(p.y, 6), lon=round(p.x, 6), snap_distance_m=round(snap.distance_m, 1))


def _comparison_text(rtype: str, rr: RouteResult, rs: dict, base_len: float, base_rs: dict | None,
                     same_as: str | None, overlap: float, buffer_m: float,
                     comp: dict | None = None, base_comp: dict | None = None) -> str:
    if same_as:
        text = (f"Effectively the same corridor as the {LABEL[same_as].lower()} route: {overlap:.0%} of each lies "
                f"within {buffer_m:g} m of the other.")
        gain = (None if not base_rs or rs["overall"] is None or base_rs["overall"] is None
                else rs["overall"] - base_rs["overall"])
        if gain is not None and abs(gain) >= 0.5 and comp and base_comp:
            text += (f" It still scores {gain:+.0f} because it uses different segments of that corridor "
                     f"(road segments {base_comp['road_share']:.0%} -> {comp['road_share']:.0%} of the length, "
                     f"e.g. separately mapped sidewalks instead of the road line).")
        return text
    extra = rr.path.length_m - base_len
    parts = [f"{LABEL[rtype]} route: {extra:+.0f} m ({extra / base_len:+.0%}) compared with the shortest."]
    if base_rs and rs and rs["overall"] is not None and base_rs["overall"] is not None:
        parts.append(f"Overall score {rs['overall']:.0f} against {base_rs['overall']:.0f} ({rs['overall'] - base_rs['overall']:+.0f}).")
        gains = {d: rs["dimensions"][d]["score"] - base_rs["dimensions"][d]["score"]
                 for d in rs["dimensions"]
                 if rs["dimensions"][d]["score"] is not None and base_rs["dimensions"][d]["score"] is not None}
        if gains:
            best = max(gains, key=lambda k: gains[k])
            worst = min(gains, key=lambda k: gains[k])
            parts.append(f"Largest gain: {NAMES[best]} ({gains[best]:+.0f}).")
            if gains[worst] < -0.5:
                parts.append(f"Largest loss: {NAMES[worst]} ({gains[worst]:+.0f}).")
    return " ".join(parts)


@router.post("/routes/calculate", response_model=RouteResponse)
def calculate(req: RouteRequest, request: Request) -> RouteResponse:
    svc = require_network(request)
    s = svc.settings
    period = req.period or s.scoring.default_period
    try:
        mode = svc.graph_for(req.mode).mode
    except ModeNotAvailable as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None
    try:
        o = svc.snap(req.origin.lon, req.origin.lat, "Origin", period, mode)
        d = svc.snap(req.destination.lon, req.destination.lat, "Destination", period, mode)
    except (OutsideStudyArea, TooFarFromNetwork) as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None
    if o.point.distance(d.point) < 1.0:
        raise HTTPException(status_code=422, detail="Origin and destination are the same point on the network.")

    bike = mode == "bike"
    if req.weights is not None and isinstance(req.weights, BikeWeights) != bike:
        raise HTTPException(status_code=400, detail=f"The weights do not match the mode '{mode}': use the dimensions "
                            f"{', '.join(get_mode(mode).dimensions)}.")
    if bike:
        weights = req.weights.model_dump() if req.weights else dict(scoring_params(s, "bike").dimension_weights)
        unavailable: set[str] = set()   # the data audit covers the walking dimensions
        rp = routing_params(s, "bike")
    else:
        weights = (req.weights or s.weights).model_dump()
        unavailable = unavailable_dimensions(s)
    scored = getattr(svc, "scored_segments", None) is not None
    if not scored:
        raise HTTPException(status_code=503, detail="Segments are not scored yet. Run scripts/calculate_indicators.py.")
    try:
        results = compute_routes(svc, o, d, weights, period, req.options.step_free, unavailable, mode=mode)
    except NoRoute as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from None

    th, buf, max_ov = s.scoring.completeness_threshold, s.routing.overlap_buffer_m, s.routing.max_overlap_share
    base = results[0]
    base_len = base.path.length_m
    lines = {r.route_type: r.path.line() for r in results}
    scores = {r.route_type: route_scores(r.path, weights, th, unavailable, period) for r in results}

    routes: list[Route] = []
    comps = {r.route_type: composition(r.path) for r in results}
    terrain = svc.terrain()
    for rr in results:
        rtype = rr.route_type
        rs = scores[rtype]
        if bike:  # a dimension with weight 0 (lighting) is not used: no "unavailable" warning for it
            rs = {**rs, "unavailable": [d for d in rs["unavailable"] if weights.get(d, 0) > 0]}
        distance = rr.path.length_m
        duration = (travel_time_min(rr.path, s.cycling.base_speed_kmh) if bike
                    else distance / (s.walking_speed_kmh * 1000 / 60))
        comp = comps[rtype]
        cyc = cycling_summary(rr.path) if bike else None
        score_text, warnings = explain_scores(rs, th)
        warnings = list(rr.warnings) + warnings
        if comp["steps_segments"]:
            warnings.append(f"Route includes {comp['steps_m']:.0f} m of steps.")

        # effectively the same as an earlier route?
        same_as, same_ov = None, 0.0
        overlaps = {}
        for prev in routes:
            ov = mutual_overlap(lines[rtype], lines[prev.route_type], buf)
            overlaps[prev.route_type] = round(ov, 3)
            if same_as is None and ov > max_ov:
                same_as, same_ov = prev.route_type, ov
        # cycling (v0.3): a cycle track beside the carriageway lies in the same corridor but is a different way to
        # ride it; the route is kept as an alternative when its gain reaches the minimum (walking unchanged)
        if bike and same_as and rs["overall"] is not None and scores[same_as]["overall"] is not None                 and rs["overall"] - scores[same_as]["overall"] >= s.routing.min_alternative_gain:
            same_as, same_ov = None, 0.0

        comparison = {}
        if rtype != "shortest":
            b = scores["shortest"]
            comparison = {
                "extra_m": round(distance - base_len, 1),
                "extra_pct": round((distance - base_len) / base_len * 100, 1) if base_len else 0.0,
                "overall_gain": None if rs["overall"] is None or b["overall"] is None else round(rs["overall"] - b["overall"], 1),
                "share_within_shortest": round(overlap_share(lines[rtype], lines["shortest"], buf), 3),
                "mutual_overlap": overlaps,
            }

        # A best-score route that improves the score by less than min_alternative_gain is not an alternative.
        same_reason = "corridor" if same_as else None
        small_gain = None
        if rtype == "best_score" and same_as is None and comparison.get("overall_gain") is not None:
            g = rs["overall"] - scores["shortest"]["overall"]
            if g < s.routing.min_alternative_gain:
                same_as, same_reason, small_gain = "shortest", "small_gain", g

        if rtype == "shortest":
            explanation = ((explain_shortest_bike(distance, duration, cyc) if bike
                            else explain_shortest(distance, duration, comp)) + " " + score_text).strip()
        elif same_reason == "small_gain":
            explanation = (f"Same as the shortest route for practical purposes: the best-score route scores only "
                           f"{small_gain:+.1f} above it for {distance - base_len:+.0f} m, below the "
                           f"{s.routing.min_alternative_gain:g}-point minimum set for presenting an alternative. "
                           "Score differences this small are within the uncertainty of the proxies and estimates "
                           "used, so it is not presented as a better route. " + score_text)
        else:
            explanation = _comparison_text(rtype, rr, rs, base_len, scores[same_as] if same_as else scores["shortest"],
                                           same_as, same_ov, buf, comp, comps[same_as] if same_as else comps["shortest"])
            if rtype == "most_accessible":
                explanation += (" Steps are excluded (step-free option)." if rr.steps_excluded
                                else f" Steps are penalized x{s.routing.steps_penalty_factor:g} in the cost.")
            explanation += " " + score_text

        def dim(name):
            if name not in rs["dimensions"]:   # a walking field on a cycling route
                return None
            v = rs["dimensions"][name]["score"]
            return None if v is None else round(v, 1)

        routes.append(Route(
            route_id=rtype, route_type=rtype,
            distance_m=round(distance, 1), duration_min=round(duration, 1),
            detour_ratio=round(distance / base_len, 3) if base_len else 1.0,
            geometry=mapping(svc.to_geographic(lines[rtype])),
            overall_score=None if rs["overall"] is None else round(rs["overall"], 1),
            perceived_safety_score=dim("perceived_safety"), accessibility_score=dim("accessibility"),
            road_safety_score=dim("road_safety"), comfort_score=dim("comfort"),
            data_completeness=round(rs["completeness"], 3),
            unavailable_dimensions=rs["unavailable"],
            warnings=warnings, explanation=explanation.strip(), composition=comp,
            lambda_used=rr.lambda_used, same_as=same_as, same_reason=same_reason, comparison=comparison,
            mode=mode, dimension_scores={d: dim(d) for d in rs["dimensions"]}, climb_m=climb_m(rr.path),
            elevation_profile=elevation_profile(rr.path, terrain), cycling=cyc,
        ))

    if bike:
        notes = ["Cycling mode: NÃO VALIDADO. Network rules, scores, weights and speeds are illustrative.",
                 f"Duration: {s.cycling.base_speed_kmh:g} km/h on the flat, slower uphill and on setts; "
                 f"{s.cycling.dismount_speed_kmh:g} km/h where the bicycle must be walked.",
                 f"Score-based routes use C = L x (1 + lambda x (1 - S/100)) with lambda {rp.lambda_:g} and a "
                 f"maximum detour of {rp.max_detour_ratio:g}x the shortest route."]
    else:
        notes = [f"Duration assumes a walking speed of {s.walking_speed_kmh:g} km/h.",
                 f"Score-based routes use C = L x (1 + lambda x (1 - S/100)) with lambda {s.routing.lambda_:g} and a "
                 f"maximum detour of {s.routing.max_detour_ratio:g}x the shortest route."]
    notes += [
             f"A best-score route is presented as an alternative only if it scores at least "
             f"{s.routing.min_alternative_gain:g} points above the shortest route.",
             "Weights are illustrative starting values, not validated constants.",
             "Scores are analytical indicators based on available data and do not guarantee personal safety."]
    return RouteResponse(mode=mode, period=period, origin=_snapped(svc, o), destination=_snapped(svc, d), routes=routes, notes=notes)

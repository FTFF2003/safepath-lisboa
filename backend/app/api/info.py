"""Read-only information endpoints: config, network statistics, data sources."""

from fastapi import APIRouter, Request
from app.api.deps import require_network
from shapely.geometry import mapping

from safepath_core.modes import get_mode

from app.api.gira import gira_info

from app import storage

router = APIRouter()

DIMENSIONS = get_mode("walk").dimensions


def _audit(s) -> dict | None:
    path = s.resolve(s.audit.summary_file)
    return storage.read_json(path) if path.exists() else None


DIM_LABELS = {"perceived_safety": "Perceived safety", "accessibility": "Accessibility", "road_safety": "Road safety",
              "comfort": "Environmental comfort", "cycling_infrastructure": "Cycling infrastructure", "slope": "Slope",
              "surface": "Surface"}


def _mode_info(s, m: str) -> dict:
    """A travel mode for the interface: its dimensions (the sliders), default weights, lambda, speed, validation."""
    from app.core.core_params import routing_params, scoring_params
    mode = get_mode(m)
    sp, rp = scoring_params(s, m), routing_params(s, m)
    # lighting has weight 0 in both modes (not validated): no slider for a dimension made only of lighting
    dims = [d for d in mode.dimensions if not (m == "bike" and d == "perceived_safety")]
    return {"id": m, "label": mode.label, "default": m == s.modes.default, "validated": mode.validated,
            "dimensions": [{"id": d, "label": DIM_LABELS.get(d, d)} for d in dims],
            # as percentages of their total (the sliders' scale)
            "default_weights": {d: round(100 * float(sp.dimension_weights.get(d, 0))
                                         / (sum(float(sp.dimension_weights.get(x, 0)) for x in dims) or 1), 1)
                                for d in dims},
            "lambda": rp.lambda_, "max_detour_ratio": rp.max_detour_ratio,
            "speed_kmh": s.cycling.base_speed_kmh if m == "bike" else s.walking_speed_kmh,
            "route_types": ["shortest", *mode.route_types]}


@router.get("/config")
def config(request: Request) -> dict:
    svc = require_network(request)
    s = svc.settings
    b = svc.boundary_wgs84
    c = b.centroid
    audit = _audit(s)
    dims = (audit or {}).get("dimension_summary", {})
    net = getattr(svc, "network_area_wgs84", None)
    return {
        "study_area": {"name": s.study_area.place_name, "boundary": mapping(b),
                       "center": {"lat": c.y, "lon": c.x}, "bounds": list(b.bounds),
                       "network_area": None if net is None else mapping(net),
                       "network_buffer_m": s.study_area.network_buffer_m},
        "default_weights": s.weights.model_dump(),
        "modes": [_mode_info(s, m) for m in s.modes.enabled if m in getattr(svc, "graphs", {})],
        "default_mode": s.modes.default,
        "gira": gira_info(svc) if svc is not None else None,   # v0.3 GIRA (not validated)
        "weights_note": "Illustrative starting values, not validated constants.",
        "dimensions": [{"id": d, "available": bool(dims.get(d, {}).get("available", False)),
                        "variables": dims.get(d, {}).get("variables_used", []),
                        "proxy_only": bool(dims.get(d, {}).get("proxy_only", False))} for d in DIMENSIONS],
        "walking_speed_kmh": s.walking_speed_kmh,
        "snap_max_distance_m": s.network.snap_max_distance_m,
        "basemap": {"provider": s.basemap.provider, **s.basemap.active.model_dump()},
        "basemaps": [{"id": k, **p.model_dump()} for k, p in s.basemap.providers.items()
                     if p.selectable or k == s.basemap.provider],
        "default_period": s.scoring.default_period,
        "segments_scored": getattr(svc, "scored_segments", None) is not None,
        "completeness_threshold": s.scoring.completeness_threshold,
        "profile": s.profile,
        "segments_min_zoom": s.api.segments_min_zoom,
        "segments_full_max": s.api.segments_full_max,
        "segments_count": None if getattr(svc, "scored_segments", None) is None else len(svc.scored_segments),
        "has_parishes": getattr(svc, "parishes", None) is not None,
        "lamp_indicator": s.scoring.lamp_distance_indicator.model_dump(),
        "disclaimer": "Scores depend on the chosen weights and on available data, and do not guarantee personal safety.",
    }


@router.get("/network/statistics")
def statistics(request: Request) -> dict:
    svc = require_network(request)
    s = svc.settings
    meta = storage.read_json(s.resolve(s.network.metadata_file))
    audit = _audit(s)
    return {
        "acquired_utc": meta["acquired_utc"],
        "nodes": svc.graph.n_nodes,
        "directed_edges": svc.graph.n_edges,
        "crs": s.crs.projected,
        "validation": meta["validation"],
        "audit": None if audit is None else {
            "network": audit["network"],
            "dimension_summary": audit["dimension_summary"],
            "dimensions": audit["dimensions"],
        },
    }


@router.get("/data/sources")
def sources(request: Request) -> dict:
    s = require_network(request).settings
    meta = storage.read_json(s.resolve(s.network.metadata_file))
    acq_path = s.resolve(s.external.cml_trees.raw_dir).parent / "acquisition.json"
    acq = storage.read_json(acq_path) if acq_path.exists() else {}
    lighting, trees = acq.get("lighting", {}), acq.get("trees", {})
    return {"sources": [
        {"name": "OpenStreetMap", "use": "pedestrian network, tags, crossings, shops, amenities, parks",
         "licence": meta["licence"], "acquired": meta["acquired_utc"], "url": "https://www.openstreetmap.org"},
        {"name": lighting.get("dataset"), "use": "public lighting (perceived safety)",
         "licence": lighting.get("licence"), "data_date": lighting.get("data_date"),
         "url": "Lisboa Aberta (downloaded manually)"},
        {"name": trees.get("dataset"), "use": "live trees (comfort, shade proxy)",
         "licence": "CC0 (CM Lisboa; credit requested; not homologated cartography)",
         "acquired": trees.get("accessed_utc"), "data_date": trees.get("data_last_edit_utc"),
         "url": trees.get("item_url")},
    ], "details": "documentation/data_sources.md"}

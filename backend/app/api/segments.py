"""Scored segments for the map.

GET /api/segments?bbox=minlon,minlat,maxlon,maxlat&zoom=z
    Segments intersecting the box, with slim properties (scores, completeness, distance to public lamps,
    setting, parish). Only from api.segments_min_zoom (15); below it the map shows the city view.
GET /api/segments                  (no bbox) the whole network with the v0.1 properties, only for small
                                   networks (Areeiro); used by the v0.1 interface
GET /api/segments/{segment_id}     every variable of one segment (raw value, score, label), on click
"""

from __future__ import annotations

import json
import math

import numpy as np
import shapely
from fastapi import APIRouter, HTTPException, Query, Request, Response

from app.api.deps import require_network

router = APIRouter()

ROUND = 3
# v0.1 properties of the whole-network layer (no bbox)
FULL_PROPS = ["u", "v", "highway", "name", "length_m", "overall_default", "completeness_default",
              "overall_default_day", "completeness_default_day", "perceived_safety_score_day",
              "perceived_safety_completeness_day", "perceived_safety_observed_share_day",
              *[f"{d}_{w}" for w in ("score", "completeness", "observed_share")
                for d in ("perceived_safety", "accessibility", "road_safety", "comfort")],
              "lamp_distance_raw", "lamp_distance_label", "lamp_density_raw", "activity_raw", "activity_label",
              "pedestrian_infrastructure_raw", "pedestrian_infrastructure_label", "surface_raw", "surface_label",
              "steps_raw", "slope_raw", "slope_label", "grade_max10_pct", "kerbs_raw", "kerbs_label", "crossing_type_raw", "crossing_type_label",
              "traffic_exposure_raw", "traffic_exposure_label", "maxspeed_raw", "maxspeed_label",
              "lanes_raw", "lanes_label", "trees_raw", "trees_label", "parks_raw", "osm_lit"]


def _store(request: Request):
    svc = require_network(request)
    seg = getattr(svc, "scored_segments", None)
    if seg is None:
        raise HTTPException(status_code=503, detail="Segments are not scored yet. Run scripts/calculate_indicators.py.")
    return svc, seg


def _clean(v):
    if v is None:
        return None
    if isinstance(v, (float, np.floating)):
        return None if math.isnan(v) else round(float(v), ROUND)
    if isinstance(v, (np.integer,)):
        return int(v)
    if isinstance(v, (np.bool_,)):
        return bool(v)
    return v


def _features(store, idx: np.ndarray, frame=None, columns=None) -> dict:
    f = store.frame if frame is None else frame
    columns = store.columns if columns is None else columns
    geoms = store.frame.geometry.values[idx]
    coords = np.round(shapely.get_coordinates(geoms), 6)
    counts = shapely.get_num_coordinates(geoms)
    props = {c: f[c].to_numpy()[idx] for c in columns}
    feats, k = [], 0
    for j, i in enumerate(idx):
        n = int(counts[j])
        feats.append({"type": "Feature", "id": int(i), "geometry": {"type": "LineString",
                      "coordinates": coords[k:k + n].tolist()},
                      "properties": {"id": int(i), **{c: _clean(props[c][j]) for c in columns}}})
        k += n
    # serialized here: FastAPI's generic encoder is slow for thousands of features
    return Response(json.dumps({"type": "FeatureCollection", "features": feats}, separators=(",", ":")),
                    media_type="application/json")


@router.get("/segments")
def segments(request: Request, bbox: str | None = Query(None, description="minlon,minlat,maxlon,maxlat (WGS84)"),
             zoom: float | None = Query(None, ge=0, le=24)):
    svc, store = _store(request)
    a = svc.settings.api
    if bbox is None:
        if len(store) > a.segments_full_max:
            raise HTTPException(status_code=400, detail=f"This network has {len(store)} segments: request them by "
                                f"bounding box (bbox=minlon,minlat,maxlon,maxlat&zoom=z, zoom >= {a.segments_min_zoom:g}).")
        det = store.details()
        return _features(store, np.arange(len(store)), det, [c for c in FULL_PROPS if c in det.columns])
    try:
        minx, miny, maxx, maxy = (float(x) for x in bbox.split(","))
    except ValueError:
        raise HTTPException(status_code=422, detail="bbox must be minlon,minlat,maxlon,maxlat") from None
    if not (minx < maxx and miny < maxy):
        raise HTTPException(status_code=422, detail="bbox must be minlon,minlat,maxlon,maxlat with min < max")
    if zoom is None or zoom < a.segments_min_zoom:
        raise HTTPException(status_code=400, detail=f"Segments are shown from zoom {a.segments_min_zoom:g}; "
                            "below it use the city view.")
    idx = store.in_bbox(minx, miny, maxx, maxy)
    if len(idx) > a.segments_max_features:
        raise HTTPException(status_code=400, detail=f"{len(idx)} segments in this box (maximum "
                            f"{a.segments_max_features}): zoom in.")
    body = '{"type":"FeatureCollection","features":[' + ",".join(store.feature_json[idx]) + "]}"
    return Response(body, media_type="application/json")


@router.get("/segments/{segment_id}")
def segment_detail(segment_id: int, request: Request):
    _, store = _store(request)
    if not 0 <= segment_id < len(store):
        raise HTTPException(status_code=404, detail="No segment with this id.")
    row = store.details().iloc[segment_id]
    return {"id": segment_id, "properties": {k: _clean(v) for k, v in row.items()}}

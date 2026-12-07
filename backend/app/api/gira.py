"""GIRA endpoints (v0.3, not validated): walk + shared bicycle + walk trips, and the stations layer.

Separate from /routes/calculate, so the walking and cycling routes are untouched. Stations: OpenStreetMap (ODbL),
locations only; stations checked as out of service (gira.disabled_stations) are not used by the trips and are shown
on the layer as such.
"""

from __future__ import annotations

from typing import Literal

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, ConfigDict
from shapely.geometry import Point, mapping

from app import storage
from app.api.deps import require_network
from app.core.core_params import scoring_params
from app.network.service import ModeNotAvailable, OutsideStudyArea, TooFarFromNetwork
from app.routing.gira import gira_trip, load_stations
from app.schemas.routes import BikeWeights, LonLat, SnappedPoint

router = APIRouter()


class GiraRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    origin: LonLat
    destination: LonLat
    electric: bool | None = None                    # None -> gira.electric_default ("Elétrica")
    weights: BikeWeights | None = None              # cycling weights for the ride; None -> the cycling defaults
    period: Literal["day", "night"] | None = None


def gira_info(svc) -> dict | None:
    """What the interface needs to offer GIRA trips (None when not available)."""
    if "bike" not in getattr(svc, "graphs", {}):
        return None
    loaded = load_stations(svc)
    if loaded is None:
        return None
    _, meta = loaded
    g = svc.settings.gira
    return {"available": True, "validated": False, "electric_default": g.electric_default, "max_walk_m": g.max_walk_m,
            "data_date": meta["data_date"], "attribution": meta["attribution"], "count": meta["count"],
            "in_service": meta["in_service"], "open_from": g.open_from, "open_until": g.open_until,
            "availability_note": g.availability_note}


def _require(request: Request):
    svc = require_network(request)
    try:
        svc.graph_for("bike")
    except ModeNotAvailable as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from None
    loaded = load_stations(svc)
    if loaded is None:
        raise HTTPException(status_code=503, detail="GIRA stations not prepared (scripts/fetch_gira_stations.py).")
    return svc, loaded


@router.get("/gira/stations")
def stations(request: Request) -> dict:
    """All stations (in service and checked as out of service), WGS84."""
    svc, (_, meta) = _require(request)
    s = svc.settings
    df = storage.read_layer(s.resolve(s.gira.stations_file), "stations")
    off = {d["ref"]: d for d in meta["disabled"]}
    feats = []
    for r in df.itertuples():
        p = svc.to_geographic(r.geometry)
        sid = str(r.station_id)
        d = off.get(sid)
        feats.append({"type": "Feature", "geometry": {"type": "Point", "coordinates": [round(p.x, 6), round(p.y, 6)]},
                      "properties": {"id": sid, "name": str(r.name), "in_service": d is None,
                                     "note": None if d is None else f"Fora de serviço: {d['note']} ({d['checked']})"}})
    return {"type": "FeatureCollection", "features": feats, "validated": False, **{k: v for k, v in meta.items()
            if k in ("data_date", "attribution", "count", "in_service")},
            "opening_hours": f"{s.gira.open_from}–{s.gira.open_until}", "availability_note": s.gira.availability_note}


def _station(svc, st, k: int | None, dist_m: float | None = None) -> dict | None:
    if k is None:
        return None
    p = svc.to_geographic(Point(st.x[k], st.y[k]))
    out = {"id": str(st.ids[k]), "name": str(st.names[k]), "lat": round(p.y, 6), "lon": round(p.x, 6)}
    if dist_m is not None:
        out["walk_m"] = round(dist_m, 0)
    return out


@router.post("/gira/trip")
def trip(req: GiraRequest, request: Request) -> dict:
    svc, (st, meta) = _require(request)
    s = svc.settings
    period = req.period or s.scoring.default_period
    try:
        o = svc.snap(req.origin.lon, req.origin.lat, "Origin", period, "walk")
        d = svc.snap(req.destination.lon, req.destination.lat, "Destination", period, "walk")
    except (OutsideStudyArea, TooFarFromNetwork) as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None
    if o.point.distance(d.point) < 1.0:
        raise HTTPException(status_code=422, detail="Origin and destination are the same point on the network.")
    weights = req.weights.model_dump() if req.weights else dict(scoring_params(s, "bike").dimension_weights)
    electric = s.gira.electric_default if req.electric is None else req.electric
    tr = gira_trip(svc, o, d, weights, electric, period)
    wspeed = s.walking_speed_kmh * 1000 / 60
    parts = []
    if tr.status == "ok":
        for name, path, metres, minutes in (("walk", tr.walk1, tr.walk1_m, tr.walk1_m / wspeed),
                                            ("bike", tr.bike, tr.bike.length_m, tr.bike_min),
                                            ("walk", tr.walk2, tr.walk2_m, tr.walk2_m / wspeed)):
            parts.append({"part": name, "geometry": mapping(svc.to_geographic(path.line())),
                          "distance_m": round(metres, 1), "duration_min": round(minutes, 1)})

    def snapped(sn) -> dict:
        p = svc.to_geographic(sn.point)
        return SnappedPoint(lat=round(p.y, 6), lon=round(p.x, 6), snap_distance_m=round(sn.distance_m, 1)).model_dump()

    g = s.gira
    return {
        "status": tr.status, "worth": tr.worth, "reason": tr.reason, "electric": tr.electric, "validated": False,
        "origin": snapped(o), "destination": snapped(d),
        "start_station": _station(svc, st, tr.start), "end_station": _station(svc, st, tr.end),
        "nearest_start": _station(svc, st, tr.nearest_start, tr.nearest_start_m),
        "nearest_end": _station(svc, st, tr.nearest_end, tr.nearest_end_m),
        "parts": parts,
        "walk_m": round(tr.walk1_m + tr.walk2_m, 1), "link_m": round(tr.link_m, 1), "walk_min": round(tr.walk_min, 1),
        "bike_m": round(tr.bike.length_m, 1) if tr.bike is not None else 0.0, "bike_min": round(tr.bike_min, 1),
        "dock_min": round(tr.dock_min, 1), "total_min": round(tr.total_min, 1),
        "walking_only_m": round(tr.walking_only_m, 1), "walking_only_min": round(tr.walking_only_min, 1),
        "saving_min": round(tr.saving_min, 1), "saving_share": round(tr.saving_share, 3),
        "max_walk_m": g.max_walk_m, "min_saving_min": g.min_saving_min, "min_saving_share": g.min_saving_share,
        "data_date": meta["data_date"], "attribution": meta["attribution"],
        "opening_hours": {"open_from": g.open_from, "open_until": g.open_until},
        "availability_note": g.availability_note,
        "notes": [
            "GIRA trips: NÃO VALIDADO. Walking minutes weigh "
            f"x{g.walk_factor:g} in the choice of stations; {g.pickup_min:g} + {g.return_min:g} min at the docks; the "
            f"walk includes the station ↔ street links. Worth it only if it saves at least {g.min_saving_min:g} min "
            f"and {g.min_saving_share:.0%} of the time of walking the whole way.",
            f"Stations: locations only ({meta['in_service']} in service; data of {meta['data_date']}). "
            f"{g.availability_note}",
            f"GIRA stations are closed from {g.open_until} to {g.open_from}.",
            f"Ride speed: {'electric' if tr.electric else 'classic'} bicycle "
            f"({s.cycling.ebike_base_speed_kmh if tr.electric else s.cycling.base_speed_kmh:g} km/h on the flat, slower uphill).",
        ],
    }

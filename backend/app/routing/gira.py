"""GIRA trips (v0.3) with the application's settings: stations from gira.stations_file, parameters from `gira`."""

from __future__ import annotations

import json

import numpy as np

from safepath_core.gira import GiraParams, GiraTrip, Stations, plan_gira

from app import storage
from app.core.core_params import routing_params
from app.network.service import NetworkService, Snap


def load_stations(svc: NetworkService) -> tuple[Stations, dict] | None:
    """Stations in service attached to both networks (scripts/fetch_gira_stations.py) and their metadata; cached on the
    service. Stations in gira.disabled_stations are left out of the routes (meta["disabled"] lists them, for the
    stations layer). None when the file is missing."""
    cached = getattr(svc, "_gira", None)
    if cached is not None:
        return cached
    s = svc.settings
    f = s.resolve(s.gira.stations_file)
    if not f.exists():
        return None
    df = storage.read_layer(f, "stations")
    disabled = {d.ref: d for d in s.gira.disabled_stations}
    off = df["station_id"].astype(str).isin(disabled).to_numpy()
    on = df[~off]
    st = Stations(ids=on["station_id"].astype(str).to_numpy(), names=on["name"].astype(str).to_numpy(),
                  x=on.geometry.x.to_numpy(), y=on.geometry.y.to_numpy(),
                  walk_node=on["walk_node"].to_numpy(dtype=np.int64), bike_node=on["bike_node"].to_numpy(dtype=np.int64),
                  walk_link_m=on["walk_snap_m"].to_numpy(dtype=float), bike_link_m=on["bike_snap_m"].to_numpy(dtype=float))
    acq = s.resolve(s.gira.raw_dir) / "acquisition.json"
    data_date = ""
    if acq.exists():
        data_date = str(json.loads(acq.read_text(encoding="utf-8")).get("osm_data_timestamp", ""))[:10]
    meta = {"data_date": data_date, "count": int(len(df)), "in_service": int(len(on)),
            "disabled": [{"ref": r, "name": disabled[r].name, "checked": disabled[r].checked, "note": disabled[r].note}
                         for r in df["station_id"].astype(str)[off]],
            "opening_hours": f"{s.gira.open_from}-{s.gira.open_until}", "attribution": s.gira.attribution}
    svc._gira = (st, meta)
    return svc._gira


def gira_params(svc: NetworkService) -> GiraParams:
    g = svc.settings.gira
    return GiraParams(candidates=g.candidates, max_walk_m=g.max_walk_m, walk_factor=g.walk_factor,
                      pickup_min=g.pickup_min, return_min=g.return_min, min_saving_min=g.min_saving_min,
                      min_saving_share=g.min_saving_share, walk_speed_kmh=svc.settings.walking_speed_kmh)


def gira_trip(svc: NetworkService, o: Snap, d: Snap, weights: dict, electric: bool, period: str = "night") -> GiraTrip:
    """o and d snapped on the walking graph."""
    loaded = load_stations(svc)
    if loaded is None:
        raise FileNotFoundError("GIRA stations not prepared (scripts/fetch_gira_stations.py)")
    st, _ = loaded
    return plan_gira(svc.graphs["walk"], svc.graphs["bike"], o, d, st, weights, gira_params(svc),
                     routing_params(svc.settings, "bike"), electric, period)

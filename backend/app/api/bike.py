"""Cycling-mode endpoints (v0.3 Phase 5, not validated): the cycling network layer of the interface."""

from __future__ import annotations

import numpy as np
import shapely
from fastapi import APIRouter, HTTPException, Request

from app.api.deps import require_network
from app.network.service import ModeNotAvailable

router = APIRouter()

# classes drawn on the map ("rede ciclável"); the others (roads, minor streets) are not cycling infrastructure
CLASSES = ["segregated", "shared_path", "painted_lane", "shared_calm"]


@router.get("/bike/network")
def bike_network(request: Request) -> dict:
    """Cycling infrastructure of the cycling network, one feature per street piece (both directions merged, the best
    class kept), WGS84, simplified to 1 m. Built once and cached."""
    svc = require_network(request)
    try:
        g = svc.graph_for("bike")
    except ModeNotAvailable as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from None
    cached = getattr(svc, "_bike_network_fc", None)
    if cached is not None:
        return cached
    infra = g.attrs["cycle_infrastructure_raw"].fillna("").astype(str).to_numpy()
    rank = {c: i for i, c in enumerate(reversed(CLASSES))}
    keep = np.flatnonzero(np.isin(infra, CLASSES))
    best: dict[tuple[int, int], int] = {}
    for i in keep:
        k = (min(g.src[i], g.dst[i]), max(g.src[i], g.dst[i]))
        if k not in best or rank[infra[i]] > rank[infra[best[k]]]:
            best[k] = i
    idx = np.array(sorted(best.values()), dtype=int)
    lines = shapely.simplify(g.lines[idx], 1.0) if len(idx) else np.array([])
    geo = [svc.to_geographic(line) for line in lines]
    feats = [{"type": "Feature", "properties": {"class": infra[i]},
              "geometry": {"type": "LineString",
                           "coordinates": [[round(x, 6), round(y, 6)] for x, y in gg.coords]}}
             for i, gg in zip(idx, geo)]
    fc = {"type": "FeatureCollection", "features": feats, "validated": False,
          "classes": CLASSES}
    svc._bike_network_fc = fc
    return fc

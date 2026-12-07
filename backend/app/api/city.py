"""City view: statistics by parish and the segments without nearby public lamps of the whole city.

GET /api/parishes        parish polygons (simplified) with length-weighted mean scores and completeness by
                         dimension (night and day), shares of street / green-path length without nearby public
                         lamps, warnings
GET /api/lighting/far    every segment in the category "sem candeeiros públicos próximos" (mean distance to the
                         nearest CML lamp above the threshold), with its setting (street or green-area path)
"""

from __future__ import annotations

import json
import math

import numpy as np
import pandas as pd
import shapely
from fastapi import APIRouter, HTTPException, Request, Response

from app import storage
from app.api.deps import require_network

router = APIRouter()

DIMS = ("perceived_safety", "accessibility", "road_safety", "comfort")
OUTSIDE = "(outside municipality)"
LOW_COMPLETENESS = 0.65  # a parish whose mean completeness in any dimension is below this gets a warning

_cache: dict[str, str] = {}


def _store(request: Request):
    svc = require_network(request)
    store = getattr(svc, "scored_segments", None)
    if store is None:
        raise HTTPException(status_code=503, detail="Segments are not scored yet. Run scripts/calculate_indicators.py.")
    if svc.parishes is None or "parish" not in store.frame.columns:
        raise HTTPException(status_code=404, detail="This profile has no parishes (city view is for the lisboa profile).")
    return svc, store


def _num(v, nd=1):
    return None if v is None or (isinstance(v, float) and math.isnan(v)) else round(float(v), nd)


def _lighting_check(svc) -> dict:
    p = svc.settings.resolve(svc.settings.scoring.scored_file).with_name("lighting_check.json")
    return storage.read_json(p) if p.exists() else {}


def parish_stats(svc, store) -> list[dict]:
    f = store.frame
    L = f["length_m"].astype(float).to_numpy()
    far = pd.to_numeric(f["no_lamps_nearby"], errors="coerce").to_numpy() == 1
    dist = pd.to_numeric(f["lamp_distance_raw"], errors="coerce").to_numpy()
    masked = pd.to_numeric(f["lighting_masked"], errors="coerce").fillna(0).to_numpy() == 1
    st = (f["setting"] == "street").to_numpy()
    gr = (f["setting"] == "green_area_path").to_numpy()
    check = _lighting_check(svc)
    suspect = set(check.get("suspect_parishes", [])) if not check.get("verified") else set()
    note = check.get("suspect_note", "a confirmar: possível falha no inventário")
    out = []
    for name in sorted(svc.parishes["freguesia"]):
        m = (f["parish"] == name).to_numpy()
        Lm = L[m]

        def lw(col):
            v = pd.to_numeric(f.loc[m, col], errors="coerce").to_numpy()
            ok = ~np.isnan(v)
            return None if Lm[ok].sum() == 0 else float((v[ok] * Lm[ok]).sum() / Lm[ok].sum())
        r = {"parish": name, "km": round(float(Lm.sum()) / 1000, 1)}
        for d in DIMS:
            r[f"{d}_score"] = _num(lw(f"{d}_score"))
            r[f"{d}_completeness"] = _num(lw(f"{d}_completeness"), 3)
        r["perceived_safety_score_day"] = _num(lw("perceived_safety_score_day"))
        r["perceived_safety_completeness_day"] = _num(lw("perceived_safety_completeness_day"), 3)
        for c in ("overall_default", "overall_default_day"):
            r[c] = _num(lw(c))
        for c in ("completeness_default", "completeness_default_day"):
            r[c] = _num(lw(c), 3)
        ks, kg = float(L[m & st].sum()), float(L[m & gr].sum())
        r["street_km"], r["green_km"] = round(ks / 1000, 1), round(kg / 1000, 1)
        r["no_lamps_street_share"] = _num(L[m & st & far].sum() / ks, 3) if ks else None
        r["no_lamps_green_share"] = _num(L[m & gr & far].sum() / kg, 3) if kg else None
        r["unmanaged_street_share"] = _num(L[m & st & masked].sum() / ks, 3) if ks else None
        dd = dist[m & st & ~np.isnan(dist)]
        ll = L[m & st & ~np.isnan(dist)]
        if len(dd):  # length-weighted median distance of the streets to the nearest CML lamp (description only)
            o = np.argsort(dd)
            r["median_lamp_distance_m"] = _num(dd[o][np.searchsorted(np.cumsum(ll[o]) / ll.sum(), 0.5)], 1)
        else:
            r["median_lamp_distance_m"] = None
        r["lamp_data_street_share"] = _num(ll.sum() / ks, 3) if ks else None
        low = [d for d in DIMS if (r[f"{d}_completeness"] or 0) < LOW_COMPLETENESS]
        r["low_completeness_dimensions"] = low
        r["warning"] = (f"Low data completeness ({', '.join(d.replace('_', ' ') for d in low)}): treat scores with "
                        "caution.") if low else None
        r["lighting_note"] = note if name in suspect else None
        out.append(r)
    return out


@router.get("/parishes")
def parishes(request: Request):
    svc, store = _store(request)
    if "parishes" not in _cache:
        stats = {r["parish"]: r for r in parish_stats(svc, store)}
        feats = []
        for name, geom in zip(svc.parishes["freguesia"], svc.parishes.geometry.values):
            g = shapely.set_precision(shapely.simplify(geom, 0.00005), 1e-6)
            feats.append({"type": "Feature", "properties": stats.get(name, {"parish": name}),
                          "geometry": json.loads(shapely.to_geojson(g))})
        _cache["parishes"] = json.dumps({"type": "FeatureCollection", "features": feats,
                                         "lamp_indicator": svc.settings.scoring.lamp_distance_indicator.model_dump(),
                                         "indicator_status": svc.settings.scoring.lamp_distance_indicator.status,
                                         "low_completeness": LOW_COMPLETENESS}, separators=(",", ":"))
    return Response(_cache["parishes"], media_type="application/json")


@router.get("/lighting/far")
def far_from_lamps(request: Request):
    svc, store = _store(request)
    if not svc.settings.scoring.lamp_distance_indicator.show_category:
        raise HTTPException(status_code=404, detail="The category is not shown: the indicator was not validated "
                            "(third manual check, 2026-11-26).")
    if "far" not in _cache:
        f = store.frame
        ld = pd.to_numeric(f["lamp_distance_raw"], errors="coerce").to_numpy()
        far = pd.to_numeric(f["no_lamps_nearby"], errors="coerce").to_numpy() == 1
        idx = np.flatnonzero(far & f["setting"].isin(["street", "green_area_path"]).to_numpy())
        geoms = shapely.set_precision(shapely.simplify(f.geometry.values[idx], 0.00002), 1e-5)
        feats = [{"type": "Feature", "id": int(i), "geometry": json.loads(shapely.to_geojson(g)),
                  "properties": {"id": int(i), "setting": f["setting"].iat[i], "parish": f["parish"].iat[i],
                                 "lamp_distance_raw": _num(ld[i])}}
                 for i, g in zip(idx, geoms)]
        _cache["far"] = json.dumps({"type": "FeatureCollection", "features": feats,
                                    "lamp_indicator": svc.settings.scoring.lamp_distance_indicator.model_dump()},
                                    separators=(",", ":"))
    return Response(_cache["far"], media_type="application/json")

"""Acquire the cycling data for the v0.3 audit (Phase 1): CML "Rede Ciclável" and OSM cycling tags.

    python scripts/fetch_cycling_data.py

1. CML "Rede Ciclável" (ArcGIS FeatureServer "Ciclovias", owner geodados_CML): all features, paginated; every response
   page saved verbatim in data/<profile>/raw/cml/rede_ciclavel/, with the item's licence text and edit date in
   acquisition.json.
2. OSM ways with cycling tags inside the network area (one Overpass query per tag key, with retries): highway=cycleway,
   cycleway, cycleway:left/right/both, bicycle, oneway:bicycle, plus railway=tram (tram rails as a surface hazard).
Output: data/<profile>/processed/cycling.gpkg, layers `cml_cycleway` and `osm_cycling` (EPSG:3763). Nothing else changes.
"""

from __future__ import annotations

import json
import time
from datetime import datetime, timezone
from pathlib import Path

import _bootstrap  # noqa: F401
import geopandas as gpd
import osmnx as ox
import pandas as pd
import requests

from app import storage
from app.core.config import get_settings
from app.network.build import configure_osmnx

SERVICE = "https://services.arcgis.com/1dSrzEWVQn5kHHyK/arcgis/rest/services/Ciclovias/FeatureServer"
HEADERS = {"User-Agent": "safepath-test-app/0.3"}
OSM_KEYS = ["highway=cycleway", "cycleway", "cycleway:left", "cycleway:right", "cycleway:both", "bicycle",
            "oneway:bicycle", "railway=tram"]
OSM_COLS = ["highway", "name", "cycleway", "cycleway:left", "cycleway:right", "cycleway:both", "bicycle", "foot",
            "oneway", "oneway:bicycle", "segregated", "surface", "smoothness", "maxspeed", "railway", "busway",
            "lanes", "width"]


def get_json(url, params, tries=4):
    for k in range(tries):
        try:
            r = requests.get(url, params=params, headers=HEADERS, timeout=120)
            r.raise_for_status()
            return r.json()
        except Exception as exc:  # noqa: BLE001
            if k == tries - 1:
                raise
            print(f"  request failed ({type(exc).__name__}); retrying in 20 s", flush=True)
            time.sleep(20)


def fetch_cml(s, raw_dir: Path) -> gpd.GeoDataFrame:
    raw_dir.mkdir(parents=True, exist_ok=True)
    meta = get_json(SERVICE, {"f": "json"})
    item_id = meta.get("serviceItemId")
    item = get_json(f"https://www.arcgis.com/sharing/rest/content/items/{item_id}", {"f": "json"}) if item_id else {}
    layer = get_json(f"{SERVICE}/0", {"f": "json"})
    page_size = int(layer.get("maxRecordCount") or 1000)
    frames, offset, page = [], 0, 0
    while True:
        data = get_json(f"{SERVICE}/0/query", {"where": "1=1", "outFields": "*", "outSR": 4326, "f": "geojson",
                                               "resultOffset": offset, "resultRecordCount": page_size,
                                               "orderByFields": "OBJECTID"})
        (raw_dir / f"page_{page:03d}.geojson").write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        feats = data.get("features", [])
        if feats:
            frames.append(gpd.GeoDataFrame.from_features(feats, crs=4326))
        print(f"  CML page {page}: {len(feats)} features", flush=True)
        if len(feats) < page_size and not data.get("properties", {}).get("exceededTransferLimit"):
            break
        offset += len(feats)
        page += 1
    g = pd.concat(frames, ignore_index=True).to_crs(s.crs.projected)
    edit = layer.get("editingInfo", {}).get("dataLastEditDate")
    info = {"accessed_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"), "service": SERVICE,
            "item_id": item_id, "item_title": item.get("title"), "owner": item.get("owner"),
            "licenseInfo": item.get("licenseInfo"), "accessInformation": item.get("accessInformation"),
            "data_last_edit_utc": datetime.fromtimestamp(edit / 1000, timezone.utc).isoformat() if edit else None,
            "features": len(g), "note": "dados.gov.pt lists the same dataset (Município de Lisboa, 'Rede Ciclável') "
                                         "as CC BY 4.0; the ArcGIS item states CC0. Attribute to the CML."}
    (raw_dir / "acquisition.json").write_text(json.dumps(info, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"  CML: {len(g)} features, last data edit {info['data_last_edit_utc']}")
    return g


def fetch_osm(s, area_wgs84) -> gpd.GeoDataFrame:
    configure_osmnx(s)
    frames = []
    for spec in OSM_KEYS:
        key, _, value = spec.partition("=")
        tags = {key: value or True}
        for k in range(5):
            try:
                f = ox.features_from_polygon(area_wgs84, tags=tags).reset_index()
                break
            except ox._errors.InsufficientResponseError:
                f = gpd.GeoDataFrame(geometry=[], crs=4326)
                break
            except Exception as exc:  # noqa: BLE001
                if k == 4:
                    raise
                print(f"  Overpass failed ({type(exc).__name__}); retrying in 120 s", flush=True)
                time.sleep(120)
        f = f[f.geometry.geom_type.isin(["LineString", "MultiLineString"])] if len(f) else f
        print(f"  OSM {spec}: {len(f)} ways", flush=True)
        frames.append(f)
    g = pd.concat([f for f in frames if len(f)], ignore_index=True)
    g = g.drop_duplicates(subset=["element", "id"])
    keep = ["element", "id"] + [c for c in OSM_COLS if c in g.columns] + ["geometry"]
    return gpd.GeoDataFrame(g[keep], geometry="geometry", crs=4326).to_crs(s.crs.projected)


def main() -> None:
    s = get_settings()
    path = s.resolve(s.network.boundary_file)
    area = storage.read_layer(path, "network_area").to_crs(4326).union_all()
    out = s.resolve(Path(f"data/{s.profile}/processed/cycling.gpkg"))
    print("1/2 CML Rede Ciclável", flush=True)
    cml = fetch_cml(s, s.resolve(Path(f"data/{s.profile}/raw/cml/rede_ciclavel")))
    storage.write_layer(cml, out, "cml_cycleway")
    print("2/2 OSM cycling tags", flush=True)
    osm = fetch_osm(s, area)
    for c in osm.columns:
        if c != "geometry" and osm[c].dtype == object:
            osm[c] = osm[c].map(lambda v: v if v is None or isinstance(v, str) else str(v))
    storage.write_layer(osm, out, "osm_cycling")
    print(f"  OSM: {len(osm)} ways -> {out}")


if __name__ == "__main__":
    main()

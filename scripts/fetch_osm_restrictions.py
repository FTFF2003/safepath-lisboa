"""Download two OSM layers used to correct the weak-lighting indicator (decisions of 2026-11-26):

1. Ways with pedestrian restrictions (motorroad=yes, foot=no/use_sidepath, access=no/private) ->
   data/<profile>/raw/osm_pedestrian_restrictions.gpkg (used by refine_network.py).
2. Areas without municipal management of public lighting (port, airport, military, religious grounds, university
   and hospital campuses, plus names listed in config) -> layer `unmanaged_area` in features.gpkg. Inside these
   areas the CML lighting variables are unavailable, not weak.

    python scripts/fetch_osm_restrictions.py               # both layers (Overpass)
    python scripts/fetch_osm_restrictions.py --manual-only # rebuild only the manual areas/streets of the mask
    python scripts/fetch_osm_restrictions.py --night-only  # only the areas closed at night (cemeteries)
"""

from __future__ import annotations

import sys
import time
from datetime import datetime, timezone

import _bootstrap  # noqa: F401
import geopandas as gpd
import osmnx as ox
import pandas as pd

from app import storage
from app.core.config import get_settings
from app.network.build import configure_osmnx

def features(area, tags, tries=5, wait_s=120):
    """OSMnx features with retries: the public Overpass API sometimes answers with a notice instead of JSON."""
    for i in range(tries):
        try:
            return ox.features_from_polygon(area, tags=tags).reset_index()
        except ox._errors.InsufficientResponseError:  # no matching features: an empty result, not a failure
            return gpd.GeoDataFrame({"element": [], "id": []}, geometry=[], crs="EPSG:4326")
        except Exception as exc:  # noqa: BLE001
            if i == tries - 1:
                raise
            print(f"  Overpass failed ({type(exc).__name__}); retrying in {wait_s} s", flush=True)
            time.sleep(wait_s)


RESTRICTION_TAGS = {"motorroad": "yes", "foot": ["no", "use_sidepath"], "access": ["no", "private"]}


def manual_polygons(s, now: str) -> gpd.GeoDataFrame:
    """Manual areas (circles) and streets (segments with that name, buffered) of lighting_mask."""
    m = s.lighting_mask
    rows = []
    for a in m.manual_areas:
        c = gpd.GeoSeries(gpd.points_from_xy([a.lon], [a.lat]), crs=s.crs.geographic).to_crs(s.crs.projected).iloc[0]
        rows.append({"element": "manual", "id": 0, "name": a.name, "reason": f"manual area: {a.reason}",
                     "geometry": c.buffer(a.radius_m)})
    if m.manual_streets:
        e = storage.read_layer(s.resolve(s.network.segments_file), "edges").to_crs(s.crs.projected)
        for st in m.manual_streets:
            sel = e[[st.name in str(v).split(";") for v in e["name"].tolist()]]
            if len(sel):
                rows.append({"element": "manual", "id": 0, "name": st.name, "reason": f"manual street: {st.reason}",
                             "geometry": sel.geometry.buffer(st.buffer_m).union_all()})
            print(f"  manual street {st.name!r}: {len(sel)} segments")
    g = gpd.GeoDataFrame(rows, geometry="geometry", crs=s.crs.projected) if rows else         gpd.GeoDataFrame(geometry=[], crs=s.crs.projected)
    g["acquired_utc"] = now
    return g


def fetch_night_closed(s, area, now: str) -> None:
    """Areas closed at night (cemeteries) -> layer `closed_at_night` in features.gpkg."""
    nc = s.night_closure
    if not nc.enabled:
        return
    print("downloading areas closed at night ...", flush=True)
    parts = []
    for key, vals in nc.osm_tags.items():
        print(f"  {key}={vals}", flush=True)
        parts.append(features(area, {key: vals}))
    g = gpd.GeoDataFrame(pd.concat(parts, ignore_index=True), geometry="geometry", crs=s.crs.geographic)
    g = g[g.geom_type.isin(["Polygon", "MultiPolygon"])].drop_duplicates(subset=["element", "id"])
    keep = [c for c in ["element", "id", "name", "landuse", "amenity", "geometry"] if c in g.columns]
    g = g[keep].to_crs(s.crs.projected)
    g["acquired_utc"] = now
    storage.write_layer(g, s.resolve(s.network.features_file), "closed_at_night")
    print(f"  {len(g)} polygons ({g.area.sum() / 1e6:.2f} km2)")


def main() -> None:
    s = get_settings()
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    if "--night-only" in sys.argv:
        configure_osmnx(s)
        area = storage.read_layer(s.resolve(s.network.boundary_file), "network_area").to_crs(s.crs.geographic).union_all()
        fetch_night_closed(s, area, now)
        return
    if "--manual-only" in sys.argv:
        feat = s.resolve(s.network.features_file)
        old = storage.read_layer(feat, "unmanaged_area")
        old = old[old["element"].astype(str) != "manual"]
        g = pd.concat([old, manual_polygons(s, now)], ignore_index=True)
        storage.write_layer(gpd.GeoDataFrame(g, geometry="geometry", crs=s.crs.projected), feat, "unmanaged_area")
        print(f"  {len(g)} polygons in unmanaged_area ({(g['element'] == 'manual').sum()} manual)")
        return
    configure_osmnx(s)
    area = storage.read_layer(s.resolve(s.network.boundary_file), "network_area").to_crs(s.crs.geographic).union_all()

    print("downloading ways with pedestrian restrictions ...", flush=True)
    r = features(area, RESTRICTION_TAGS)
    r = r[r["element"] == "way"] if "element" in r else r
    r = r[r.get("highway", pd.Series(index=r.index, dtype=object)).notna()]
    keep = [c for c in ["id", "highway", "name", "motorroad", "foot", "access", "sidewalk", "geometry"] if c in r.columns]
    r = r[keep].to_crs(s.crs.projected)
    r["acquired_utc"] = now
    out = s.resolve(s.network.raw_features_file).with_name("osm_pedestrian_restrictions.gpkg")
    storage.write_layer(r, out, "ways")
    print(f"  {len(r)} ways -> {out}")

    m = s.lighting_mask
    print("downloading areas without municipal lighting management ...", flush=True)
    parts = []
    tags = {k: v for k, v in m.osm_tags.items()}
    for key, vals in tags.items():  # one light query per key (the public Overpass API times out on one big query)
        print(f"  {key}={vals}", flush=True)
        parts.append(features(area, {key: vals}))
    if m.manual_names:
        parts.append(features(area, {"name": list(m.manual_names)}))
    g = pd.concat(parts, ignore_index=True) if parts else gpd.GeoDataFrame(geometry=[], crs=s.crs.geographic)
    g = gpd.GeoDataFrame(g, geometry="geometry", crs=s.crs.geographic)
    g = g[g.geom_type.isin(["Polygon", "MultiPolygon"])].drop_duplicates(subset=["element", "id"])

    def reason(row) -> str:
        for k, vals in tags.items():
            v = row.get(k)
            if isinstance(v, str) and (vals is True or v in (vals if isinstance(vals, list) else [vals])):
                return f"{k}={v}"
        if row.get("name") in m.manual_names:
            return f"manual: {row.get('name')}"
        return "other"

    g["reason"] = g.apply(reason, axis=1)
    keep = [c for c in ["element", "id", "name", "reason", "operator", "geometry"] if c in g.columns]
    g = g[keep].to_crs(s.crs.projected)
    g["acquired_utc"] = now
    g = pd.concat([g, manual_polygons(s, now)], ignore_index=True)
    storage.write_layer(gpd.GeoDataFrame(g, geometry="geometry", crs=s.crs.projected),
                        s.resolve(s.network.features_file), "unmanaged_area")
    fetch_night_closed(s, area, now)
    by = g["reason"].str.split("=").str[0].value_counts().to_dict()
    print(f"  {len(g)} polygons ({g.area.sum() / 1e6:.1f} km² before overlaps), by key {by}")


if __name__ == "__main__":
    main()

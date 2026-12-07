"""Areas to download from the DGT LiDAR 2024 portal (v0.3, Phase 1).

    python scripts/make_lidar_areas.py

Writes to data/<profile>/raw/dgt_lidar/areas/:
  - city_mdt2m.*      the routing network area (municipality + network margin) + 100 m, for the MDT 2 m;
  - test_mdt50cm.*    the test zone for the MDT 50 cm: parishes Misericórdia and Santa Maria Maior + 100 m;
each as GeoJSON (EPSG:4326), KML and a zipped shapefile (EPSG:3763), simplified to 10 m so portals accept them.
Prints the area, the bounding box and the number of 1 km tiles (PT-TM06 grid) each one touches, and per parish the
share of the network that is steps (the steepness evidence used to choose the test zone).
"""

from __future__ import annotations

import zipfile
from pathlib import Path

import _bootstrap  # noqa: F401
import geopandas as gpd
import numpy as np
import pandas as pd

from app import storage
from app.core.config import get_settings

TEST_PARISHES = ["Misericórdia", "Santa Maria Maior"]
MARGIN_M = 100
TILE_M = 1000


def tiles(geom) -> int:
    minx, miny, maxx, maxy = geom.bounds
    n = 0
    for x in np.arange(np.floor(minx / TILE_M) * TILE_M, maxx, TILE_M):
        for y in np.arange(np.floor(miny / TILE_M) * TILE_M, maxy, TILE_M):
            from shapely.geometry import box
            n += geom.intersects(box(x, y, x + TILE_M, y + TILE_M))
    return n


def write(gdf: gpd.GeoDataFrame, out, stem: str) -> None:
    g4326 = gdf.to_crs(4326)
    g4326.to_file(out / f"{stem}.geojson", driver="GeoJSON")
    g4326.to_file(out / f"{stem}.kml", driver="KML")
    shp_dir = out / f"{stem}_shp"
    shp_dir.mkdir(exist_ok=True)
    gdf.to_file(shp_dir / f"{stem}.shp")
    with zipfile.ZipFile(out / f"{stem}_shp.zip", "w") as z:
        for f in shp_dir.iterdir():
            z.write(f, f.name)
    for f in shp_dir.iterdir():
        f.unlink()
    shp_dir.rmdir()


def main() -> None:
    s = get_settings()
    path = s.resolve(s.network.boundary_file)
    out = s.resolve(Path(f"data/{s.profile}/raw/dgt_lidar/areas"))
    out.mkdir(parents=True, exist_ok=True)
    net = storage.read_layer(path, "network_area").to_crs(s.crs.projected)
    par = storage.read_layer(path, "parishes").to_crs(s.crs.projected)

    city = gpd.GeoDataFrame({"name": ["SafePath Lisboa: network area + 100 m (MDT 2 m)"]},
                            geometry=[net.union_all().buffer(MARGIN_M).simplify(10)], crs=s.crs.projected)
    test = gpd.GeoDataFrame({"name": ["SafePath Lisboa: Misericórdia + Santa Maria Maior + 100 m (MDT 50 cm)"]},
                            geometry=[par[par["freguesia"].isin(TEST_PARISHES)].union_all().buffer(MARGIN_M).simplify(10)],
                            crs=s.crs.projected)
    assert len(par[par["freguesia"].isin(TEST_PARISHES)]) == 2, "test parishes not found"
    for stem, g in (("city_mdt2m", city), ("test_mdt50cm", test)):
        write(g, out, stem)
        geom = g.geometry.iloc[0]
        b = g.to_crs(4326).total_bounds
        print(f"{stem}: {geom.area / 1e6:.1f} km², {tiles(geom)} tiles of 1 km, "
              f"bbox lon {b[0]:.4f} to {b[2]:.4f}, lat {b[1]:.4f} to {b[3]:.4f}, {len(geom.exterior.coords)} vertices")

    # steepness evidence: share of steps in the walking network, by parish
    seg = storage.read_layer(s.resolve(s.scoring.scored_file), "segments", columns=["highway"])
    seg = seg.assign(L=seg.geometry.length, steps=seg["highway"].astype(str).str.contains("steps"))
    pts = seg.set_geometry(seg.geometry.representative_point())
    j = gpd.sjoin(pts, par[["freguesia", "area_ha", "geometry"]], predicate="within")
    t = j.groupby("freguesia").apply(lambda x: pd.Series({"network_km": x.L.sum() / 1000,
                                                          "steps_km": x.loc[x.steps, "L"].sum() / 1000}),
                                     include_groups=False)
    t["steps_share_%"] = 100 * t.steps_km / t.network_km
    print(t.sort_values("steps_share_%", ascending=False).round(2).head(8).to_string())
    print("files in", out)


if __name__ == "__main__":
    main()

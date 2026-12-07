"""Download OSM green areas (parks, gardens, woodland) for the network area into features.gpkg, layer `green_area`.

    python scripts/fetch_green_areas.py

Used to separate paths inside parks, gardens and woodland (e.g. Monsanto) from streets in the weak-lighting
view (decision 2026-11-18). Not used in the scores (the comfort variable `parks` keeps leisure=park only).
"""

from __future__ import annotations

from datetime import datetime, timezone

import _bootstrap  # noqa: F401
import osmnx as ox

from app import storage
from app.core.config import get_settings
from app.network.build import configure_osmnx

GREEN_TAGS = {
    "leisure": ["park", "garden", "nature_reserve", "dog_park"],
    "landuse": ["forest", "grass", "recreation_ground", "village_green", "meadow"],
    "natural": ["wood", "scrub", "grassland", "heath"],
}


def main() -> None:
    s = get_settings()
    configure_osmnx(s)
    b = s.resolve(s.network.boundary_file)
    area = storage.read_layer(b, "network_area").to_crs(s.crs.geographic).union_all()
    print(f"profile {s.profile}: downloading green areas from Overpass ...", flush=True)
    raw = ox.features_from_polygon(area, tags=GREEN_TAGS).reset_index()
    raw = raw[raw.geom_type.isin(["Polygon", "MultiPolygon"])]
    keep = [c for c in ["element", "id", "leisure", "landuse", "natural", "name", "geometry"] if c in raw.columns]
    gdf = raw[keep].to_crs(s.crs.projected)
    gdf["acquired_utc"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
    storage.write_layer(gdf, s.resolve(s.network.features_file), "green_area")
    counts = {k: int(gdf[k].notna().sum()) for k in ("leisure", "landuse", "natural") if k in gdf}
    print(f"wrote {len(gdf)} green-area polygons ({gdf.area.sum() / 1e6:.1f} km² before overlaps); by key {counts}")


if __name__ == "__main__":
    main()

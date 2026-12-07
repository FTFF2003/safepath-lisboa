"""Load the layers used by the scoring model from the profile's files (adapter to safepath_core.Layers)."""

from __future__ import annotations

import geopandas as gpd
import pandas as pd

from safepath_core.scoring import Layers

from app import storage
from app.core.config import Settings


def _layer(path, name: str, crs: str) -> gpd.GeoDataFrame:
    if name in storage.list_layers(path):
        return storage.read_layer(path, name).to_crs(crs)
    return gpd.GeoDataFrame(geometry=[], crs=crs)


def commercial_activity(shops: gpd.GeoDataFrame, amenities: gpd.GeoDataFrame, settings: Settings) -> gpd.GeoDataFrame:
    """Commercial activity proxy: shop=* except excluded values, plus selected amenities."""
    p = settings.proxies
    s = shops[~shops.get("shop", pd.Series(dtype=str)).astype(str).isin(p.activity_exclude_shops)] if len(shops) else shops
    a = amenities[amenities.get("amenity", pd.Series(dtype=str)).astype(str).isin(p.activity_amenities)] if len(amenities) else amenities
    geoms = list(s.geometry) + list(a.geometry)
    # polygons (e.g. a mapped shop building) are represented by a point on their surface
    return gpd.GeoDataFrame(geometry=gpd.GeoSeries(geoms, crs=settings.crs.projected).representative_point(),
                            crs=settings.crs.projected)


def study_area_polygon(settings: Settings):
    b = settings.resolve(settings.network.boundary_file)
    return storage.read_layer(b, "study_area").to_crs(settings.crs.projected).union_all()


def attach_slopes(settings: Settings, edges: gpd.GeoDataFrame, mode: str = "walk") -> gpd.GeoDataFrame:
    """Adds grade_pct, grade_max10_pct and slope_source (scripts/calculate_slopes.py) by (u, v, key) when slopes are
    enabled and computed; otherwise the edges are returned unchanged (slope unavailable)."""
    f = settings.resolve(settings.slopes.output_file if mode == "walk" else settings.cycling.slopes_file)
    if not settings.slopes.enabled or not f.exists():
        return edges
    sl = pd.read_csv(f, dtype={"slope_source": object})
    keys = [k for k in ("u", "v", "key") if k in edges.columns and k in sl.columns]
    out = edges.drop(columns=[c for c in ("grade_pct", "grade_max10_pct", "slope_source") if c in edges.columns])
    out = out.merge(sl[keys + ["grade_pct", "grade_max10_pct", "slope_source"]], on=keys, how="left")
    out.index = edges.index
    return out


def load_layers(settings: Settings, edges: gpd.GeoDataFrame, nodes: gpd.GeoDataFrame) -> Layers:
    crs = settings.crs.projected
    edges = attach_slopes(settings, edges)
    fp = settings.resolve(settings.network.features_file)
    lamps = _layer(fp, "cml_street_lamp", crs)
    if not settings.external.cml_lighting.licence_verified:
        lamps = lamps.iloc[0:0]  # not used until the licence is verified
    trees = _layer(fp, "cml_tree", crs)
    live = trees[trees["live_tree"].astype(str) == "True"] if "live_tree" in trees else trees.iloc[0:0]
    parks = _layer(fp, "park", crs)
    parks = parks[parks.geom_type.isin(["Polygon", "MultiPolygon"])]
    green = _layer(fp, "green_area", crs)
    green = green[green.geom_type.isin(["Polygon", "MultiPolygon"])] if len(green) else None
    activity = commercial_activity(_layer(fp, "shop", crs), _layer(fp, "amenity", crs), settings)
    coverage = study_area_polygon(settings) if settings.scoring.inventory_coverage == "study_area" else None
    mask = None
    if settings.lighting_mask.enabled and "unmanaged_area" in storage.list_layers(fp):
        # (decision 2026-11-26) lighting not managed by the municipality (port, airport, military, religious grounds,
        # campuses): where no CML lamp is near, the lighting variables are unavailable there, not weak
        mask = storage.read_layer(fp, "unmanaged_area").to_crs(crs).union_all()
    closed = None
    if settings.night_closure.enabled and "closed_at_night" in storage.list_layers(fp):
        closed = storage.read_layer(fp, "closed_at_night").to_crs(crs).union_all()
    from app.scoring.night_activity import night_activity_points
    activity_night = night_activity_points(settings)
    return Layers(edges=edges, nodes=nodes, lamps=lamps, live_trees=live, activity=activity, parks=parks,
                  activity_night=activity_night,
                  green_areas=green, lamps_coverage=coverage, trees_coverage=coverage, lamps_mask=mask,
                  closed_at_night=closed)


# (v0.3 Phase 4) CML "Rede Ciclável" TIPOLOGIA -> cycling infrastructure class (methodology, section 21)
CML_INFRA_CLASS = {
    "Pista Ciclável Bidirecional": "segregated",
    "Pista Ciclável Unidirecional": "segregated",
    "Percurso Ciclopedonal": "shared_path",
    "Trilho": "shared_path",
    "Faixa Ciclável": "painted_lane",
    "30+Bici": "shared_calm",
    "Zona de Coexistência": "shared_calm",
    "Contrassentido": "contraflow",
}


def load_bike_layers(settings: Settings, edges: gpd.GeoDataFrame, nodes: gpd.GeoDataFrame) -> Layers:
    """Layers of the cycling mode: cycling network edges (+ slopes), CML cycling network (classes), tram rails
    (OSM railway=tram), lamps (weight 0) with the municipality as coverage."""
    crs = settings.crs.projected
    edges = attach_slopes(settings, edges, "bike")
    fp = settings.resolve(settings.network.features_file)
    lamps = _layer(fp, "cml_street_lamp", crs)
    if not settings.external.cml_lighting.licence_verified:
        lamps = lamps.iloc[0:0]
    cyc = settings.resolve(settings.cycling.cycling_file)
    cml = _layer(cyc, "cml_cycleway", crs)
    if len(cml):
        cml = cml.assign(infra_class=cml["TIPOLOGIA"].map(CML_INFRA_CLASS))
        cml = cml[cml["infra_class"].notna()]
    osm = _layer(cyc, "osm_cycling", crs)
    tram = osm[osm["railway"].astype(str) == "tram"] if "railway" in osm else osm.iloc[0:0]
    coverage = study_area_polygon(settings) if settings.scoring.inventory_coverage == "study_area" else None
    return Layers(edges=edges, nodes=nodes, lamps=lamps, lamps_coverage=coverage, cycle_lanes=cml,
                  cycle_coverage=coverage, tram_rails=tram)

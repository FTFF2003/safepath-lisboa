"""Data audit of the profile's network (Section 5).

Run after download_network.py and fetch_cml_data.py:  python scripts/audit_data.py
Reads only persisted files. Writes documentation/<profile>/data_audit.md and data/<profile>/processed/audit_summary.json.
Shares of length near a layer are exact, computed per segment with safepath_core.geometry (no city-wide union of
buffers, which made the v0.1 code too slow for the whole city). Progress is printed with time and memory.
"""

from __future__ import annotations

import _bootstrap  # noqa: F401
import geopandas as gpd
import numpy as np
import pandas as pd
from _progress import Progress
from shapely.geometry import box

from safepath_core import geometry as geo

from app import storage
from app.core.config import get_settings
from app.network.tags import EXTRA_WAY_TAGS, FEATURE_QUERIES, ROAD_CLASSES, SPEC_WAY_TAGS

SIDEWALK_KEYS = ["sidewalk", "sidewalk:both", "sidewalk:left", "sidewalk:right"]
ROAD_ONLY_TAGS = {"sidewalk", "sidewalk:both", "sidewalk:left", "sidewalk:right", "maxspeed", "lanes"}


# --- helpers -----------------------------------------------------------------

def present(series: pd.Series) -> pd.Series:
    return series.notna() & (series.astype(str).str.strip() != "") & (series.astype(str) != "None")


def col(df: pd.DataFrame, name: str) -> pd.Series:
    return df[name] if name in df.columns else pd.Series([None] * len(df), index=df.index, dtype=object)


def highway_parts(df: pd.DataFrame) -> pd.Series:
    return col(df, "highway").fillna("").astype(str).str.split(";")


def is_road(df: pd.DataFrame) -> pd.Series:
    return highway_parts(df).map(lambda parts: any(p in ROAD_CLASSES for p in parts))


def coverage(mask_present: pd.Series, length: pd.Series, applicable: pd.Series | None = None) -> dict:
    if applicable is None:
        applicable = pd.Series(True, index=mask_present.index)
    n = int(applicable.sum())
    total_len = float(length[applicable].sum())
    have = mask_present & applicable
    return {
        "applicable_edges": n,
        "applicable_length_km": round(total_len / 1000, 2),
        "edge_share": round(float(have.sum()) / n, 4) if n else None,
        "length_share": round(float(length[have].sum()) / total_len, 4) if total_len else None,
    }


def top_values(series: pd.Series, length: pd.Series, n: int = 6) -> list[tuple[str, float]]:
    m = present(series)
    if not m.any():
        return []
    grouped = length[m].groupby(series[m].astype(str)).sum().sort_values(ascending=False)
    total = float(length[m].sum())
    return [(str(k), round(float(v) / total, 3)) for k, v in grouped.head(n).items()]


def pct(x: float | None) -> str:
    return "—" if x is None else f"{100 * x:.1f}%"


def length_share_near(features: gpd.GeoDataFrame, edges: gpd.GeoDataFrame, dist: float) -> float:
    if len(features) == 0:
        return 0.0
    share = geo.share_near(edges.geometry.values, features.geometry.values, dist)
    L = edges.geometry.length.to_numpy()
    return round(float((share * L).sum()) / float(L.sum()), 4)


def midpoint_distance(features: gpd.GeoDataFrame, edges: gpd.GeoDataFrame) -> dict:
    if len(features) == 0:
        return {"median_m": None, "p90_m": None}
    mids = gpd.GeoDataFrame(geometry=edges.geometry.interpolate(0.5, normalized=True), crs=edges.crs)
    d = gpd.sjoin_nearest(mids, features[["geometry"]], distance_col="d")
    d = d[~d.index.duplicated()]["d"]
    return {"median_m": round(float(d.median()), 1), "p90_m": round(float(d.quantile(0.9)), 1)}


# --- feature spread ----------------------------------------------------------

def feature_spread(features: gpd.GeoDataFrame, boundary: gpd.GeoDataFrame, edges: gpd.GeoDataFrame,
                   area_km2: float, cell_m: float, proximity_m: float,
                   near_features: gpd.GeoDataFrame | None = None) -> dict:
    """Count and spread of features inside the area (routing network area). `near_features` (default: the same)
    may include features just outside the boundary, which still serve boundary segments."""
    n = len(features)
    if n == 0:
        return {"count": 0, "per_km2": 0.0, "grid_cell_share": 0.0, "network_length_share_near": 0.0}
    minx, miny, maxx, maxy = boundary.total_bounds
    xs = np.arange(minx, maxx, cell_m)
    ys = np.arange(miny, maxy, cell_m)
    cells = gpd.GeoDataFrame(geometry=[box(x, y, x + cell_m, y + cell_m) for x in xs for y in ys], crs=boundary.crs)
    cells = cells[cells.intersects(boundary.union_all())].reset_index(drop=True)
    hit = gpd.sjoin(cells, features[["geometry"]], how="inner", predicate="intersects").index.unique()
    return {
        "count": n,
        "per_km2": round(n / area_km2, 1),
        "grid_cells_total": len(cells),
        "grid_cell_share": round(len(hit) / len(cells), 4),
        "network_length_share_near": length_share_near(near_features if near_features is not None else features,
                                                       edges, proximity_m),
    }


# --- variable status ---------------------------------------------------------

def status_from_share(share: float | None, s) -> str:
    if share is None:
        return "insufficient"
    if share >= s.audit.usable_min_share:
        return "usable"
    if share >= s.audit.limited_min_share:
        return "limited"
    return "insufficient"


def main() -> None:
    s = get_settings()
    p = Progress("audit")
    p(f"profile {s.profile}: reading network and features")
    seg_path = s.resolve(s.network.segments_file)
    feat_path = s.resolve(s.network.features_file)
    meta = storage.read_json(s.resolve(s.network.metadata_file))
    # The audit covers the whole routing network: study area + margin (network_area).
    b_path = s.resolve(s.network.boundary_file)
    has_margin = "network_area" in storage.list_layers(b_path)
    boundary = storage.read_layer(b_path, "network_area" if has_margin else "study_area")
    edges = storage.read_layer(seg_path, "edges")
    edges_u = storage.read_layer(seg_path, "edges_unsimplified")
    nodes = storage.read_layer(seg_path, "nodes")
    features = {layer: storage.read_layer(feat_path, layer) for layer in FEATURE_QUERIES}
    layers = storage.list_layers(feat_path)
    area_poly = boundary.union_all()
    cell, prox = s.audit.grid_cell_m, s.audit.proximity_m

    L = edges["length_m"].astype(float)
    Lu = edges_u["length_m"].astype(float)
    total_len = float(L.sum())
    road, road_u = is_road(edges), is_road(edges_u)
    area_km2 = meta.get("network_area_km2") or meta["study_area_km2"]

    p("way tags")
    # --- way tags ---
    tag_rows = []
    for tag in SPEC_WAY_TAGS + EXTRA_WAY_TAGS:
        road_only = tag in ROAD_ONLY_TAGS
        tag_rows.append({
            "tag": tag,
            "in_spec": tag in SPEC_WAY_TAGS,
            "applies_to": "roads" if road_only else "all edges",
            "all_edges": coverage(present(col(edges, tag)), L),
            "applicable": coverage(present(col(edges, tag)), L, road if road_only else None),
            "applicable_unsimplified": coverage(present(col(edges_u, tag)), Lu, road_u if road_only else None),
            "mixed_values_after_simplification": meta["processing"]["simplified_edges_with_mixed_values"].get(tag, 0),
            "top_values": top_values(col(edges, tag), L),
        })
    tagcov = {r["tag"]: r["applicable"]["length_share"] for r in tag_rows}

    sidewalk_tag = pd.Series(np.logical_or.reduce([present(col(edges, k)) for k in SIDEWALK_KEYS]), index=edges.index)
    sidewalk_tag_u = pd.Series(np.logical_or.reduce([present(col(edges_u, k)) for k in SIDEWALK_KEYS]),
                               index=edges_u.index)
    sidewalk_cov = coverage(sidewalk_tag, L, road)
    sidewalk_cov_u = coverage(sidewalk_tag_u, Lu, road_u)

    hw = highway_parts(edges)
    steps = hw.map(lambda p: "steps" in p)
    footway_sidewalk = col(edges, "footway").astype(str) == "sidewalk"
    road_sidewalk_separate = road & np.logical_or.reduce(
        [col(edges, k).astype(str).str.contains("separate", na=False) for k in SIDEWALK_KEYS])
    network = {
        "nodes": int(len(nodes)),
        "segments_undirected": int(len(edges)),
        "directed_edges_in_graph": meta["validation"]["directed_edges"],
        "total_length_km": round(total_len / 1000, 2),
        "road_length_km": round(float(L[road].sum()) / 1000, 2),
        "non_road_length_km": round(float(L[~road].sum()) / 1000, 2),
        "steps_segments": int(steps.sum()),
        "steps_length_m": round(float(L[steps].sum()), 1),
        "footway_sidewalk_length_km": round(float(L[footway_sidewalk].sum()) / 1000, 2),
        "road_length_with_sidewalk_separate_km": round(float(L[road_sidewalk_separate].sum()) / 1000, 2),
        "highway_distribution": top_values(col(edges, "highway"), L, n=12),
    }

    p("nodes: crossings and kerbs")
    # --- nodes: crossings and kerbs ---
    nhw = col(nodes, "highway").fillna("").astype(str)
    crossing_nodes = nodes[nhw.str.contains("crossing")]
    kerb_nodes = nodes[present(col(nodes, "kerb")) | (col(nodes, "barrier").astype(str) == "kerb")]
    if len(crossing_nodes) and len(kerb_nodes):
        near = gpd.sjoin_nearest(crossing_nodes[["geometry"]], kerb_nodes[["geometry"]], max_distance=10, how="left")
        crossing_with_kerb_near = int(near.groupby(level=0)["index_right"].apply(lambda x: x.notna().any()).sum())
    else:
        crossing_with_kerb_near = 0
    nc = len(crossing_nodes)
    crossings = {
        "crossing_nodes_in_network": nc,
        "with_crossing_type_tag": int(present(col(crossing_nodes, "crossing")).sum()),
        "crossing_type_share": round(present(col(crossing_nodes, "crossing")).mean(), 4) if nc else None,
        "crossing_type_values": col(crossing_nodes, "crossing").value_counts().head(6).to_dict(),
        "with_crossing_markings_tag": int(present(col(crossing_nodes, "crossing:markings")).sum()),
        "kerb_nodes_in_network": int(len(kerb_nodes)),
        "kerb_values": col(kerb_nodes, "kerb").value_counts().head(6).to_dict(),
        "crossings_with_kerb_info_within_10m": crossing_with_kerb_near,
        "kerb_info_share": round(crossing_with_kerb_near / nc, 4) if nc else None,
    }

    p("OSM features")
    # --- OSM features ---
    spread = {layer: feature_spread(gdf, boundary, edges, area_km2, cell, prox) for layer, gdf in features.items()}

    p("activity (commercial, proxy)")
    # --- activity (commercial, proxy) ---
    shops = features["shop"]
    shops = shops[~col(shops, "shop").astype(str).isin(s.proxies.activity_exclude_shops)]
    amen = features["amenity"]
    amen = amen[col(amen, "amenity").astype(str).isin(s.proxies.activity_amenities)]
    activity = pd.concat([shops[["geometry"]], amen[["geometry"]]], ignore_index=True)
    activity = gpd.GeoDataFrame(activity, geometry="geometry", crs=edges.crs)
    activity_info = {
        **feature_spread(activity, boundary, edges, area_km2, cell, prox),
        "shops": int(len(shops)),
        "amenities": int(len(amen)),
        "amenity_values": col(amen, "amenity").value_counts().to_dict(),
        "excluded_amenities": int(len(features["amenity"]) - len(amen)),
        "midpoint_distance": midpoint_distance(activity, edges),
    }

    p("CML datasets")
    # --- CML datasets ---
    acq_path = s.resolve(s.external.cml_trees.raw_dir).parent / "acquisition.json"
    acq = storage.read_json(acq_path) if acq_path.exists() else {}
    lc = s.external.cml_lighting
    cml_lighting = None
    if "cml_street_lamp" in layers:
        lamps = storage.read_layer(feat_path, "cml_street_lamp")
        lamps_in = lamps[lamps.within(area_poly)]
        cml_lighting = {
            **feature_spread(lamps_in, boundary, edges, area_km2, cell, prox, near_features=lamps),
            "network_length_share_near_50m": length_share_near(lamps, edges, 50),
            "midpoint_distance": midpoint_distance(lamps, edges),
            "osm_street_lamps_inside": spread["street_lamp"]["count"],
            "data_date": lc.data_date,
            "licence": lc.licence,
            "licence_verified": lc.licence_verified,
            "crs_check": acq.get("lighting", {}).get("crs_check"),
            "attributes": acq.get("lighting", {}).get("attributes"),
            "per_type": acq.get("lighting", {}).get("per_type"),
            "duplicate_positions_inside": acq.get("lighting", {}).get("duplicate_positions_inside"),
            "comparison_with_previous": acq.get("lighting", {}).get("comparison_with_previous"),
        }
    cml_trees = None
    if "cml_tree" in layers:
        trees = storage.read_layer(feat_path, "cml_tree")
        live_flag = col(trees, "live_tree").astype(str)
        live = trees[live_flag == "True"]
        trees_in = trees[trees.within(area_poly)]
        live_in = live[live.within(area_poly)]
        occ = col(trees_in, "OCUPACAO").astype("string").str.strip()
        occ_in = occ.mask(occ.isna() | (occ == ""), "(missing)").value_counts().to_dict()
        pap = pd.to_numeric(col(live_in, "PAP"), errors="coerce")
        t_acq = acq.get("trees", {})
        cml_trees = {
            **feature_spread(live_in, boundary, edges, area_km2, cell, prox, near_features=live),
            "records_inside": int(len(trees_in)),
            "ocupacao_inside": occ_in,
            "unknown_occupation_inside": int((col(trees_in, "live_tree").astype(str) == "None").sum()
                                             + col(trees_in, "live_tree").isna().sum()),
            "pap_filled_share_live": round(float(pap.notna().mean()), 3) if len(live_in) else None,
            "pap_zero_live": int((pap == 0).sum()),
            "midpoint_distance": midpoint_distance(live, edges),
            "osm_trees_inside": spread["tree"]["count"],
            "accessed_utc": t_acq.get("accessed_utc"),
            "data_last_edit_utc": t_acq.get("data_last_edit_utc"),
            "layer_url": t_acq.get("layer_url"),
            "licence_text": t_acq.get("licence_text"),
        }

    p("estimates: sidewalks inferred from geometry, maxspeed by road class")
    # --- estimates: sidewalks inferred from geometry, maxspeed by road class ---
    est = s.estimation
    sidewalk_lines = edges[footway_sidewalk]
    road_edges = edges[road]
    near_share = geo.share_near(road_edges.geometry.values, sidewalk_lines.geometry.values,
                                est.sidewalk_inference_buffer_m)
    inferred = pd.Series(False, index=edges.index)
    inferred.loc[road_edges.index] = near_share >= est.sidewalk_inference_min_share
    if est.sidewalk_inference_max_angle_deg is not None:  # v0.2: the sidewalk must also run parallel
        idx = inferred[inferred].index
        par = geo.parallel_points_share(edges.loc[idx].geometry.values, sidewalk_lines.geometry.values,
                                        est.sidewalk_inference_buffer_m, est.sidewalk_inference_max_angle_deg,
                                        s.scoring.normalization.sample_step_m)
        inferred_no_angle_km = float(L[inferred].sum()) / 1000
        inferred.loc[idx] = np.nan_to_num(par) >= est.sidewalk_inference_min_share
    else:
        inferred_no_angle_km = None
    road_len = float(L[road].sum())
    sidewalk_est = {
        "road_length_km": round(road_len / 1000, 2),
        "tag_observed_share": sidewalk_cov["length_share"],
        "inferred_without_tag_share": round(float(L[road & ~sidewalk_tag & inferred].sum()) / road_len, 4),
        "inferred_with_tag_share": round(float(L[road & sidewalk_tag & inferred].sum()) / road_len, 4),
        "unknown_share": round(float(L[road & ~sidewalk_tag & ~inferred].sum()) / road_len, 4),
        "buffer_m": est.sidewalk_inference_buffer_m,
        "min_share": est.sidewalk_inference_min_share,
        "max_angle_deg": est.sidewalk_inference_max_angle_deg,
        "inferred_km_without_angle_check": None if inferred_no_angle_km is None else round(inferred_no_angle_km, 2),
        "inferred_km": round(float(L[inferred].sum()) / 1000, 2),
    }
    sidewalk_known = (~road) | sidewalk_tag | inferred  # footways are pedestrian ways by definition
    sidewalk_observed = (~road) | sidewalk_tag

    ms = pd.to_numeric(col(edges, "maxspeed").astype(str).str.extract(r"^(\d+)")[0], errors="coerce")
    main_class = hw.map(lambda p: p[0] if p else "")
    class_median = ms[road].groupby(main_class[road]).median().dropna()
    ms_observed = road & ms.notna()
    ms_by_class = road & ms.isna() & main_class.isin(class_median.index)
    ms_fallback = road & ms.isna() & ~main_class.isin(class_median.index)
    maxspeed_est = {
        "observed_share": round(float(L[ms_observed].sum()) / road_len, 4),
        "estimated_by_class_share": round(float(L[ms_by_class].sum()) / road_len, 4),
        "fallback_share": round(float(L[ms_fallback].sum()) / road_len, 4),
        "class_medians_kmh": {k: float(v) for k, v in class_median.items()},
        "fallback_kmh": est.maxspeed_fallback_kmh,
    }

    p("variables per dimension (decisions of 2026-11-17)")
    # --- variables per dimension (decisions of 2026-11-17) ---
    def share_all(mask: pd.Series) -> float:
        return round(float(L[mask].sum()) / total_len, 4)

    lighting_ok = cml_lighting is not None and lc.licence_verified
    lighting_status = ("pending licence" if cml_lighting is not None and not lc.licence_verified
                       else "inventory" if cml_lighting is not None else "unavailable")
    dims = {
        "perceived_safety": [
            {"variable": "lighting (CML inventory)", "source": f"CML public lighting, {lc.data_date}",
             "kind": "observed (inventory)", "observed": 1.0 if cml_lighting else None,
             "with_estimates": 1.0 if cml_lighting else None, "status": lighting_status, "counted": lighting_ok,
             "note": f"primary lighting variable; absence of a lamp near a segment is informative; data from {lc.data_date}"
                     + ("" if lc.licence_verified else "; NOT used until the licence is verified")},
            {"variable": "lighting (OSM `lit`)", "source": "OSM tag `lit`", "kind": "observed",
             "observed": tagcov.get("lit"), "with_estimates": tagcov.get("lit"), "status": "secondary",
             "counted": False, "note": "secondary information only; missing `lit` is unknown"},
            {"variable": "activity nearby (commercial)", "source": "OSM `shop`, selected `amenity`", "kind": "proxy",
             "observed": 1.0, "with_estimates": 1.0, "status": "proxy", "counted": True,
             "note": "POI mapping completeness unknown; daytime activity, no opening hours"},
            {"variable": "openness", "source": "none", "kind": "—", "observed": None, "with_estimates": None,
             "status": "unavailable", "counted": False, "note": "no dataset identified"},
        ],
        "accessibility": [
            {"variable": "sidewalk / pedestrian way", "source": "OSM `highway`, `sidewalk*`; geometry",
             "kind": "observed + estimated", "observed": share_all(sidewalk_observed),
             "with_estimates": share_all(sidewalk_known), "status": "usable", "counted": True,
             "note": "footways count as pedestrian ways; roads: tag, else inferred parallel sidewalk (estimated)"},
            {"variable": "surface", "source": "OSM `surface`", "kind": "observed", "observed": tagcov.get("surface"),
             "with_estimates": tagcov.get("surface"), "status": status_from_share(tagcov.get("surface"), s),
             "counted": True, "note": ""},
            {"variable": "steps", "source": "OSM `highway=steps`", "kind": "derived", "observed": 1.0,
             "with_estimates": 1.0, "status": "derived", "counted": True, "note": ""},
            {"variable": "kerbs at crossings", "source": "OSM `kerb`, `barrier=kerb`", "kind": "observed",
             "observed": crossings["kerb_info_share"], "with_estimates": crossings["kerb_info_share"],
             "status": status_from_share(crossings["kerb_info_share"], s), "counted": True,
             "note": "share of crossings, not of length"},
            {"variable": "crossing type", "source": "OSM `crossing`", "kind": "observed",
             "observed": crossings["crossing_type_share"], "with_estimates": crossings["crossing_type_share"],
             "status": status_from_share(crossings["crossing_type_share"], s), "counted": True,
             "note": "share of crossings"},
            {"variable": "smoothness, width, incline", "source": "OSM", "kind": "observed",
             "observed": max(tagcov.get("smoothness") or 0, tagcov.get("width") or 0, tagcov.get("incline") or 0),
             "with_estimates": None, "status": "dropped", "counted": False, "note": "insufficient data; not used in v0.1"},
        ],
        "road_safety": [
            {"variable": "road class", "source": "OSM `highway`", "kind": "derived", "observed": 1.0,
             "with_estimates": 1.0, "status": "derived", "counted": True, "note": "proxy for traffic volume and speed"},
            {"variable": "separation from traffic", "source": "OSM `highway`, `sidewalk*`; geometry", "kind": "derived",
             "observed": 1.0, "with_estimates": 1.0, "status": "derived", "counted": True, "note": ""},
            {"variable": "speed limit (roads)", "source": "OSM `maxspeed`; class median", "kind": "observed + estimated",
             "observed": maxspeed_est["observed_share"],
             "with_estimates": round(maxspeed_est["observed_share"] + maxspeed_est["estimated_by_class_share"]
                                     + maxspeed_est["fallback_share"], 4),
             "status": status_from_share(maxspeed_est["observed_share"], s) + " + estimated", "counted": True,
             "note": "share of road length"},
            {"variable": "lanes (roads)", "source": "OSM `lanes`", "kind": "observed", "observed": tagcov.get("lanes"),
             "with_estimates": tagcov.get("lanes"), "status": status_from_share(tagcov.get("lanes"), s),
             "counted": True, "note": "share of road length"},
            {"variable": "crossing type", "source": "OSM `crossing`", "kind": "observed",
             "observed": crossings["crossing_type_share"], "with_estimates": crossings["crossing_type_share"],
             "status": status_from_share(crossings["crossing_type_share"], s), "counted": True,
             "note": "share of crossings"},
        ],
        "comfort": [
            {"variable": "trees (shade proxy)", "source": "CML arvoredo, live trees only", "kind": "observed (inventory), proxy",
             "observed": 1.0 if cml_trees else None, "with_estimates": 1.0 if cml_trees else None,
             "status": "proxy" if cml_trees else "unavailable", "counted": cml_trees is not None,
             "note": "public trees managed by CML/JF; private trees not included"},
            {"variable": "parks", "source": "OSM `leisure=park`", "kind": "proxy", "observed": 1.0,
             "with_estimates": 1.0, "status": "proxy", "counted": True, "note": ""},
            {"variable": "shade (direct)", "source": "none", "kind": "—", "observed": None, "with_estimates": None,
             "status": "unavailable", "counted": False, "note": "approximated by the tree proxy"},
        ],
    }
    dim_summary = {}
    for dim, rows in dims.items():
        used = [r for r in rows if r["counted"]]
        dim_summary[dim] = {
            "variables_used": [r["variable"] for r in used],
            "indicative_completeness_observed": round(float(np.mean([r["observed"] for r in used])), 3) if used else None,
            "indicative_completeness_with_estimates": round(float(np.mean([r["with_estimates"] for r in used])), 3) if used else None,
            "available": bool(used),
            "proxy_variables": sum(1 for r in used if "proxy" in r["kind"]),
            "proxy_only": bool(used) and all("proxy" in r["kind"] for r in used),
            "pending_licence": [r["variable"] for r in rows if r["status"] == "pending licence"],
        }

    summary = {
        "generated_from": meta["acquired_utc"],
        "thresholds": {"usable_min_share": s.audit.usable_min_share, "limited_min_share": s.audit.limited_min_share},
        "study_area": {"method": meta["study_area_method"], **meta["study_area_info"],
                       "area_km2": meta["study_area_km2"],
                       "network_buffer_m": meta.get("network_buffer_m", 0),
                       "network_area_km2": area_km2},
        "network": network,
        "validation": meta["validation"],
        "largest_component": meta["processing"]["largest_component"],
        "motor_tunnels_removed": meta["processing"].get("motor_tunnels_removed"),
        "tunnels_remaining": top_values(col(edges, "highway")[present(col(edges, "tunnel"))],
                                        L[present(col(edges, "tunnel"))], n=8),
        "tunnels_remaining_length_m": round(float(L[present(col(edges, "tunnel"))].sum()), 1),
        "tags": tag_rows,
        "sidewalk_any_roads": sidewalk_cov,
        "sidewalk_any_roads_unsimplified": sidewalk_cov_u,
        "crossings": crossings,
        "features": spread,
        "activity": activity_info,
        "cml_lighting": cml_lighting,
        "cml_trees": cml_trees,
        "sidewalk_estimate": sidewalk_est,
        "maxspeed_estimate": maxspeed_est,
        "dimensions": dims,
        "dimension_summary": dim_summary,
    }
    p("writing report")
    run = p.summary()
    storage.write_json({**summary, "run": run}, s.resolve(s.audit.summary_file))
    storage.write_text(render(summary, s), s.resolve(s.audit.report_file))
    p(f"wrote {s.audit.report_file} and {s.audit.summary_file}")


# --- markdown ----------------------------------------------------------------

NAMES = {"perceived_safety": "Perceived safety", "accessibility": "Accessibility",
         "road_safety": "Road safety", "comfort": "Environmental comfort"}


def render(a: dict, s) -> str:
    net, val, lcc, sa = a["network"], a["validation"], a["largest_component"], a["study_area"]
    out = []
    w = out.append
    w("# Data audit — pilot area\n")
    w(f"Generated by `scripts/audit_data.py` from the OSM network acquired at **{a['generated_from']}** (UTC) "
      "and the CML datasets listed in section 5. Values are **observed** unless marked *proxy*, *derived* or "
      "*estimated*. Lengths in EPSG:3763.\n")
    w("## 1. Study area\n")
    w(f"- Query: `{sa.get('query')}` → {sa.get('display_name')}")
    w(f"- Method: `{sa['method']}`; OSM {sa.get('osm_type')} {sa.get('osm_id')} "
      f"({sa.get('class')}={sa.get('type')}, addresstype {sa.get('addresstype')})")
    w(f"- Study area (clicks accepted): {sa['area_km2']} km²")
    w(f"- Routing network area: study area + {sa['network_buffer_m']:g} m margin = {sa['network_area_km2']} km². "
      "The network and all features are downloaded for this area, so routes can use paths just across the "
      "parish boundary. **Every figure below refers to the routing network area.**\n")

    w("## 2. Network\n")
    w("| Measure | Value |\n|---|---:|")
    for k, label in [("nodes", "Nodes"), ("segments_undirected", "Segments (undirected)"),
                     ("directed_edges_in_graph", "Directed edges in routing graph"),
                     ("total_length_km", "Total length (km)"), ("road_length_km", "Road length (km)"),
                     ("non_road_length_km", "Footways, paths, steps etc. (km)"),
                     ("footway_sidewalk_length_km", "Footways tagged `footway=sidewalk` (km)"),
                     ("road_length_with_sidewalk_separate_km", "Road length tagged `sidewalk*=separate` (km)"),
                     ("steps_segments", "Steps segments"), ("steps_length_m", "Steps length (m)")]:
        w(f"| {label} | {net[k]} |")
    w("\nLength share by `highway` value: " +
      ", ".join(f"{v} {pct(sh)}" for v, sh in net["highway_distribution"]) + "\n")

    w("### Largest connected component and validation\n")
    w(f"- Components before: {lcc['components_before']}. Dropped {lcc['nodes_dropped']} nodes and "
      f"{lcc['edges_dropped']} directed edges outside the largest component.")
    mt = a.get("motor_tunnels_removed")
    if mt:
        w(f"- Motor-road tunnels without pedestrian access removed before simplification: "
          f"{mt['directed_edges_removed']} directed edges, {mt['directed_length_removed_m']} m (directed; "
          f"≈ {mt['directed_length_removed_m'] / 2:.0f} m of segment). Names: "
          + ", ".join(f"{k} ({v})" for k, v in mt["names"].items()))
    else:
        w("- Motor-road tunnels: not excluded (`network.exclude_motor_tunnels: false`).")
    w(f"- Tunnel segments kept (footway underpasses, building passages, minor roads): "
      f"{a['tunnels_remaining_length_m']} m; by `highway`: "
      + (", ".join(f"{v} {pct(sh)}" for v, sh in a["tunnels_remaining"]) or "—"))
    w(f"- CRS: {val['crs']} (expected {s.crs.projected}: {'yes' if val['crs_is_expected'] else 'NO'})")
    w(f"- Isolated nodes: {val['isolated_nodes']}; invalid/empty geometries: {val['invalid_or_empty_geometries']}; "
      f"zero-length edges: {val['zero_length_edges']}; edges over {s.network.validation.max_realistic_length_m:g} m: "
      f"{val['edges_longer_than_max']} (longest {val['longest_edge_m']} m)")
    w(f"- Projected vs great-circle length mismatches: {val['length_mismatch_vs_great_circle']}")
    w(f"- Self-loops: {val['self_loops']}; parallel edges: {val['parallel_edges']}; "
      f"duplicates with identical geometry: {val['duplicate_edges_identical_geometry']}; "
      f"edges without a reverse edge: {val['directed_edges_without_reverse']}\n")

    w("## 3. OSM tag completeness\n")
    w("Share of segments and of network length with a value. *Applicable* restricts road-only tags "
      "(`sidewalk*`, `maxspeed`, `lanes`) to road segments. *Unsimplified* is the same measure on the "
      "unsimplified network, where each piece carries exactly one OSM way's tags.\n")
    w("| Tag | Spec | Applies to | All edges (edges) | All edges (length) | Applicable (length) | "
      "Applicable, unsimplified (length) | Mixed after simplification | Most common values (length share) |")
    w("|---|:-:|---|---:|---:|---:|---:|---:|---|")
    for r in a["tags"]:
        tv = ", ".join(f"`{v}` {pct(sh)}" for v, sh in r["top_values"][:4]) or "—"
        w(f"| `{r['tag']}` | {'✓' if r['in_spec'] else 'added'} | {r['applies_to']} | "
          f"{pct(r['all_edges']['edge_share'])} | {pct(r['all_edges']['length_share'])} | "
          f"{pct(r['applicable']['length_share'])} | {pct(r['applicable_unsimplified']['length_share'])} | "
          f"{r['mixed_values_after_simplification']} | {tv} |")
    sw, swu = a["sidewalk_any_roads"], a["sidewalk_any_roads_unsimplified"]
    w(f"\nAny sidewalk tag (`sidewalk`, `sidewalk:both|left|right`) on roads: {pct(sw['length_share'])} of road "
      f"length ({pct(swu['length_share'])} unsimplified).\n")

    c = a["crossings"]
    w("### Crossings and kerbs (network nodes)\n")
    w(f"- Crossing nodes in the network: {c['crossing_nodes_in_network']}; with `crossing` type: "
      f"{c['with_crossing_type_tag']} ({pct(c['crossing_type_share'])}); with `crossing:markings`: "
      f"{c['with_crossing_markings_tag']}")
    w(f"- Crossing types: " + (", ".join(f"`{k}` {v}" for k, v in c["crossing_type_values"].items()) or "—"))
    w(f"- Kerb nodes (`kerb=*` or `barrier=kerb`): {c['kerb_nodes_in_network']}; values: " +
      (", ".join(f"`{k}` {v}" for k, v in c["kerb_values"].items()) or "—"))
    w(f"- Crossings with kerb information within 10 m: {c['crossings_with_kerb_info_within_10m']} "
      f"({pct(c['kerb_info_share'])})\n")

    w("## 4. OSM point and polygon features\n")
    w(f"Grid: {s.audit.grid_cell_m:g} m cells intersecting the study area. *Near* = network length within "
      f"{s.audit.proximity_m:g} m of a feature. These numbers describe what is **mapped**; OSM gives no way to "
      "check how complete the mapping is.\n")
    w("| Feature | Count | Per km² | Grid cells with ≥1 | Network length near |")
    w("|---|---:|---:|---:|---:|")
    for layer, f in a["features"].items():
        w(f"| `{layer}` | {f['count']} | {f['per_km2']} | {pct(f['grid_cell_share'])} | "
          f"{pct(f['network_length_share_near'])} |")
    ac = a["activity"]
    w(f"\n**Commercial activity proxy** (decision 2026-11-17): `shop=*` except "
      f"{', '.join(s.proxies.activity_exclude_shops)} ({ac['shops']}) plus `amenity` in "
      f"{', '.join(s.proxies.activity_amenities)} ({ac['amenities']}); "
      f"{ac['excluded_amenities']} other amenities excluded (parking, benches, vending machines, ...). "
      f"Total {ac['count']}; network length near: {pct(ac['network_length_share_near'])}; "
      f"median segment-midpoint distance {ac['midpoint_distance']['median_m']} m.\n")

    w("## 5. CML datasets\n")
    lt = a.get("cml_lighting")
    if lt:
        cc = lt.get("crs_check") or {}
        w("### Public lighting inventory (Instalações de Iluminação Pública)\n")
        w(f"- Points inside the routing network area: **{lt['count']}** ({lt['per_km2']} per km²), against "
          f"{lt['osm_street_lamps_inside']} OSM street lamps. By type: "
          + ", ".join(f"{k} {v['inside_study_area']}" for k, v in (lt.get("per_type") or {}).items())
          + f"; {lt.get('duplicate_positions_inside')} duplicate positions (kept: e.g. double luminaires).")
        cp = lt.get("comparison_with_previous")
        if cp:
            w(f"- Consistency with the previous version ({cp['previous_file']}, files dated "
              f"{', '.join(cp['previous_file_dates'])}): {cp['previous_points_inside']} points inside then, "
              f"{lt['count']} now; {pct(cp['previous_matched_within_1m'])} of the old points have a current point "
              f"within 1 m, {pct(cp['previous_farther_than_20m'])} none within 20 m; "
              f"{pct(cp['current_matched_within_5m'])} of the current points have an old point within 5 m. "
              "The previous version is kept for reference only.")
        w(f"- Grid cells with ≥1 lamp: {pct(lt['grid_cell_share'])}. Network length within "
          f"{s.audit.proximity_m:g} m of a lamp: {pct(lt['network_length_share_near'])}; within 50 m: "
          f"{pct(lt['network_length_share_near_50m'])}. Segment midpoint to nearest lamp: median "
          f"{lt['midpoint_distance']['median_m']} m, 90th percentile {lt['midpoint_distance']['p90_m']} m.")
        w(f"- Attributes: {', '.join(lt['attributes'] or [])} — no power, height or working status.")
        w(f"- CRS: no `.prj` in the zip; EPSG:3763 assigned. Check: OSM lamps lie a median "
          f"{cc.get('median_distance_to_nearest_cml_point_m')} m from the nearest CML point, "
          f"{pct(cc.get('share_within_5m'))} within 5 m.")
        w(f"- Data date: {lt['data_date']} (dataset update date on Lisboa Aberta). Changes since then "
          "are not reflected.")
        w(f"- Licence: **{'verified: ' + str(lt['licence']) if lt['licence_verified'] else 'NOT VERIFIED'}**."
          + ("" if lt["licence_verified"] else " The dataset is audited but not used for scoring until verified."))
        w("")
    tr = a.get("cml_trees")
    if tr:
        w("### Tree inventory (Arvoredo)\n")
        w(f"- Records inside the routing network area: {tr['records_inside']}; occupation: "
          + ", ".join(f"{k} {v}" for k, v in tr["ocupacao_inside"].items()))
        w(f"- Live trees (`OCUPACAO = Árvore`) inside: **{tr['count']}** ({tr['per_km2']} per km²), against "
          f"{tr['osm_trees_inside']} OSM trees. Records without occupation are counted as unknown, not as trees.")
        w(f"- Grid cells with ≥1 live tree: {pct(tr['grid_cell_share'])}. Network length within "
          f"{s.audit.proximity_m:g} m: {pct(tr['network_length_share_near'])}. Segment midpoint to nearest tree: "
          f"median {tr['midpoint_distance']['median_m']} m.")
        w(f"- Trunk perimeter (`PAP`) filled for {pct(tr['pap_filled_share_live'])} of live trees "
          f"({tr['pap_zero_live']} with 0); a possible later refinement of the shade proxy.")
        w(f"- Accessed {tr['accessed_utc']}; data last edited {tr['data_last_edit_utc']}. Licence: {tr['licence_text']}\n")

    w("## 6. Estimates (decision 2026-11-17)\n")
    se, me = a["sidewalk_estimate"], a["maxspeed_estimate"]
    w(f"- **Sidewalks on roads**: tag observed on {pct(se['tag_observed_share'])} of road length. A road segment is "
      f"*estimated* to have a separately mapped sidewalk when ≥ {pct(se['min_share'])} of its length lies within "
      f"{se['buffer_m']:g} m of a `footway=sidewalk` line: adds {pct(se['inferred_without_tag_share'])} of road "
      f"length; {pct(se['unknown_share'])} remains unknown.")
    w(f"- **Speed limit**: observed on {pct(me['observed_share'])} of road length; estimated from the median observed "
      f"value of the same class on {pct(me['estimated_by_class_share'])} (medians: "
      + ", ".join(f"{k} {v:g}" for k, v in me["class_medians_kmh"].items())
      + f" km/h); fallback {me['fallback_kmh']:g} km/h on {pct(me['fallback_share'])}.\n")

    w("## 7. Variables per dimension\n")
    w(f"Status: **usable** ≥ {pct(s.audit.usable_min_share)} observed; **limited** "
      f"{pct(s.audit.limited_min_share)}–{pct(s.audit.usable_min_share)}; **inventory** municipal dataset covering "
      "the whole area; **derived** computed from `highway`; **proxy** stands in for something not measured directly; "
      "**secondary** shown but not scored; **pending licence** audited, not scored; **dropped**/**unavailable** not used.\n")
    for dim, rows in a["dimensions"].items():
        w(f"### {NAMES[dim]}\n")
        w("| Variable | Source | Kind | Observed | With estimates | Status | Scored | Note |")
        w("|---|---|---|---:|---:|---|:-:|---|")
        for r in rows:
            w(f"| {r['variable']} | {r['source']} | {r['kind']} | {pct(r['observed'])} | {pct(r['with_estimates'])} | "
              f"**{r['status']}** | {'✓' if r['counted'] else '—'} | {r['note']} |")
        w("")

    w("## 8. Completeness by dimension (indicative)\n")
    w("Mean coverage of the scored variables in each dimension. Proxy and inventory variables count as "
      "covered everywhere, so a high value can rest on proxies: see the *Proxies* column. Indicative only: "
      "per-segment, length-weighted completeness is computed in Phase 4.\n")
    w("| Dimension | Scored variables | Proxies | Observed | With estimates | Available | Caveat |")
    w("|---|---|---:|---:|---:|:-:|---|")
    for dim, d in a["dimension_summary"].items():
        caveat = []
        if d["proxy_only"]:
            caveat.append("rests on proxies only")
        if d["pending_licence"]:
            caveat.append("pending licence: " + ", ".join(d["pending_licence"]))
        w(f"| {NAMES[dim]} | {', '.join(d['variables_used']) or '—'} | {d['proxy_variables']}/{len(d['variables_used'])} | "
          f"{pct(d['indicative_completeness_observed'])} | {pct(d['indicative_completeness_with_estimates'])} | "
          f"{'yes' if d['available'] else 'no'} | {'; '.join(caveat) or '—'} |")
    return "\n".join(out) + "\n"


if __name__ == "__main__":
    main()

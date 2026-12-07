"""Score every network segment with safepath_core (vectorized).

Run after download_network.py and fetch_cml_data.py (and fetch_green_areas.py for the street / green-area
classification):
    python scripts/calculate_indicators.py [--mode bike]
With --mode bike (v0.3 Phase 4, not validated): the cycling network (scripts/build_bike_network.py) is scored with
the cycling criteria into cycling.scored_file. Without it (walking):
Writes data/<profile>/processed/scored_segments.gpkg (layers `directed` for routing, `segments` for the map,
`nodes`) and data/<profile>/processed/scoring_summary.json. Prints progress with time and memory.
"""

from __future__ import annotations

import _bootstrap  # noqa: F401
import geopandas as gpd
import numpy as np
import osmnx as ox
import pandas as pd
import shapely
from _progress import Progress

from safepath_core.scoring import DIMENSION_VARIABLES, DIMENSIONS, GREEN, STREET, score_network

from app import storage
from app.core.config import get_settings
from app.core.core_params import scoring_params
from app.scoring.inputs import load_bike_layers, load_layers

LABEL_COLUMNS = [f"{v}_label" for v in dict.fromkeys(sum(DIMENSION_VARIABLES.values(), []))]
OUTSIDE = "(outside municipality)"


def unavailable_dimensions(s) -> set[str]:
    path = s.resolve(s.audit.summary_file)
    if not path.exists():
        return set()
    summary = storage.read_json(path).get("dimension_summary", {})
    return {d for d, v in summary.items() if not v.get("available", False)}


def length_weighted(values: pd.Series, lengths: pd.Series) -> float | None:
    m = values.notna()
    return None if not m.any() else round(float((values[m] * lengths[m]).sum() / lengths[m].sum()), 2)


def parish_of(s, geoms) -> np.ndarray | None:
    b = s.resolve(s.network.boundary_file)
    if "parishes" not in storage.list_layers(b):
        return None
    par = storage.read_layer(b, "parishes").to_crs(s.crs.projected)
    mids = gpd.GeoDataFrame(geometry=shapely.line_interpolate_point(np.asarray(geoms), 0.5, normalized=True),
                            crs=s.crs.projected)
    j = gpd.sjoin(mids, par[["freguesia", "geometry"]], how="left", predicate="within")
    j = j[~j.index.duplicated()]
    return j["freguesia"].fillna(OUTSIDE).to_numpy(dtype=object)


def main_bike(s) -> None:
    """Cycling mode: score the directed edges of the cycling network (both directions differ: grade by direction)."""
    from safepath_core.modes import BIKE
    p = Progress("scoring (bike)")
    G = storage.load_graph(s.resolve(s.cycling.network.graph_file))
    nodes, edges = ox.graph_to_gdfs(G, fill_edge_geometry=True)
    nodes, edges = nodes.reset_index(), edges.reset_index()
    del G
    edges["length_m"] = edges.geometry.length
    p(f"{len(edges)} directed edges, {len(nodes)} nodes; loading layers")
    layers = load_bike_layers(s, edges, nodes)
    edges = layers.edges
    p(f"CML cycling lines {len(layers.cycle_lanes)}, tram rails {len(layers.tram_rails)}, lamps {len(layers.lamps)}")
    params = scoring_params(s, "bike")
    res = score_network(layers, params, set(), progress=p, mode="bike")
    keep = ["u", "v", "key", "osmid", "highway", "name", "bicycle", "cycleway", "oneway", "surface", "length",
            "length_m", "grade_pct", "grade_max10_pct", "slope_source", "geometry"]
    scored = pd.concat([edges[[c for c in keep if c in edges]], res.variables, res.dimensions], axis=1)
    scored = gpd.GeoDataFrame(scored, geometry="geometry", crs=edges.crs)
    for c in scored.columns:  # list-valued OSM tags (merged ways) as text
        if c != "geometry" and scored[c].dtype == object:
            scored[c] = scored[c].map(lambda v: ";".join(map(str, v)) if isinstance(v, list) else v)
    parish = parish_of(s, scored.geometry.values)
    if parish is not None:
        scored["parish"] = parish
    out = s.resolve(s.cycling.scored_file)
    p(f"writing {out.name}")
    if out.exists():
        out.unlink()
    storage.write_layer(scored, out, "directed")
    storage.write_layer(gpd.GeoDataFrame(nodes[["osmid", "x", "y"]], geometry=nodes.geometry.values, crs=edges.crs),
                        out, "nodes")
    L = scored["length_m"]
    summary = {"mode": "bike", "validated": False, "directed_edges": len(scored),
               "directed_length_km": round(float(L.sum()) / 1000, 1), "dimensions": {}, "labels_by_length": {}}
    for dim in BIKE.dimensions:
        sc = scored[f"{dim}_score"]
        summary["dimensions"][dim] = {"length_weighted_mean": length_weighted(sc, L),
                                      "share_of_length_with_score": round(float(L[sc.notna()].sum() / L.sum()), 4)}
    for v in BIKE.variables:
        lab = scored[f"{v}_label"].astype(object)
        summary["labels_by_length"][v] = {str(k): round(float(L[lab == k].sum() / L.sum()), 4)
                                          for k in sorted(lab.dropna().unique())}
    inf = scored["cycle_infrastructure_raw"].astype(str)
    summary["infrastructure_km"] = {k: round(float(L[inf == k].sum()) / 1000, 1) for k in sorted(inf.unique())}
    summary["infrastructure_source_km"] = {k: round(float(L[scored["cycle_infrastructure_source"] == k].sum()) / 1000, 1)
                                           for k in ("osm", "inventory")}
    summary["tram_rails_km"] = round(float(L[scored["tram_rails"].astype(bool)].sum()) / 1000, 1)
    summary["overall_default"] = {"length_weighted_mean": length_weighted(scored["overall_default"], L)}
    summary["run"] = p.summary()
    storage.write_json(summary, out.with_name("scoring_summary_bike.json"))
    p(f"wrote {out} ({len(scored)} directed edges) and scoring_summary_bike.json")


def main() -> None:
    s = get_settings()
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("--mode", default="walk", choices=["walk", "bike"])
    if ap.parse_args().mode == "bike":
        return main_bike(s)
    p = Progress("scoring")
    p(f"profile {s.profile}: loading the network graph")
    G = storage.load_graph(s.resolve(s.network.graph_file))
    nodes, edges = ox.graph_to_gdfs(G, fill_edge_geometry=True)
    nodes, edges = nodes.reset_index(), edges.reset_index()
    del G
    edges["length_m"] = edges.geometry.length
    p(f"{len(edges)} directed edges, {len(nodes)} nodes; loading layers")
    layers = load_layers(s, edges, nodes)
    edges = layers.edges  # with the slope columns when computed (v0.3)
    p(f"lamps {len(layers.lamps)}, activity {len(layers.activity)}, live trees {len(layers.live_trees)}, "
      f"parks {len(layers.parks)}, green areas {0 if layers.green_areas is None else len(layers.green_areas)}, "
      f"inventory coverage {'study area' if layers.lamps_coverage is not None else 'everywhere'}")
    unavailable = unavailable_dimensions(s)
    params = scoring_params(s)
    res = score_network(layers, params, unavailable, progress=p)
    v, d = res.variables, res.dimensions
    if res.inherited_dimensions:
        p(f"carriageways inheriting sidewalk scores ({', '.join(res.inherited_dimensions)}): "
          f"{int(d[f'{res.inherited_dimensions[0]}_inherited'].sum())} directed edges")

    keep = ["u", "v", "key", "osmid", "highway", "name", "footway", "crossing", "length", "length_m",
            "grade_pct", "grade_max10_pct", "slope_source", "geometry"]
    scored = pd.concat([edges[[c for c in keep if c in edges]], v, d], axis=1).set_geometry("geometry")
    parish = parish_of(s, scored.geometry.values)
    if parish is not None:
        scored["parish"] = parish
    out = s.resolve(s.scoring.scored_file)
    p("writing scored_segments.gpkg")
    if out.exists():
        out.unlink()
    storage.write_layer(scored, out, "directed")
    seg = scored[scored["u"] <= scored["v"]]  # one row per physical segment (the reverse edge has the same values)
    storage.write_layer(seg, out, "segments")
    storage.write_layer(gpd.GeoDataFrame(nodes[["osmid", "x", "y"]], geometry=nodes.geometry.values, crs=edges.crs),
                        out, "nodes")

    p("summary")
    L = seg["length_m"]
    summary = {"profile": s.profile, "segments": int(len(seg)), "length_km": round(float(L.sum()) / 1000, 2),
               "unavailable_dimensions": sorted(unavailable), "dimensions": {}, "labels_by_length": {},
               "maxspeed_class_medians": res.maxspeed_medians,
               "sidewalk_inference": {"max_angle_deg": params.estimation.sidewalk_inference_max_angle_deg}}
    for dim in DIMENSIONS:
        sc = seg[f"{dim}_score"]
        summary["dimensions"][dim] = {
            "length_weighted_mean": length_weighted(sc, L),
            "share_of_length_with_score": round(float(L[sc.notna()].sum() / L.sum()), 4),
            "quantiles": {q: (None if sc.notna().sum() == 0 else round(float(sc.quantile(q)), 1)) for q in (0.1, 0.5, 0.9)},
            "completeness_length_weighted": length_weighted(seg[f"{dim}_completeness"], L),
            "observed_share_length_weighted": length_weighted(seg[f"{dim}_observed_share"], L),
        }
    for c in LABEL_COLUMNS:
        lab = seg[c].astype(object)
        summary["labels_by_length"][c.removesuffix("_label")] = {
            str(k): round(float(L[lab == k].sum() / L.sum()), 4) for k in sorted(lab.dropna().unique())}
    summary["overall_default"] = {"length_weighted_mean": length_weighted(seg["overall_default"], L),
                                  "completeness_length_weighted": length_weighted(seg["completeness_default"], L)}
    summary["day"] = {"perceived_safety_length_weighted_mean": length_weighted(seg["perceived_safety_score_day"], L),
                      "overall_default_length_weighted_mean": length_weighted(seg["overall_default_day"], L),
                      "excluded_variables": sorted(params.periods.get("day", {}).get("exclude_variables", []))}
    sw = seg[seg["footway"].astype(str) == "sidewalk"]
    cw = seg[seg["parallel_sidewalk"].astype(bool)]
    summary["sidewalk_vs_parallel_carriageway"] = {
        k: {"sidewalk_footways": length_weighted(sw[f"{k}_score"], sw["length_m"]),
            "carriageway_with_parallel_sidewalk": length_weighted(cw[f"{k}_score"], cw["length_m"])}
        for k in ("accessibility", "road_safety")}
    summary["sidewalk_vs_parallel_carriageway"]["carriageway_length_km"] = round(float(cw["length_m"].sum()) / 1000, 2)
    noa = seg[seg["parallel_sidewalk_no_angle"].astype(bool)]
    summary["sidewalk_inference"].update({
        "inferred_km_without_angle_check": round(float(noa["length_m"].sum()) / 1000, 2),
        "inferred_km": round(float(cw["length_m"].sum()) / 1000, 2)})
    if seg["setting"].notna().any():
        wk = pd.to_numeric(seg["no_lamps_nearby"], errors="coerce") == 1
        mk = seg["lighting_masked"].astype(bool)
        summary["setting"] = {
            k: {"km": round(float(L[seg["setting"] == k].sum()) / 1000, 1),
                "no_lamps_nearby_km": round(float(L[(seg["setting"] == k) & wk].sum()) / 1000, 1),
                "unmanaged_lighting_km": round(float(L[(seg["setting"] == k) & mk].sum()) / 1000, 1)}
            for k in (STREET, GREEN)}
        summary["setting"]["lamp_indicator"] = s.scoring.lamp_distance_indicator.model_dump()
    summary["run"] = p.summary()
    storage.write_json(summary, s.resolve(s.scoring.scored_file).with_name("scoring_summary.json"))
    p(f"wrote {s.scoring.scored_file} ({len(seg)} segments) and scoring_summary.json")


if __name__ == "__main__":
    main()

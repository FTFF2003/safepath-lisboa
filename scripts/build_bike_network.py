"""Cycling network (v0.3 Phase 4, not validated).

    python scripts/build_bike_network.py [--refresh]

1. Download from OSM (Overpass, OSMnx) the ways a bicycle may use in the network area, unsimplified, with one-way
   streets respected (OSMnx network_type "bike": oneway, oneway=-1, roundabouts); steps, motorways, platforms,
   corridors and ways with bicycle=no|use_sidepath are left out by the query. Kept verbatim in
   cycling.network.raw_graph_file (reused unless --refresh).
2. Rules (on the unsimplified edges, one OSM way each):
   - excluded: excluded_highways ("vias rápidas": trunk, motorway and their links) and motorroad=yes; road
     tunnels of motor-traffic classes without explicit bicycle access (as in the walking network);
     access=no|private without explicit bicycle access;
   - pedestrian and off-road ways (footway, pedestrian, path, track) only with bicycle=yes|designated|permissive|
     dismount, or when they lie on a shared CML line ("Percurso Ciclopedonal", "Trilho", "Zona de Coexistência")
     and are not a sidewalk or a crossing (footway=sidewalk|crossing);
   - bicycle=dismount: kept, flagged `dismount` (walking speed and a cost penalty in the scoring/routing).
3. Simplify (keeping the cycling tags apart), project to EPSG:3763, keep the largest (weakly connected) component.
4. Contraflow: one-way edges get the reverse edge when OSM allows it (oneway:bicycle=no, cycleway*=opposite*) or the
   CML marks a "Contrassentido" on it; the added edges are flagged `contraflow`.
Output: cycling.network.graph_file and data/<profile>/processed/bike_network_summary.json.
"""

from __future__ import annotations

import argparse
import json
import time
from collections import Counter

import _bootstrap  # noqa: F401
import networkx as nx
import numpy as np
import osmnx as ox
import shapely
from shapely.geometry import LineString

from app import storage
from app.core.config import get_settings
from app.network.build import configure_osmnx, largest_component, project, set_projected_lengths
from app.network.tags import MOTOR_TUNNEL_CLASSES
from safepath_core import geometry as geo

BIKE_TAGS = ["bicycle", "oneway", "oneway:bicycle", "cycleway", "cycleway:left", "cycleway:right", "cycleway:both",
             "segregated", "motorroad", "access", "busway", "bridge", "tunnel", "layer", "surface", "smoothness",
             "maxspeed", "lanes", "highway", "name", "junction", "service", "foot", "width"]
FILTER = ('["highway"]["area"!~"yes"]'
          '["highway"!~"abandoned|bus_guideway|construction|corridor|elevator|escalator|motor|no|planned|platform|'
          'proposed|raceway|razed|rest_area|services|steps|bridleway"]'
          '["bicycle"!~"no|use_sidepath"]["service"!~"private"]')


def first(v):
    if isinstance(v, list):
        return str(v[0]) if v else None
    return None if v is None else str(v)


def values(v) -> list[str]:
    return [str(x) for x in v] if isinstance(v, list) else ([] if v is None else [str(v)])


def cml_lines(s):
    path = s.resolve(s.cycling.cycling_file)
    if "cml_cycleway" not in storage.list_layers(path):
        raise SystemExit(f"{path} has no layer cml_cycleway: run scripts/fetch_cycling_data.py first")
    return storage.read_layer(path, "cml_cycleway").to_crs(s.crs.projected)


def on_lines(lines: np.ndarray, targets: np.ndarray, n) -> np.ndarray:
    """Edges lying along target lines: share within n.cml_match_m >= n.cml_match_share and running parallel."""
    if len(targets) == 0 or len(lines) == 0:
        return np.zeros(len(lines), bool)
    near = geo.share_near(lines, targets, n.cml_match_m)
    par = geo.parallel_points_share(lines, targets, n.cml_match_m, n.cml_match_max_angle_deg, 2.0)
    return (near >= n.cml_match_share) & (np.nan_to_num(par) >= 0.5)


def main() -> None:
    s = get_settings()
    n = s.cycling.network
    ap = argparse.ArgumentParser()
    ap.add_argument("--refresh", action="store_true", help="download again instead of reusing the raw graph")
    args = ap.parse_args()
    t0 = time.time()
    configure_osmnx(s)
    ox.settings.useful_tags_way = sorted(set(ox.settings.useful_tags_way) | set(BIKE_TAGS))
    raw_path = s.resolve(n.raw_graph_file)
    if raw_path.exists() and not args.refresh:
        G = storage.load_graph(raw_path)
        print(f"raw graph reused: {raw_path}", flush=True)
    else:
        area = storage.read_layer(s.resolve(s.network.boundary_file), "network_area").to_crs(4326).union_all()
        print("downloading the cycling network from Overpass...", flush=True)
        G = ox.graph_from_polygon(area, network_type="bike", custom_filter=FILTER, simplify=False, retain_all=True,
                                  truncate_by_edge=False)
        storage.save_graph(G, raw_path)
    print(f"raw: {G.number_of_nodes()} nodes, {G.number_of_edges()} directed edges ({time.time() - t0:.0f} s)",
          flush=True)

    # --- rules on the unsimplified (projected) edges ---
    Gp = project(G, s)
    set_projected_lengths(Gp)
    keys = list(Gp.edges(keys=True))
    data = [Gp.edges[k] for k in keys]
    lines = np.array([d["geometry"] for d in data], dtype=object)
    cml = cml_lines(s)
    on_cml = on_lines(lines, geo.as_array(cml.geometry), n)
    # a path/footway enters through the CML only on a shared off-road line, and never if it is a sidewalk or a
    # crossing (a sidewalk beside a CML track runs parallel to it but is not open to bicycles)
    shared = cml[cml["TIPOLOGIA"].astype(str).isin(["Percurso Ciclopedonal", "Trilho", "Zona de Coexistência"])]
    on_shared = on_lines(lines, geo.as_array(shared.geometry), n)
    sidewalk = np.array([first(d.get("footway")) in ("sidewalk", "crossing") for d in data])
    removed = Counter()
    drop = []
    for k, d, cm, cs, sw in zip(keys, data, on_cml, on_shared, sidewalk):
        hw = first(d.get("highway")) or ""
        bike = first(d.get("bicycle")) or ""
        access = first(d.get("access")) or ""
        why = None
        if hw in n.excluded_highways or first(d.get("motorroad")) == "yes":
            why = "fast road"
        elif (first(d.get("tunnel")) in ("yes", "true", "1") and hw in MOTOR_TUNNEL_CLASSES
              and bike not in n.bicycle_allowed):
            why = "road tunnel"
        elif access in ("no", "private") and bike not in n.bicycle_allowed:
            why = "access=no|private"
        elif hw in n.pedestrian_highways and bike not in n.bicycle_allowed and (not cs or sw):
            why = f"{hw} without bicycle access"
        if why:
            removed[why] += 1
            drop.append(k)
        else:
            d["dismount"] = bike == "dismount"
            d["on_cml"] = bool(cm)
    L_removed = sum(Gp.edges[k]["length"] for k in drop)
    G.remove_edges_from(drop)
    G.remove_nodes_from(list(nx.isolates(G)))
    dropped = set(drop)
    for k in keys:
        if k not in dropped and G.has_edge(*k):
            G.edges[k]["dismount"] = Gp.edges[k].get("dismount", False)
            G.edges[k]["on_cml"] = Gp.edges[k].get("on_cml", False)
    print(f"rules: removed {sum(removed.values())} directed edges ({L_removed / 1000:.1f} km): {dict(removed)}",
          flush=True)

    # --- simplify, project, largest component ---
    differ = ["highway", "bicycle", "oneway", "oneway:bicycle", "cycleway", "cycleway:left", "cycleway:right",
              "cycleway:both", "segregated", "surface", "maxspeed", "lanes", "busway", "bridge", "tunnel",
              "dismount", "on_cml", "name"]
    Gs = ox.simplify_graph(G, edge_attrs_differ=differ)
    Gs = project(Gs, s)
    Gs, lcc = largest_component(Gs)
    set_projected_lengths(Gs)

    # --- contraflow ---
    contra_cml = cml[cml["TIPOLOGIA"].astype(str) == "Contrassentido"]
    ekeys = list(Gs.edges(keys=True))
    edata = [Gs.edges[k] for k in ekeys]
    oneway = np.array([any(v in ("True", "true", "yes", "1", "-1") for v in values(d.get("oneway"))) for d in edata])
    have = {(u, v) for u, v, _ in ekeys}
    one_idx = [i for i in np.flatnonzero(oneway) if (ekeys[i][1], ekeys[i][0]) not in have]
    osm_contra = np.array([any(v == "no" for v in values(edata[i].get("oneway:bicycle")))
                           or any("opposite" in v for k_ in ("cycleway", "cycleway:left", "cycleway:right",
                                                             "cycleway:both") for v in values(edata[i].get(k_)))
                           for i in one_idx], dtype=bool)
    cml_contra = on_lines(np.array([edata[i]["geometry"] for i in one_idx], dtype=object),
                          geo.as_array(contra_cml.geometry), n) if one_idx else np.zeros(0, bool)
    added, added_L, src = 0, 0.0, Counter()
    for i, oc, cc in zip(one_idx, osm_contra, cml_contra):
        if not (oc or cc):
            continue
        u, v, k = ekeys[i]
        d = dict(edata[i])
        d["geometry"] = LineString(list(d["geometry"].coords)[::-1])
        d["contraflow"] = True
        d["reversed"] = not bool(d.get("reversed", False))
        Gs.add_edge(v, u, **d)
        added += 1
        added_L += d["length"]
        src["osm" if oc else "cml"] += 1
    print(f"contraflow: {added} reverse edges added ({added_L / 1000:.1f} km; source {dict(src)})", flush=True)

    out = s.resolve(n.graph_file)
    storage.save_graph(Gs, out)
    L = sum(d["length"] for _, _, d in Gs.edges(data=True))
    hw = Counter()
    for _, _, d in Gs.edges(data=True):
        hw[first(d.get("highway"))] += d["length"] / 1000
    summary = {"nodes": Gs.number_of_nodes(), "directed_edges": Gs.number_of_edges(),
               "directed_length_km": round(L / 1000, 1), "removed_by_rule": dict(removed),
               "removed_km": round(L_removed / 1000, 1), "largest_component": lcc,
               "oneway_directed_edges": int(oneway.sum()), "contraflow_added": added,
               "contraflow_km": round(added_L / 1000, 1), "contraflow_source": dict(src),
               "dismount_edges": int(sum(bool(d.get("dismount")) for _, _, d in Gs.edges(data=True))),
               "on_cml_edges": int(sum(bool(d.get("on_cml")) for _, _, d in Gs.edges(data=True))),
               "km_by_highway": {k: round(v, 1) for k, v in hw.most_common(15)}, "seconds": round(time.time() - t0)}
    (s.resolve(s.scoring.scored_file).parent / "bike_network_summary.json").write_text(
        json.dumps(summary, indent=1, default=str), encoding="utf-8")
    print(json.dumps(summary, indent=1, default=str))
    print(f"wrote {out}")


if __name__ == "__main__":
    main()

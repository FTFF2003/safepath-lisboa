"""Longitudinal slope of every directed walking edge from the DGT LiDAR MDT 2 m (v0.3 Phase 2).

    python scripts/calculate_slopes.py      (before scripts/calculate_indicators.py)

Reads the routing graph and the terrain tiles (settings.slopes.terrain_dir) and writes settings.slopes.output_file:
one row per directed edge (u, v, key) with grade_pct (signed, direction of travel), grade_max10_pct and
slope_source. Method in backend/app/scoring/slopes.py and documentation/methodology.md, section 19.
"""

from __future__ import annotations

import argparse
import json
import time

import _bootstrap  # noqa: F401
import numpy as np
import osmnx as ox

from app import storage
from app.core.config import get_settings
from app.scoring.slopes import TerrainModel, edge_slopes, structure_mask


def main() -> None:
    s = get_settings()
    ap = argparse.ArgumentParser()
    ap.add_argument("--mode", default="walk", choices=["walk", "bike"])
    mode = ap.parse_args().mode
    if not s.slopes.enabled:
        raise SystemExit(f"slopes are not enabled for profile {s.profile} (slopes.enabled)")
    t0 = time.time()
    G = storage.load_graph(s.resolve(s.network.graph_file if mode == "walk" else s.cycling.network.graph_file))
    nodes, edges = ox.graph_to_gdfs(G, fill_edge_geometry=True)
    nodes, edges = nodes.reset_index(), edges.reset_index()
    del G
    print(f"{len(edges)} directed edges, {len(nodes)} nodes; terrain {s.slopes.terrain_dir}", flush=True)
    terrain = TerrainModel(str(s.resolve(s.slopes.terrain_dir)))
    sl = edge_slopes(edges, nodes, terrain, s.slopes.short_edge_baseline_m, s.slopes.window_m, s.slopes.sample_step_m)
    out = edges[["u", "v", "key"]].join(sl)
    path = s.resolve(s.slopes.output_file if mode == "walk" else s.cycling.slopes_file)
    out.to_csv(path, index=False)
    L = edges.geometry.length
    st = structure_mask(edges)
    summary = {
        "directed_edges": len(out), "with_grade": int(out.grade_pct.notna().sum()),
        "structure_edges": int(st.sum()), "unanchored_structure_nodes": int(sl.attrs.get("unanchored_nodes", 0)),
        "sources": out.slope_source.value_counts(dropna=False).to_dict(),
        "share_length_ge_5pct": round(float(L[out.grade_pct.abs() >= 5].sum() / L.sum()), 4),
        "reverse_sign_check_max_abs": None, "tiles": len(terrain.tiles), "seconds": round(time.time() - t0, 1)}
    # the reverse edge of a two-way segment (same nodes, same length) must have the opposite grade
    chk = out.assign(Lr=L.round(2).values)
    m = chk.merge(chk, left_on=["u", "v", "Lr"], right_on=["v", "u", "Lr"], suffixes=("", "_r"))
    if len(m):
        summary["reverse_sign_check_max_abs"] = round(float(np.nanmax(np.abs(m.grade_pct + m.grade_pct_r))), 3)
    print(json.dumps(summary, indent=1, default=str))
    print(f"wrote {path}")


if __name__ == "__main__":
    main()

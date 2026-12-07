"""Remove from the walking network the ways closed to pedestrians (v0.2, decision 2026-11-26).

    python scripts/fetch_osm_restrictions.py   # once: OSM ways with pedestrian restrictions
    python scripts/refine_network.py

Starts from the network as downloaded (kept as <graph>_unrefined.graphml the first time), removes edges of ways
with motorroad=yes, foot=no|use_sidepath, or access=no|private without foot=yes|designated|permissive, and the
manual rules of network.pedestrian_exclusions, keeps the largest component, and rewrites the graph, segments.gpkg
and the network metadata. Run calculate_indicators.py and the audits afterwards.
"""

from __future__ import annotations

import shutil

import _bootstrap  # noqa: F401

from app import storage
from app.core.config import get_settings
from app.network import build


def main() -> None:
    s = get_settings()
    cfg = s.network.pedestrian_exclusions
    if not cfg.enabled:
        print(f"profile {s.profile}: pedestrian exclusions disabled; nothing to do")
        return
    graph = s.resolve(s.network.graph_file)
    unrefined = graph.with_name(graph.stem + "_unrefined.graphml")
    if not unrefined.exists():
        shutil.copy2(graph, unrefined)
    print(f"profile {s.profile}: loading {unrefined.name}", flush=True)
    G = storage.load_graph(unrefined)
    ways = storage.read_layer(s.resolve(s.network.raw_features_file).with_name("osm_pedestrian_restrictions.gpkg"), "ways")
    restricted = build.restricted_way_ids(ways)
    n0, m0 = G.number_of_nodes(), G.number_of_edges()
    stats = build.remove_non_pedestrian(G, restricted, cfg.manual)
    G, lcc = build.largest_component(G)
    stats.update({"restricted_ways_in_osm": len(restricted), "nodes_before": n0, "edges_before": m0,
                  "largest_component": lcc, "nodes_after": G.number_of_nodes(), "edges_after": G.number_of_edges()})
    print(f"removed {stats['directed_edges_removed']} directed edges; by reason (directed km): "
          f"{stats['directed_km_by_reason']}; then {lcc['edges_dropped']} more outside the largest component", flush=True)
    for name, km in list(stats["directed_km_by_name"].items())[:12]:
        print(f"  {name}: {km} km (directed)")
    storage.save_graph(G, graph)
    seg = s.resolve(s.network.segments_file)
    storage.write_layer(build.undirected_edges_gdf(G), seg, "edges")
    storage.write_layer(build.nodes_gdf(G), seg, "nodes")
    meta_path = s.resolve(s.network.metadata_file)
    meta = storage.read_json(meta_path)
    meta.setdefault("processing", {})["pedestrian_exclusions"] = stats
    meta["validation"] = build.validate_graph(G, s)
    storage.write_json(meta, meta_path)
    print(f"network now {G.number_of_nodes()} nodes, {G.number_of_edges()} directed edges; wrote graph, segments, metadata")


if __name__ == "__main__":
    main()

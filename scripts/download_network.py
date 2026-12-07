"""Download, validate and persist the pilot pedestrian network and OSM features.

Run once:  python scripts/download_network.py
Outputs (paths from the profile configuration):
  data/<profile>/raw/       unsimplified raw graph (WGS84), raw OSM features
  data/<profile>/networks/  simplified, projected (EPSG:3763), largest component graph (GraphML)
  data/<profile>/processed/ study area boundary, segments, nodes, features (GeoPackage), metadata (JSON)
"""

import argparse

import _bootstrap  # noqa: F401
import geopandas as gpd

from app import storage
from app.core.config import get_settings
from app.network import build


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--force", action="store_true", help="re-download even if the graph exists")
    args = parser.parse_args()

    s = get_settings()
    graph_path = s.resolve(s.network.graph_file)
    if graph_path.exists() and not args.force:
        print(f"Graph already exists at {graph_path}. Use --force to download again.")
        return

    build.configure_osmnx(s)

    print(f"Study area: {s.study_area.place_name}")
    area = build.get_study_area(s)
    print(f"  method: {area.method}")
    for k, v in area.info.items():
        print(f"  {k}: {v}")

    boundary = gpd.GeoDataFrame({"name": [s.study_area.place_name], "method": [area.method]},
                                geometry=[area.polygon_wgs84], crs=s.crs.geographic)
    storage.write_layer(boundary.to_crs(s.crs.projected), s.resolve(s.network.boundary_file), "study_area")
    net_area = gpd.GeoDataFrame({"name": [f"{s.study_area.place_name} + {s.study_area.network_buffer_m:g} m"]},
                                geometry=[area.network_polygon_wgs84], crs=s.crs.geographic)
    storage.write_layer(net_area.to_crs(s.crs.projected), s.resolve(s.network.boundary_file), "network_area")
    if area.method == "caop_municipality":
        from app.network.parishes import parishes
        par = parishes(s, s.study_area.caop_municipality)
        storage.write_layer(par, s.resolve(s.network.boundary_file), "parishes")
        print(f"  parishes ({s.boundaries.version}): {len(par)}")

    print("Downloading pedestrian network (unsimplified)...")
    G_raw = build.download_raw_graph(area, s)
    print(f"  raw: {G_raw.number_of_nodes()} nodes, {G_raw.number_of_edges()} directed edges")
    storage.save_graph(G_raw, s.resolve(s.network.raw_graph_file))

    print("Processing: simplify, project to", s.crs.projected, ", largest component, projected lengths...")
    G, G_unsimp, stats = build.process_graph(G_raw, s)
    lcc = stats["largest_component"]
    print(f"  components before: {lcc['components_before']}; "
          f"dropped {lcc['nodes_dropped']} nodes and {lcc['edges_dropped']} directed edges")

    validation = build.validate_graph(G, s)
    validation_unsimp = build.validate_graph(G_unsimp, s)
    print("Validation (simplified graph):")
    for k, v in validation.items():
        print(f"  {k}: {v}")

    storage.save_graph(G, graph_path)

    segments_path = s.resolve(s.network.segments_file)
    storage.write_layer(build.undirected_edges_gdf(G), segments_path, "edges")
    storage.write_layer(build.undirected_edges_gdf(G_unsimp), segments_path, "edges_unsimplified")
    storage.write_layer(build.nodes_gdf(G), segments_path, "nodes")

    print("Downloading point and polygon features...")
    raw_features = build.download_features(area, s)
    print(f"  {len(raw_features)} features")
    storage.write_layer(raw_features, s.resolve(s.network.raw_features_file), "osm_features_raw")
    features_path = s.resolve(s.network.features_file)
    for layer, gdf in build.split_features(raw_features, s).items():
        storage.write_layer(gdf, features_path, layer)
        print(f"  {layer}: {len(gdf)}")

    storage.write_json(build.metadata(area, s, stats, validation, validation_unsimp),
                       s.resolve(s.network.metadata_file))
    print("Done.")


if __name__ == "__main__":
    main()

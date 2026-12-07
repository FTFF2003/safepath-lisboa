"""Download, process and validate the pilot pedestrian network.

All lengths are computed in the projected CRS from config (EPSG:3763).
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from datetime import datetime, timezone

import geopandas as gpd
import networkx as nx
import osmnx as ox
from shapely.geometry import LineString, Point
from shapely.geometry.base import BaseGeometry

from app.core.config import Settings
from app.network.tags import (
    EXTRA_WAY_TAGS, FEATURE_QUERIES, FOOT_ALLOWED_VALUES, MOTOR_TUNNEL_CLASSES, NODE_TAGS,
    SIMPLIFY_DIFFER_TAGS, SIMPLIFY_KEEP_NODE_TAGS, SPEC_WAY_TAGS, feature_tag_filter,
)


def configure_osmnx(settings: Settings) -> None:
    ox.settings.useful_tags_way = sorted(set(ox.settings.useful_tags_way) | set(SPEC_WAY_TAGS) | set(EXTRA_WAY_TAGS))
    ox.settings.useful_tags_node = sorted(set(ox.settings.useful_tags_node) | set(NODE_TAGS))
    ox.settings.use_cache = True
    ox.settings.cache_folder = str(settings.resolve(settings.network.osmnx_cache_folder))
    ox.settings.log_console = False
    ox.settings.requests_timeout = 300


# --- study area --------------------------------------------------------------

@dataclass
class StudyArea:
    polygon_wgs84: BaseGeometry          # where clicks are accepted
    method: str  # "geocoded_polygon", "point_radius_fallback" or "caop_municipality"
    info: dict
    network_polygon_wgs84: BaseGeometry | None = None  # study area + margin: what is downloaded


def with_network_margin(area: StudyArea, settings: Settings) -> StudyArea:
    poly = gpd.GeoSeries([area.polygon_wgs84], crs=settings.crs.geographic).to_crs(settings.crs.projected)
    margin = poly.buffer(settings.study_area.network_buffer_m).to_crs(settings.crs.geographic).iloc[0]
    area.network_polygon_wgs84 = margin
    return area


def get_study_area(settings: Settings) -> StudyArea:
    sa = settings.study_area
    reason = None
    if sa.source == "caop_municipality":
        from app.network.parishes import municipality

        m = municipality(settings, sa.caop_municipality)
        row = m.iloc[0]
        info = {"source": settings.boundaries.version, "municipio": row["municipio"], "dtmn": row["dtmn"],
                "area_ha": float(row["area_ha"]), "n_freguesias": int(row["n_freguesias"])}
        poly = m.to_crs(settings.crs.geographic).geometry.iloc[0]
        return with_network_margin(StudyArea(poly, "caop_municipality", info), settings)
    try:
        gdf = ox.geocode_to_gdf(sa.place_name)
        geom = gdf.geometry.iloc[0]
        if geom.geom_type in ("Polygon", "MultiPolygon"):
            row = gdf.iloc[0]
            info = {
                "query": sa.place_name,
                "display_name": row.get("display_name"),
                "osm_type": row.get("osm_type"),
                "osm_id": row.get("osm_id"),
                "class": row.get("class"),
                "type": row.get("type"),
                "addresstype": row.get("addresstype"),
            }
            return with_network_margin(StudyArea(geom, "geocoded_polygon", info), settings)
        reason = f"geocoder returned {geom.geom_type}, not a polygon"
    except Exception as exc:  # geocoder failure -> documented fallback
        reason = f"geocoder failed: {exc}"

    centre = gpd.GeoSeries([Point(sa.fallback_center.lon, sa.fallback_center.lat)], crs=settings.crs.geographic)
    circle = centre.to_crs(settings.crs.projected).buffer(sa.fallback_radius_m).to_crs(settings.crs.geographic)
    info = {
        "query": sa.place_name,
        "fallback_reason": reason,
        "center": sa.fallback_center.model_dump(),
        "radius_m": sa.fallback_radius_m,
    }
    return with_network_margin(StudyArea(circle.iloc[0], "point_radius_fallback", info), settings)


# --- graph -------------------------------------------------------------------

def download_raw_graph(area: StudyArea, settings: Settings) -> nx.MultiDiGraph:
    """Unsimplified, all components, unprojected, for the study area + margin. Kept untouched in data/<profile>/raw."""
    return ox.graph_from_polygon(
        area.network_polygon_wgs84,
        network_type=settings.network.network_type,
        simplify=False,
        retain_all=True,
        truncate_by_edge=False,
    )


def _edge_line(G: nx.MultiDiGraph, u, v, data) -> LineString:
    geom = data.get("geometry")
    if geom is not None:
        return geom
    return LineString([(G.nodes[u]["x"], G.nodes[u]["y"]), (G.nodes[v]["x"], G.nodes[v]["y"])])


def set_projected_lengths(G: nx.MultiDiGraph) -> None:
    """Replace OSMnx great-circle lengths with lengths measured in the projected CRS.
    The original value is kept as length_gc for validation."""
    for u, v, k, data in G.edges(keys=True, data=True):
        line = _edge_line(G, u, v, data)
        data["geometry"] = line
        data["length_gc"] = data.get("length")
        data["length"] = float(line.length)


def largest_component(G: nx.MultiDiGraph) -> tuple[nx.MultiDiGraph, dict]:
    n_nodes, n_edges = G.number_of_nodes(), G.number_of_edges()
    n_components = nx.number_weakly_connected_components(G)
    H = ox.truncate.largest_component(G, strongly=False)
    stats = {
        "components_before": n_components,
        "nodes_before": n_nodes,
        "edges_before": n_edges,
        "nodes_after": H.number_of_nodes(),
        "edges_after": H.number_of_edges(),
        "nodes_dropped": n_nodes - H.number_of_nodes(),
        "edges_dropped": n_edges - H.number_of_edges(),
    }
    return H, stats


def project(G: nx.MultiDiGraph, settings: Settings) -> nx.MultiDiGraph:
    # Always pass to_crs: without it OSMnx projects to UTM, not EPSG:3763.
    return ox.project_graph(G, to_crs=settings.crs.projected)


def mixed_value_counts(G: nx.MultiDiGraph, tags: list[str]) -> dict:
    """After simplification an edge may merge OSM ways with different tag values (stored
    as a list). Count, per tag, edges holding more than one distinct value."""
    out = Counter()
    for _, _, data in G.edges(data=True):
        for t in tags:
            v = data.get(t)
            if isinstance(v, list) and len({str(x) for x in v}) > 1:
                out[t] += 1
    return dict(out)


def remove_motor_tunnels(G: nx.MultiDiGraph) -> dict:
    """Remove road tunnels of motor-traffic classes that lack explicit pedestrian access.
    Operates on the unsimplified graph, so each edge carries exactly one way's tags."""
    to_drop, length, names = [], 0.0, Counter()
    for u, v, k, d in G.edges(keys=True, data=True):
        tunnel = str(d.get("tunnel", "")).lower()
        if tunnel not in ("yes", "true", "1"):
            continue
        if d.get("highway") not in MOTOR_TUNNEL_CLASSES:
            continue
        if str(d.get("foot", "")).lower() in FOOT_ALLOWED_VALUES:
            continue
        to_drop.append((u, v, k))
        length += float(d.get("length", 0.0))
        names[str(d.get("name", "(unnamed)"))] += 1
    G.remove_edges_from(to_drop)
    G.remove_nodes_from(list(nx.isolates(G)))
    return {"directed_edges_removed": len(to_drop),
            "directed_length_removed_m": round(length, 1),
            "names": dict(names)}


def process_graph(G_raw: nx.MultiDiGraph, settings: Settings) -> tuple[nx.MultiDiGraph, nx.MultiDiGraph, dict]:
    """Returns (simplified projected LCC graph, unsimplified projected LCC graph, stats)."""
    G_base = G_raw.copy()
    tunnels = remove_motor_tunnels(G_base) if settings.network.exclude_motor_tunnels else None

    G_unsimp = project(G_base, settings)
    G_unsimp, lcc_unsimp = largest_component(G_unsimp)
    set_projected_lengths(G_unsimp)

    # Keep tagged nodes (crossings, kerbs, signals) as segment endpoints instead of merging them away.
    G = ox.simplify_graph(G_base.copy(), node_attrs_include=SIMPLIFY_KEEP_NODE_TAGS,
                          edge_attrs_differ=SIMPLIFY_DIFFER_TAGS)
    G = project(G, settings)
    G, lcc = largest_component(G)
    mixed = mixed_value_counts(G, SPEC_WAY_TAGS + EXTRA_WAY_TAGS)
    set_projected_lengths(G)
    return G, G_unsimp, {"motor_tunnels_removed": tunnels,
                         "simplify_edge_attrs_differ": SIMPLIFY_DIFFER_TAGS,
                         "simplify_node_attrs_include": SIMPLIFY_KEEP_NODE_TAGS,
                         "largest_component": lcc, "largest_component_unsimplified": lcc_unsimp,
                         "simplified_edges_with_mixed_values": mixed}


# --- validation --------------------------------------------------------------

def validate_graph(G: nx.MultiDiGraph, settings: Settings) -> dict:
    v = settings.network.validation
    crs_ok = str(G.graph.get("crs", "")).upper() == settings.crs.projected.upper()

    invalid_geom = zero_len = too_long = mismatch = self_loops = 0
    longest = 0.0
    for u, w, data in G.edges(data=True):
        geom = data.get("geometry")
        if geom is None or geom.is_empty or not geom.is_valid:
            invalid_geom += 1
        length = float(data.get("length", 0.0))
        longest = max(longest, length)
        if length < v.zero_length_m:
            zero_len += 1
        if length > v.max_realistic_length_m:
            too_long += 1
        gc = data.get("length_gc")
        if gc is not None:
            diff = abs(length - float(gc))
            if diff > v.length_mismatch_min_m and diff > v.length_mismatch_share * max(length, 1e-9):
                mismatch += 1
        if u == w:
            self_loops += 1

    # Parallel edges between the same ordered node pair. Identical geometry = true duplicate.
    duplicates = parallel = 0
    for u, w in {(u, w) for u, w, _ in G.edges(keys=True)}:
        edges = G.get_edge_data(u, w)
        if len(edges) > 1:
            parallel += len(edges) - 1
            geoms = [d["geometry"] for d in edges.values()]
            for i in range(len(geoms)):
                if any(geoms[i].equals_exact(geoms[j], 0.01) for j in range(i)):
                    duplicates += 1

    non_reciprocal = sum(1 for u, w, _ in G.edges(keys=True) if not G.has_edge(w, u))

    return {
        "crs": str(G.graph.get("crs")),
        "crs_is_expected": crs_ok,
        "nodes": G.number_of_nodes(),
        "directed_edges": G.number_of_edges(),
        "isolated_nodes": nx.number_of_isolates(G),
        "weakly_connected_components": nx.number_weakly_connected_components(G),
        "invalid_or_empty_geometries": invalid_geom,
        "zero_length_edges": zero_len,
        "edges_longer_than_max": too_long,
        "longest_edge_m": round(longest, 1),
        "length_mismatch_vs_great_circle": mismatch,
        "self_loops": self_loops,
        "parallel_edges": parallel,
        "duplicate_edges_identical_geometry": duplicates,
        "directed_edges_without_reverse": non_reciprocal,
    }


# --- exports -----------------------------------------------------------------

def undirected_edges_gdf(G: nx.MultiDiGraph) -> gpd.GeoDataFrame:
    """One row per physical segment (reciprocal directed edges merged)."""
    Gu = ox.convert.to_undirected(G)
    edges = ox.graph_to_gdfs(Gu, nodes=False, fill_edge_geometry=True).reset_index()
    edges = edges.rename(columns={"length": "length_m"})
    return edges


def nodes_gdf(G: nx.MultiDiGraph) -> gpd.GeoDataFrame:
    return ox.graph_to_gdfs(G, edges=False).reset_index()


def download_features(area: StudyArea, settings: Settings) -> gpd.GeoDataFrame:
    gdf = ox.features_from_polygon(area.network_polygon_wgs84, tags=feature_tag_filter())
    return gdf.reset_index()


def split_features(raw: gpd.GeoDataFrame, settings: Settings) -> dict[str, gpd.GeoDataFrame]:
    """One projected layer per feature type, keeping only the relevant columns."""
    proj = raw.to_crs(settings.crs.projected)
    layers = {}
    for layer, (key, value) in FEATURE_QUERIES.items():
        if key not in proj.columns:
            layers[layer] = proj.iloc[0:0][["geometry"]]
            continue
        mask = proj[key].notna() if value is True else proj[key] == value
        keep = [c for c in ["element", "id", key, "name", "geometry"] if c in proj.columns]
        layers[layer] = proj.loc[mask, keep].copy()
    return layers


def metadata(area: StudyArea, settings: Settings, process_stats: dict, validation: dict,
             validation_unsimplified: dict) -> dict:
    boundary = gpd.GeoSeries([area.polygon_wgs84], crs=settings.crs.geographic).to_crs(settings.crs.projected)
    net_area = gpd.GeoSeries([area.network_polygon_wgs84], crs=settings.crs.geographic).to_crs(settings.crs.projected)
    return {
        "acquired_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "source": "OpenStreetMap via Overpass API (OSMnx)",
        "licence": "ODbL 1.0 — © OpenStreetMap contributors",
        "osmnx_version": ox.__version__,
        "overpass_url": ox.settings.overpass_url,
        "network_type": settings.network.network_type,
        "study_area_method": area.method,
        "study_area_info": area.info,
        "study_area_km2": round(float(boundary.area.iloc[0]) / 1e6, 3),
        "network_buffer_m": settings.study_area.network_buffer_m,
        "network_area_km2": round(float(net_area.area.iloc[0]) / 1e6, 3),
        "crs": settings.crs.projected,
        "processing": process_stats,
        "validation": validation,
        "validation_unsimplified": validation_unsimplified,
    }


# --- pedestrian exclusions (v0.2, decision 2026-11-26) ------------------------

FOOT_ALLOWED = {"yes", "designated", "permissive"}
ACCESS_NO_CLASSES = {"motorway", "motorway_link", "trunk", "trunk_link", "primary_link", "secondary_link",
                     "tertiary_link"}


def restricted_way_ids(ways: gpd.GeoDataFrame) -> dict[int, str]:
    """OSM way id -> reason, for ways closed to pedestrians: motorroad=yes, foot=no|use_sidepath, or
    access=no|private on fast roads and links, in each case without foot=yes|designated|permissive."""
    out: dict[int, str] = {}

    def val(row, k):
        v = row.get(k)
        return None if v is None or (isinstance(v, float) and v != v) else str(v)

    for _, row in ways.iterrows():
        foot, access, motorroad = val(row, "foot"), val(row, "access"), val(row, "motorroad")
        if foot in FOOT_ALLOWED:
            continue
        if motorroad == "yes":
            out[int(row["id"])] = "motorroad=yes"
        elif foot in ("no", "use_sidepath"):
            out[int(row["id"])] = f"foot={foot}"
        elif access in ("no", "private") and val(row, "highway") in ACCESS_NO_CLASSES:
            # Elsewhere access=no is often used in Lisbon to mean "no motor vehicles" on squares and streets where
            # people walk (Largo dos Jerónimos, Rua de Belém, Pátio da Matinha), so it is trusted only on fast roads.
            out[int(row["id"])] = f"access={access}"
    return out


def _ids(v) -> list[int]:
    if isinstance(v, (list, tuple, set)):
        return [int(x) for x in v]
    if v is None:
        return []
    return [int(x) for x in str(v).split(";") if x.strip().lstrip("-").isdigit()]


def remove_non_pedestrian(G: nx.MultiDiGraph, restricted: dict[int, str], manual_rules) -> dict:
    """Remove edges of ways closed to pedestrians and edges matching the manual rules (name + highway).
    Edges that also carry a way with foot=yes are not in `restricted` (filtered by restricted_way_ids)."""
    drop, reasons, names = [], {}, {}
    for u, v, k, d in G.edges(keys=True, data=True):
        why = next((restricted[i] for i in _ids(d.get("osmid")) if i in restricted), None)
        if why is None:
            hw = d.get("highway")
            hw = hw if isinstance(hw, (list, tuple)) else [hw]
            nm = d.get("name")
            nm = nm if isinstance(nm, (list, tuple)) else [nm]
            for r in manual_rules:
                if r.name in nm and (not r.highway or any(h in r.highway for h in hw)):
                    why = f"manual: {r.name}"
                    break
        if why:
            drop.append((u, v, k))
            reasons[why] = reasons.get(why, 0.0) + float(d.get("length", 0.0))
            n = d.get("name")
            n = ";".join(map(str, n)) if isinstance(n, (list, tuple)) else (n or "(unnamed)")
            names[n] = names.get(n, 0.0) + float(d.get("length", 0.0))
    G.remove_edges_from(drop)
    G.remove_nodes_from([n for n in list(G.nodes) if G.degree(n) == 0])
    return {"directed_edges_removed": len(drop),
            "directed_km_by_reason": {k: round(v / 1000, 2) for k, v in sorted(reasons.items(), key=lambda x: -x[1])},
            "directed_km_by_name": {k: round(v / 1000, 2) for k, v in sorted(names.items(), key=lambda x: -x[1])[:25]}}

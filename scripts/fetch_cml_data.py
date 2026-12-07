"""Acquire and prepare the Câmara Municipal de Lisboa datasets for the pilot area.

Run after download_network.py:  python scripts/fetch_cml_data.py
  1. Public lighting inventory: extracts the user-supplied zip from data/shared/cml/ (left untouched),
     assigns the verified CRS, clips to the study area (+ buffer).
  2. Tree inventory (Arvoredo): queries the CML ArcGIS FeatureServer for the study-area bounding box,
     paginated with resultOffset. Every response page is saved verbatim in data/<profile>/raw/cml/arvoredo/.
Outputs: layers `cml_street_lamp` and `cml_tree` in data/<profile>/processed/features.gpkg, and
data/<profile>/raw/cml/acquisition.json with URLs, parameters, access date and licence text.
"""

from __future__ import annotations

import html
import json
import re
import zipfile
from datetime import datetime, timezone

import _bootstrap  # noqa: F401
import geopandas as gpd
import pandas as pd
import requests

from app import storage
from app.core.config import get_settings

HEADERS = {"User-Agent": "safepath-test-app/0.1"}
ARCGIS_ITEM = "https://www.arcgis.com/sharing/rest/content/items/{item}"


def study_area(s) -> tuple[gpd.GeoDataFrame, gpd.GeoSeries]:
    """Returns (network area, clip area). Features are kept for the whole routing network
    (study area + margin) plus clip_buffer_m, so segments at the network edge still see nearby features."""
    path = s.resolve(s.network.boundary_file)
    layer = "network_area" if "network_area" in storage.list_layers(path) else "study_area"
    boundary = storage.read_layer(path, layer).to_crs(s.crs.projected)
    clip = boundary.buffer(s.external.clip_buffer_m)
    return boundary, clip


def _extract_renamed(zpath, out, prefixes: dict[str, str]) -> dict:
    """Extract zip members under ASCII names (member name prefix -> stem). Original names are
    recorded; the zip itself is left untouched."""
    names = {}
    out.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(zpath) as z:
        for info in z.infolist():
            name = info.filename
            if "/" in name or "\\" in name or name.startswith(".") or ".." in name:
                raise ValueError(f"unexpected path in zip: {ascii(name)}")
            stem = prefixes.get(name[:3])
            if stem is None:
                raise ValueError(f"zip member not mapped in config member_prefixes: {ascii(name)}")
            target = out / (stem + "." + name.rsplit(".", 1)[-1].lower())
            if not target.exists():
                target.write_bytes(z.read(info))
            names[target.name] = {"original_name": ascii(name), "file_date": datetime(*info.date_time).isoformat()}
    return names


def _read_points(path, crs: str) -> tuple[gpd.GeoDataFrame, str | None]:
    g = gpd.read_file(path, engine="pyogrio")
    declared = None if g.crs is None else str(g.crs)
    return (g.set_crs(crs) if g.crs is None else g.to_crs(crs)), declared


def prepare_lighting(s, boundary, clip) -> dict:
    cfg = s.external.cml_lighting
    zpath, out = s.resolve(cfg.source_zip), s.resolve(cfg.extract_dir)
    if not zpath.exists():
        raise FileNotFoundError(f"{zpath} not found. Put the CML lighting zip there.")
    members = _extract_renamed(zpath, out, cfg.member_prefixes)

    frames, declared, per_type = [], set(), {}
    for stem in cfg.member_prefixes.values():
        g, dec = _read_points(out / f"{stem}.shp", cfg.assumed_crs)
        declared.add(dec)
        g = g[["geometry"]].copy()
        g["tipo"] = stem
        per_type[stem] = {"lisbon": int(len(g))}
        frames.append(g)
    g = gpd.GeoDataFrame(pd.concat(frames, ignore_index=True), crs=cfg.assumed_crs).to_crs(s.crs.projected)
    total = len(g)
    area = boundary.union_all()
    g = g[g.within(clip.union_all())].copy()
    for stem in per_type:
        per_type[stem]["inside_study_area"] = int(((g["tipo"] == stem) & g.within(area)).sum())
    g["source"] = "CML Instalações de Iluminação Pública"
    g["data_date"] = cfg.data_date
    storage.write_layer(g, s.resolve(s.network.features_file), "cml_street_lamp")
    inside = g[g.within(area)]

    # CRS check against the independently mapped OSM street lamps.
    osm = storage.read_layer(s.resolve(s.network.features_file), "street_lamp")
    d = gpd.sjoin_nearest(osm, g[["geometry"]], distance_col="d")["d"] if len(osm) and len(g) else None
    dup = int(inside.geometry.apply(lambda p: (round(p.x, 1), round(p.y, 1))).duplicated().sum())

    comparison = None
    if cfg.previous_version_zip and s.resolve(cfg.previous_version_zip).exists():
        prev_zip = s.resolve(cfg.previous_version_zip)
        with zipfile.ZipFile(prev_zip) as z:
            shp = next(n for n in z.namelist() if n.lower().endswith(".shp"))
            prev_dates = sorted({datetime(*i.date_time).date().isoformat() for i in z.infolist()})
        prev, _ = _read_points(f"/vsizip/{prev_zip.as_posix()}/{shp}", cfg.assumed_crs)
        prev_in = prev.to_crs(s.crs.projected)
        prev_in = prev_in[prev_in.within(area)]
        a = gpd.sjoin_nearest(prev_in[["geometry"]], inside[["geometry"]], distance_col="d")
        a = a[~a.index.duplicated()]["d"]
        b = gpd.sjoin_nearest(inside[["geometry"]], prev_in[["geometry"]], distance_col="d")
        b = b[~b.index.duplicated()]["d"]
        comparison = {
            "previous_file": str(cfg.previous_version_zip),
            "previous_file_dates": prev_dates,
            "previous_points_lisbon": int(len(prev)),
            "previous_points_inside": int(len(prev_in)),
            "previous_attributes": [c for c in prev.columns if c != "geometry"],
            "previous_matched_within_1m": round(float((a <= 1).mean()), 4),
            "previous_farther_than_20m": round(float((a > 20).mean()), 4),
            "current_matched_within_5m": round(float((b <= 5).mean()), 4),
            "current_farther_than_20m": round(float((b > 20).mean()), 4),
        }
    return {
        "dataset": "CML Instalações de Iluminação Pública (Lisboa Aberta)",
        "file": str(cfg.source_zip),
        "members": members,
        "declared_crs": sorted(str(x) for x in declared),
        "assigned_crs": cfg.assumed_crs,
        "crs_check": None if d is None else {
            "osm_lamps": int(len(osm)),
            "median_distance_to_nearest_cml_point_m": round(float(d.median()), 2),
            "share_within_5m": round(float((d <= 5).mean()), 3),
        },
        "points_total_lisbon": total,
        "points_inside_study_area": int(len(inside)),
        "points_in_clip_area": int(len(g)),
        "per_type": per_type,
        "duplicate_positions_inside": dup,
        "attributes": ["tipo (from the file: braco, coluna_suspensao, especial)"],
        "data_date": cfg.data_date,
        "licence": cfg.licence,
        "licence_verified": cfg.licence_verified,
        "comparison_with_previous": comparison,
    }


def _get(url: str, params: dict) -> requests.Response:
    r = requests.get(url, params=params, headers=HEADERS, timeout=120)
    r.raise_for_status()
    return r


def fetch_trees(s, boundary, clip) -> dict:
    cfg = s.external.cml_trees
    raw_dir = s.resolve(cfg.raw_dir)
    raw_dir.mkdir(parents=True, exist_ok=True)
    accessed = datetime.now(timezone.utc).isoformat(timespec="seconds")

    item = _get(ARCGIS_ITEM.format(item=cfg.item_id), {"f": "json"}).json()
    if "error" in item or not item.get("url"):
        raise RuntimeError(f"ArcGIS item not accessible: {item.get('error')}")
    layer_url = item["url"].rstrip("/") + f"/{cfg.layer}"
    layer = _get(layer_url, {"f": "json"}).json()
    if "error" in layer:
        raise RuntimeError(f"layer not accessible: {layer['error']}")
    storage.write_json(item, raw_dir / "item.json")
    storage.write_json(layer, raw_dir / "layer.json")

    xmin, ymin, xmax, ymax = clip.to_crs(s.crs.geographic).total_bounds
    base = {
        "where": "1=1",
        "geometry": f"{xmin},{ymin},{xmax},{ymax}",
        "geometryType": "esriGeometryEnvelope",
        "inSR": 4326,
        "spatialRel": "esriSpatialRelIntersects",
        "outFields": "*",
        "outSR": 4326,
        "orderByFields": layer.get("objectIdField") or "GESP_C_PK",
    }
    count = _get(layer_url + "/query", {**base, "returnCountOnly": "true", "f": "json"}).json()["count"]

    pages, offset, i = [], 0, 0
    page_size = min(cfg.page_size, int(layer.get("maxRecordCount") or cfg.page_size))
    while offset < count:
        r = _get(layer_url + "/query", {**base, "f": "geojson", "resultOffset": offset,
                                        "resultRecordCount": page_size})
        (raw_dir / f"page_{i:03d}.geojson").write_bytes(r.content)  # verbatim
        n = len(r.json().get("features", []))
        pages.append({"page": i, "offset": offset, "features": n})
        if n == 0:
            break
        offset += n
        i += 1

    # The pages are UTF-8; without an explicit encoding the GeoJSON driver mis-decodes accents.
    frames = [gpd.read_file(raw_dir / f"page_{p['page']:03d}.geojson", engine="pyogrio", encoding="utf-8")
              for p in pages if p["features"]]
    g = gpd.GeoDataFrame(pd.concat(frames, ignore_index=True), crs=s.crs.geographic).to_crs(s.crs.projected)
    fetched = len(g)
    g = g.drop_duplicates(subset=[base["orderByFields"]]) if base["orderByFields"] in g.columns else g
    g = g[g.within(clip.union_all())].copy()
    g["source"] = "CML arvoredo"
    # Records include empty tree pits, removed trees and stumps. Only OCUPACAO == "Árvore" is a live tree.
    # Missing OCUPACAO stays unknown (None), not "no tree".
    occ = g["OCUPACAO"].astype("string").str.strip()
    g["live_tree"] = occ.map(lambda v: None if pd.isna(v) or v == "" else v == "Árvore")
    # Parish names normalized to CAOP (e.g. "Alcantara" -> "Alcântara") when the profile has CAOP parishes.
    b_path = s.resolve(s.network.boundary_file)
    if "parishes" in storage.list_layers(b_path) and "FREG_2012" in g:
        from app.network.parishes import canonical_map
        par = storage.read_layer(b_path, "parishes")
        mapping, unmatched = canonical_map(g["FREG_2012"].dropna().unique(), par["freguesia"])
        g["parish"] = g["FREG_2012"].map(mapping)
        if unmatched:
            print(f"  WARNING: tree parish names not matched to CAOP: {unmatched}")
    storage.write_layer(g, s.resolve(s.network.features_file), "cml_tree")

    inside = g[g.within(boundary.union_all())]
    return {
        "dataset": item.get("title") + " / " + layer.get("name", ""),
        "item_url": f"https://www.arcgis.com/home/item.html?id={cfg.item_id}",
        "layer_url": layer_url,
        "owner": item.get("owner"),
        "accessed_utc": accessed,
        "item_modified_utc": datetime.fromtimestamp(item["modified"] / 1000, timezone.utc).isoformat(),
        "data_last_edit_utc": datetime.fromtimestamp(
            layer.get("editingInfo", {}).get("dataLastEditDate", 0) / 1000, timezone.utc).isoformat(),
        "native_crs": layer.get("extent", {}).get("spatialReference"),
        "licence_text": re.sub("<[^>]+>", "", html.unescape(item.get("licenseInfo") or "")).strip(),
        "access_information": item.get("accessInformation"),
        "query": {k: v for k, v in base.items()},
        "count_in_bbox": count,
        "pages": pages,
        "features_fetched": fetched,
        "features_in_clip_area": int(len(g)),
        "features_inside_study_area": int(len(inside)),
        "freg_2012_inside": inside["FREG_2012"].value_counts().to_dict() if "FREG_2012" in inside else None,
        "ocupacao_inside": inside["OCUPACAO"].value_counts(dropna=False).to_dict(),
        "attributes": [c for c in g.columns if c != "geometry"],
    }


def main() -> None:
    s = get_settings()
    boundary, clip = study_area(s)
    record = {"lighting": prepare_lighting(s, boundary, clip)}
    print("Lighting:", json.dumps(record["lighting"], ensure_ascii=False, indent=1))
    try:
        record["trees"] = fetch_trees(s, boundary, clip)
        t = record["trees"]
        print(f"Trees: {t['count_in_bbox']} in bbox, {t['features_inside_study_area']} inside the study area,"
              f" {len(t['pages'])} pages; licence: {t['licence_text']}")
    except (requests.RequestException, RuntimeError) as exc:
        record["trees"] = {"error": str(exc)}
        print("Tree inventory NOT acquired:", exc)
    storage.write_json(record, s.resolve(s.external.cml_trees.raw_dir).parent / "acquisition.json")


if __name__ == "__main__":
    main()

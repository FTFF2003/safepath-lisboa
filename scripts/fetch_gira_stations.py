"""GIRA stations from OpenStreetMap for the cycling mode (v0.3, GIRA). Locations only (decision 2026-11-30).

    python scripts/fetch_gira_stations.py               # OSM stations -> gira.stations_file
    python scripts/fetch_gira_stations.py --from-raw    # reprocess the saved Overpass answer (no request)
    python scripts/fetch_gira_stations.py --check-emel  # also compare with the EMEL open-data file (counts only)

Source (decision 2026-12-01): OpenStreetMap, amenity=bicycle_rental + network=Gira inside the study area, one Overpass
request; ODbL, attribution "Estações GIRA: © contribuidores do OpenStreetMap (ODbL)". The answer is kept verbatim in
gira.raw_dir with acquisition.json (URL, query, OSM data timestamp, licence). The EMEL file "Estações GIRA" had 150 of
about 203 stations and is NOT used as data: --check-emel downloads it into memory and reports how many stations of
each source have a station of the other within 50 m (nothing from it is written, only counts and station numbers).

Station number: the one most of OSM `ref`, the number in `official_name` ("Gira 448 - ...") and in `name` ("... Estação
448") agree on (OSM has a few slips: ref 435 on station 448, official_name 208 on station 219, a missing ref); the
fixes are recorded (ref_fix).
Stations listed in gira.disabled_stations (checked as out of service) are marked `disabled`: the app leaves them out
of the routes and shows them in another colour.

Writes gira.stations_file (layer `stations`, EPSG:3763): station_id, name, label, osm_id, osm_edited, capacity (OSM,
docks; not live), opening_hours (OSM tag; the operator's hours are in the gira settings), disabled, in_municipality,
the connection to both networks (nearest node of each network's largest strongly connected part, and its distance) and
a reachability check on the cycling network (one-way streets).
"""

from __future__ import annotations

import argparse
import json
import re
import time
from datetime import datetime, timezone

import _bootstrap  # noqa: F401
import geopandas as gpd
import numpy as np
import requests
from scipy.sparse import csr_matrix
from scipy.sparse.csgraph import connected_components, dijkstra
from scipy.spatial import cKDTree
from shapely.geometry import Point

from app import storage
from app.core.config import get_settings
from app.network.service import NetworkService

HEADERS = {"User-Agent": "safepath-test-app/0.3"}
NUM = re.compile(r"(?:Gira|Esta[çc][ãa]o)\s*(\d+)", re.IGNORECASE)


def station_number(tags: dict) -> tuple[str, str]:
    """(number, fix note): the number most of ref, official_name ("Gira 448 - ...") and name ("... Estação 448") agree
    on; on a tie, ref, then official_name. The fix is noted when ref is missing or outvoted."""
    ref = str(tags.get("ref", "")).strip()
    votes = [ref] if ref else []
    for k in ("official_name", "name"):
        m = NUM.search(str(tags.get(k, "")))
        if m:
            votes.append(m.group(1))
    if not votes:
        return "", "no number"
    best = max(dict.fromkeys(votes), key=votes.count)   # first-seen order breaks ties: ref, official_name, name
    return best, "" if best == ref else f"ref {ref or '(none)'} -> {best} (ref, official_name, name: {votes})"


def clean_name(tags: dict, num: str) -> str:
    """The place part of official_name ("Gira 448 - Praça ..."); without it, addr:street, else "Estação <n>"."""
    nm = re.sub(r"^\s*Gira\s*\d+\s*[-–]\s*", "", str(tags.get("official_name") or "")).strip()
    if not nm and not NUM.search(str(tags.get("name") or "")):
        nm = str(tags.get("name") or "").strip()
    return nm or str(tags.get("addr:street") or "") or (f"Estação {num}" if num.isdigit() else "Estação sem número nem nome no OSM")


def check_emel(url: str, st: gpd.GeoDataFrame, crs: str) -> dict:
    """Counts only: stations of each source with a station of the other within 50 m (EMEL data is not kept)."""
    recs = requests.get(url, headers=HEADERS, timeout=120).json()
    xy = gpd.GeoSeries([Point(r["longitude"], r["latitude"]) for r in recs], crs=4326).to_crs(crs)
    e = np.column_stack([xy.x, xy.y])
    o = np.column_stack([st.geometry.x, st.geometry.y])
    de, _ = cKDTree(o).query(e)
    do, _ = cKDTree(e).query(o)
    return {"url": url, "checked_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "emel_records": len(recs), "osm_stations": len(st), "emel_with_osm_within_50m": int((de <= 50).sum()),
            "osm_with_emel_within_50m": int((do <= 50).sum()), "only_osm": int((do > 50).sum()),
            "only_emel": int((de > 50).sum()),
            "only_osm_refs": sorted(st.station_id[do > 50].tolist(), key=lambda r: int(r) if r.isdigit() else 0),
            "only_emel_refs": sorted(str(recs[i]["id_expl"]) for i in np.flatnonzero(de > 50))}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--from-raw", action="store_true", help="reprocess the saved Overpass answer (no request)")
    ap.add_argument("--check-emel", action="store_true", help="compare with the EMEL open-data file (counts only)")
    args = ap.parse_args()
    s = get_settings()
    g_cfg = s.gira
    raw = s.resolve(g_cfg.raw_dir)
    raw.mkdir(parents=True, exist_ok=True)
    svc = NetworkService.from_files(s)
    muni = svc.boundary
    w, so, e, n = gpd.GeoSeries([muni.buffer(500)], crs=s.crs.projected).to_crs(4326).total_bounds
    query = f"[out:json][timeout:90];nwr{g_cfg.osm_filter}({so:.5f},{w:.5f},{n:.5f},{e:.5f});out center tags meta;"
    cache = raw / "gira_osm.json"
    if args.from_raw and cache.exists():
        data = json.loads(cache.read_text(encoding="utf-8"))
        accessed = json.loads((raw / "acquisition.json").read_text(encoding="utf-8")).get("accessed_utc", "")
    else:
        for attempt in range(4):  # Overpass answers 429/502/504 when busy
            r = requests.post(g_cfg.overpass_url, data={"data": query}, headers=HEADERS, timeout=180)
            if r.status_code not in (429, 502, 503, 504):
                break
            print(f"Overpass {r.status_code}, retrying in {30 * (attempt + 1)} s", flush=True)
            time.sleep(30 * (attempt + 1))
        r.raise_for_status()
        (raw / "gira_osm.json").write_bytes(r.content)
        data = r.json()
        accessed = datetime.now(timezone.utc).isoformat(timespec="seconds")
    base = data.get("osm3s", {}).get("timestamp_osm_base", "")
    rows, geoms = [], []
    for el in data["elements"]:
        tags = el.get("tags", {})
        lon, lat = (el["lon"], el["lat"]) if el["type"] == "node" else (el["center"]["lon"], el["center"]["lat"])
        num, fix = station_number(tags)
        if not num:  # neither ref nor a number in the names: the OSM id stands in (nothing taken from the EMEL file)
            num, fix = f"osm{el['id']}", "no number in OSM: OSM id used"
        nm = clean_name(tags, num)
        rows.append({"station_id": num, "name": nm, "label": f"{num} - {nm}" if num.isdigit() else nm,
                     "osm_id": f"{el['type']}/{el['id']}", "osm_edited": el.get("timestamp", "")[:10],
                     "capacity": int(tags["capacity"]) if str(tags.get("capacity", "")).isdigit() else None,
                     "opening_hours": tags.get("opening_hours", ""), "ref_fix": fix})
        geoms.append(Point(lon, lat))
    st = gpd.GeoDataFrame(rows, geometry=geoms, crs=4326).to_crs(s.crs.projected)
    dup = st.station_id[st.station_id.duplicated()].tolist()
    if dup:
        raise SystemExit(f"duplicate station numbers after the ref check: {dup}")
    disabled = {d.ref: d for d in g_cfg.disabled_stations}
    st["disabled"] = st.station_id.isin(disabled)
    missing = sorted(set(disabled) - set(st.station_id))
    st["in_municipality"] = st.geometry.within(muni)
    st = st[st.in_municipality].reset_index(drop=True)

    for mode in ("walk", "bike"):
        g = svc.graphs.get(mode)
        if g is None:
            raise SystemExit(f"the {mode} network is not loaded (score it first)")
        # attached to the nearest node of the network's largest strongly connected part (one-way dead ends)
        m = csr_matrix((np.ones(g.n_edges), (g.src, g.dst)), shape=(g.n_nodes, g.n_nodes))
        _, lab = connected_components(m, directed=True, connection="strong")
        main_ = np.flatnonzero(lab == np.bincount(lab).argmax())
        tree = cKDTree(np.column_stack([g.node_x[main_], g.node_y[main_]]))
        dd, ii = tree.query(np.column_stack([st.geometry.x, st.geometry.y]))
        st[f"{mode}_snap_m"] = np.round(dd, 1)
        st[f"{mode}_node"] = g.node_ids[main_[ii]].astype(np.int64)
    g = svc.graphs["bike"]
    m = csr_matrix((np.maximum(g.length, 0.01), (g.src, g.dst)), shape=(g.n_nodes, g.n_nodes))
    idx = g.node_index(st["bike_node"].to_numpy(dtype=np.int64))
    dist = dijkstra(m, directed=True, indices=idx)[:, idx]
    st["bike_reaches"] = (np.isfinite(dist).sum(axis=1) - 1).astype(int)
    st["bike_reached_by"] = (np.isfinite(dist).sum(axis=0) - 1).astype(int)

    acq = {"accessed_utc": accessed, "url": g_cfg.overpass_url,
           "query": query, "osm_data_timestamp": base, "publisher": "OpenStreetMap contributors",
           "licence": "ODbL 1.0", "attribution": g_cfg.attribution, "stations": len(st),
           "ref_fixes": {r.station_id: r.ref_fix for r in st.itertuples() if r.ref_fix},
           "disabled": sorted(disabled), "disabled_not_found": missing,
           "note": "Locations only; capacity is the OSM tag, not live availability. Decision 2026-12-01: OSM instead "
                   "of the EMEL open-data file, which had 150 of about 203 stations."}
    if args.check_emel:
        acq["emel_check"] = check_emel(g_cfg.emel_check_url, st, s.crs.projected)
    (raw / "acquisition.json").write_text(json.dumps(acq, ensure_ascii=False, indent=2), encoding="utf-8")
    out = s.resolve(g_cfg.stations_file)
    if out.exists():
        out.unlink()
    storage.write_layer(st, out, "stations")
    k = len(st)
    print(json.dumps({**{x: acq[x] for x in ("osm_data_timestamp", "stations", "ref_fixes", "disabled",
                                             "disabled_not_found")},
                      "walk_snap_m": {"median": float(st.walk_snap_m.median()), "max": float(st.walk_snap_m.max())},
                      "bike_snap_m": {"median": float(st.bike_snap_m.median()), "max": float(st.bike_snap_m.max())},
                      "bike_all_reachable": int(((st.bike_reaches == k - 1) & (st.bike_reached_by == k - 1)).sum()),
                      "emel_check": {x: v for x, v in acq.get("emel_check", {}).items() if not x.endswith("refs")}},
                     ensure_ascii=False, indent=1))
    print(f"wrote {out} ({k} stations, {int(st.disabled.sum())} disabled)")


if __name__ == "__main__":
    main()

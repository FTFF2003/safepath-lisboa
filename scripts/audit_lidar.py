"""LiDAR terrain audit (v0.3, Phase 1): coverage, dates, segment slopes from the MDT 2 m and 50 cm.

    python scripts/audit_lidar.py

Reads the DGT MDT tiles in data/<profile>/raw/dgt_lidar/mdt_2m/ and mdt_50cm/ (1 km GeoTIFF, EPSG:3763, Float32,
nodata -999) and the walking network edges (data/<profile>/processed/segments.gpkg, with the OSM tags incline, bridge,
tunnel). Heights are sampled every SAMPLE_M along each edge (bilinear). Per edge:
  - grade_mean_pct: |height(end) − height(start)| / length, ends averaged over END_M;
  - grade_max10_pct: the steepest 10 m window (edges shorter than 10 m: grade_mean_pct).
The 50 cm comparison runs only while the 50 cm tiles exist (they were deleted after Phase 1).
Writes documentation/<profile>/v03_lidar_audit.md and data/<profile>/processed/lidar_audit_edges.csv. Nothing in
the scoring changes.
"""

from __future__ import annotations

import glob
import os
import re
from pathlib import Path

import _bootstrap  # noqa: F401
import geopandas as gpd
import numpy as np
import pandas as pd
import rasterio
import shapely

from app import storage
from app.core.config import PROJECT_ROOT, get_settings

SAMPLE_M = 1.0
END_M = 3.0
WINDOW_M = 10.0
CLASSES = [0, 2, 5, 8, 12, 20, 1000]  # grade classes (%) for the tables


def tile_index(folder: str) -> pd.DataFrame:
    rows = []
    for f in sorted(glob.glob(os.path.join(folder, "*.tif"))):
        with rasterio.open(f) as r:
            b = r.bounds
            rows.append({"file": f, "name": os.path.basename(f), "left": b.left, "bottom": b.bottom, "right": b.right,
                         "top": b.top, "res": r.res[0], "nodata": r.nodata, "epsg": r.crs.to_epsg(),
                         "date": re.search(r"-(\d{2}-\d{4})", os.path.basename(f)).group(1)})
    return pd.DataFrame(rows)


def sample(tiles: pd.DataFrame, x: np.ndarray, y: np.ndarray, stats: dict) -> np.ndarray:
    """Bilinear heights at (x, y); NaN outside the tiles or next to nodata."""
    z = np.full(len(x), np.nan)
    vmin, vmax, nod = np.inf, -np.inf, 0
    for t in tiles.itertuples():
        m = (x >= t.left) & (x < t.right) & (y > t.bottom) & (y <= t.top)
        if not m.any():
            continue
        with rasterio.open(t.file) as r:
            a = r.read(1).astype(float)
        bad = a == t.nodata
        nod += int(bad.sum())
        a[bad] = np.nan
        if np.isfinite(a).any():
            vmin, vmax = min(vmin, np.nanmin(a)), max(vmax, np.nanmax(a))
        c = (x[m] - t.left) / t.res - 0.5
        rr = (t.top - y[m]) / t.res - 0.5
        c0 = np.clip(np.floor(c).astype(int), 0, a.shape[1] - 2)
        r0 = np.clip(np.floor(rr).astype(int), 0, a.shape[0] - 2)
        fc = np.clip(c - c0, 0, 1)
        fr = np.clip(rr - r0, 0, 1)
        z[m] = (a[r0, c0] * (1 - fc) * (1 - fr) + a[r0, c0 + 1] * fc * (1 - fr)
                + a[r0 + 1, c0] * (1 - fc) * fr + a[r0 + 1, c0 + 1] * fc * fr)
    stats.update(min=vmin, max=vmax, nodata_px=nod)
    return z


def edge_grades(edges: gpd.GeoDataFrame, tiles: pd.DataFrame, stats: dict) -> pd.DataFrame:
    L = edges.geometry.length.values
    n = np.maximum(np.ceil(L / SAMPLE_M).astype(int), 1) + 1
    idx = np.repeat(np.arange(len(edges)), n)
    start = np.concatenate([[0], np.cumsum(n)[:-1]])
    pos = np.arange(n.sum()) - np.repeat(start, n)
    d = np.minimum(pos * SAMPLE_M, np.repeat(L, n))
    pts = shapely.line_interpolate_point(edges.geometry.values[idx], d)
    z = sample(tiles, shapely.get_x(pts), shapely.get_y(pts), stats)
    out = np.full((len(edges), 4), np.nan)  # grade_mean, grade_max10, h_start, h_end
    for i in range(len(edges)):
        zz, dd = z[start[i]:start[i] + n[i]], d[start[i]:start[i] + n[i]]
        if np.isnan(zz).any() or L[i] <= 0:
            continue
        a, b = zz[dd <= END_M].mean(), zz[dd >= L[i] - END_M].mean()
        gm = abs(b - a) / max(L[i] - END_M, L[i] * 0.5) * 100
        if L[i] >= WINDOW_M:
            k = int(round(WINDOW_M / SAMPLE_M))
            g10 = np.nanmax(np.abs(zz[k:] - zz[:-k])) / WINDOW_M * 100
        else:
            g10 = gm
        out[i] = gm, g10, zz[0], zz[-1]
    return pd.DataFrame(out, columns=["grade_mean_pct", "grade_max10_pct", "h_start", "h_end"], index=edges.index)


def incline_pct(v) -> float:
    m = re.match(r"^\s*(-?\d+(?:\.\d+)?)\s*%\s*$", str(v))
    return abs(float(m.group(1))) if m else np.nan


def dist_table(g: pd.Series, L: pd.Series) -> str:
    c = pd.cut(g, CLASSES, right=False, labels=[f"{a}–{b}%" if b < 1000 else f"≥ {a}%" for a, b in zip(CLASSES, CLASSES[1:])])
    t = L.groupby(c, observed=False).sum()
    return " | ".join(f"{k}: {v / L[g.notna()].sum():.0%}" for k, v in t.items())


def main() -> None:
    s = get_settings()
    base = s.resolve(Path(f"data/{s.profile}/raw/dgt_lidar"))
    bpath = s.resolve(s.network.boundary_file)
    muni = storage.read_layer(bpath, "study_area").to_crs(s.crs.projected).union_all()
    par = storage.read_layer(bpath, "parishes").to_crs(s.crs.projected)[["freguesia", "geometry"]]
    test_area = gpd.read_file(base / "areas" / "test_mdt50cm.geojson").to_crs(s.crs.projected).union_all()
    edges = storage.read_layer(s.resolve(s.network.segments_file), "edges",
                               columns=["highway", "name", "incline", "bridge", "tunnel", "width", "surface"])
    edges = edges[edges.geometry.length > 0].copy()
    pts = edges.set_geometry(edges.geometry.representative_point())
    j = gpd.sjoin(pts, par, predicate="within")
    edges["freguesia"] = j["freguesia"].groupby(level=0).first().reindex(edges.index)
    edges["L"] = edges.geometry.length
    hw = edges["highway"].astype(str)
    edges["structure"] = np.where(edges["bridge"].notna() & ~edges["bridge"].astype(str).isin(["no", "None"]), "bridge",
                                  np.where(edges["tunnel"].notna() & ~edges["tunnel"].astype(str).isin(["no", "None"]),
                                           "tunnel", np.where(hw.str.contains("steps"), "steps", "ground")))

    lines = [f"# v0.3 Phase 1: LiDAR terrain audit ({s.profile})", "",
             f"Generated by `scripts/audit_lidar.py`. Heights sampled every {SAMPLE_M:g} m along each walking-network "
             f"edge (bilinear); grade_mean = |Δh| between the ends (averaged over {END_M:g} m) / length; grade_max10 = "
             f"steepest {WINDOW_M:g} m window. Bridges and tunnels are reported apart: the MDT is the ground, not the "
             "deck.", ""]
    res = {}
    for label, folder in (("2 m", "mdt_2m"), ("50 cm", "mdt_50cm")):
        tiles = tile_index(str(base / folder))
        if tiles.empty:
            # the 50 cm tiles were deleted after the Phase 1 comparison (decision 2026-11-26; data_sources.md)
            print(f"{label}: no tiles, skipped", flush=True)
            continue
        sub = edges if label == "2 m" else edges[edges.intersects(test_area)]
        print(f"{label}: {len(tiles)} tiles, sampling {len(sub)} edges", flush=True)
        st: dict = {}
        g = edge_grades(sub, tiles, st)
        res[label] = g
        cov = sub.L[g.grade_mean_pct.notna()].sum() / sub.L.sum()
        lines += [f"## MDT {label}", "",
                  f"- Tiles: {len(tiles)} (1 km, EPSG {sorted(tiles.epsg.unique())}, resolution {sorted(tiles.res.unique())} m); "
                  f"flight months in the file names: {dict(tiles.date.value_counts())}.",
                  f"- Heights in the tiles: {st['min']:.1f} to {st['max']:.1f} m; nodata pixels: {st['nodata_px']:,}.",
                  f"- Network length with a complete profile: {cov:.1%} of {sub.L.sum() / 1000:.0f} km "
                  f"({'whole network area' if label == '2 m' else 'edges touching the test zone'}).", ""]

    g2 = res["2 m"]
    e = edges.join(g2)
    ground = e[e.structure.eq("ground") & e.grade_mean_pct.notna()]
    inside = ground[ground.freguesia.notna()]
    lines += ["## Slopes on the ground network (MDT 2 m, inside the municipality)", "",
              f"Share of length by grade_mean: {dist_table(inside.grade_mean_pct, inside.L)}", "",
              f"Share of length by grade_max10: {dist_table(inside.grade_max10_pct, inside.L)}", "",
              "| parish | km with profile | median grade_mean | length ≥ 5% | length ≥ 8% | length ≥ 12% |",
              "|---|---:|---:|---:|---:|---:|"]
    for f, x in inside.groupby("freguesia"):
        Lx = x.L.sum()
        lines.append(f"| {f} | {Lx / 1000:.0f} | {np.average(x.grade_mean_pct, weights=x.L) if False else x.grade_mean_pct.median():.1f}% | "
                     f"{x.L[x.grade_mean_pct >= 5].sum() / Lx:.0%} | {x.L[x.grade_mean_pct >= 8].sum() / Lx:.0%} | "
                     f"{x.L[x.grade_mean_pct >= 12].sum() / Lx:.0%} |")
    missing = edges[edges.freguesia.notna() & g2.grade_mean_pct.reindex(edges.index).isna()]
    lines += ["", f"Edges inside the municipality without a complete profile: {len(missing)} "
              f"({missing.L.sum() / 1000:.1f} km); by parish: "
              + ", ".join(f"{k} {v / 1000:.1f} km" for k, v in missing.groupby("freguesia").L.sum().sort_values(ascending=False).head(6).items()), ""]

    # structures
    lines += ["## Bridges, tunnels and steps (MDT 2 m)", "", "| type | edges | km | median grade_mean | grade_mean ≥ 20% |",
              "|---|---:|---:|---:|---:|"]
    for k, x in e[e.grade_mean_pct.notna()].groupby("structure"):
        lines.append(f"| {k} | {len(x)} | {x.L.sum() / 1000:.1f} | {x.grade_mean_pct.median():.1f}% | "
                     f"{x.L[x.grade_mean_pct >= 20].sum() / x.L.sum():.0%} |")
    lines.append("")

    # OSM incline
    inc = e.assign(inc=e["incline"].map(incline_pct))
    inc = inc[inc.inc.notna() & inc.grade_mean_pct.notna() & inc.structure.isin(["ground"])]
    if len(inc):
        diff = inc.grade_mean_pct - inc.inc
        rho = inc[["grade_mean_pct", "inc"]].corr(method="spearman").iloc[0, 1]
        lines += ["## Against the OSM `incline` tag (numeric %, ground edges)", "",
                  f"{len(inc)} edges ({inc.L.sum() / 1000:.1f} km). Spearman ρ {rho:.2f}; LiDAR − OSM: median "
                  f"{diff.median():+.1f} points, interquartile {diff.quantile(.25):+.1f} to {diff.quantile(.75):+.1f}; "
                  f"within ±2 points: {(diff.abs() <= 2).mean():.0%}.", "",
                  "| street | OSM incline | LiDAR grade_mean | LiDAR grade_max10 | length m |", "|---|---:|---:|---:|---:|"]
        for _, r in inc.sort_values("L", ascending=False).head(15).iterrows():
            lines.append(f"| {r['name'] if isinstance(r['name'], str) else '(no name)'} ({r['highway']}) | {r.inc:.0f}% | "
                         f"{r.grade_mean_pct:.1f}% | {r.grade_max10_pct:.1f}% | {r.L:.0f} |")
        lines.append("")

    # 2 m vs 50 cm in the test zone
    g5 = res.get("50 cm")
    if g5 is None:
        lines += ["## MDT 2 m vs 50 cm", "", "Not rerun: the 50 cm tiles were deleted after the comparison of "
                  "2026-11-26 (results in `documentation/data_sources.md`).", ""]
        g5 = pd.DataFrame(columns=g2.columns)
    both = edges.loc[g5.index].join(g5.add_suffix("_50")).join(g2.add_suffix("_2"))
    both = both[both.structure.eq("ground") & both.grade_mean_pct_50.notna() & both.grade_mean_pct_2.notna()
                & both.geometry.within(test_area)]
    if len(g5) and len(both):
        dm = both.grade_mean_pct_2 - both.grade_mean_pct_50
        dx = both.grade_max10_pct_2 - both.grade_max10_pct_50
        dh = (both.h_start_2 - both.h_start_50)
        lines += ["## MDT 2 m vs 50 cm (test zone: Misericórdia and Santa Maria Maior + 100 m; ground edges)", "",
                  f"{len(both)} edges, {both.L.sum() / 1000:.1f} km.", "",
                  f"- Height at the start node, 2 m − 50 cm: median {dh.median():+.2f} m, 95% of edges within "
                  f"{dh.abs().quantile(.95):.2f} m.",
                  f"- grade_mean, 2 m − 50 cm: median {dm.median():+.2f} points; |difference| ≤ 1 point for "
                  f"{(dm.abs() <= 1).mean():.0%} of edges, ≤ 2 points for {(dm.abs() <= 2).mean():.0%}; Spearman ρ "
                  f"{both[['grade_mean_pct_2', 'grade_mean_pct_50']].corr(method='spearman').iloc[0, 1]:.3f}.",
                  f"- grade_max10, 2 m − 50 cm: median {dx.median():+.2f} points; |difference| ≤ 2 points for "
                  f"{(dx.abs() <= 2).mean():.0%} of edges.",
                  f"- Same 5/8/12 % class (grade_mean) in both: {(pd.cut(both.grade_mean_pct_2, CLASSES, right=False) == pd.cut(both.grade_mean_pct_50, CLASSES, right=False)).mean():.0%} of edges "
                  f"({both.L[(pd.cut(both.grade_mean_pct_2, CLASSES, right=False) == pd.cut(both.grade_mean_pct_50, CLASSES, right=False))].sum() / both.L.sum():.0%} of length).", "",
                  "By edge type (|grade_mean difference| ≤ 1 point):", ""]
        typ = np.where(both.highway.astype(str).str.contains("footway|path|pedestrian|living_street"), "footway / pedestrian",
                       np.where(both.L < 15, "short road edge (< 15 m)", "road edge (≥ 15 m)"))
        for k, x in dm.groupby(typ):
            lines.append(f"- {k}: {(x.abs() <= 1).mean():.0%} of {len(x)} edges")
        lines += ["", "Largest differences (grade_mean):", "", "| street | type | length m | 2 m | 50 cm |",
                  "|---|---|---:|---:|---:|"]
        for i in dm.abs().sort_values(ascending=False).head(10).index:
            r = both.loc[i]
            lines.append(f"| {r['name'] if isinstance(r['name'], str) else '(no name)'} | {r['highway']} | {r.L:.0f} | "
                         f"{r.grade_mean_pct_2:.1f}% | {r.grade_mean_pct_50:.1f}% |")
        lines.append("")

    # steepest named streets (plausibility)
    named = inside[inside["name"].notna() & (inside.L >= 40)]
    top = named.groupby("name").apply(lambda x: pd.Series({"km": x.L.sum() / 1000,
                                                           "grade": np.average(x.grade_mean_pct, weights=x.L)}),
                                      include_groups=False)
    top = top[top.km >= 0.08].sort_values("grade", ascending=False).head(15)
    lines += ["## Steepest named streets (MDT 2 m, ground edges ≥ 40 m, ≥ 80 m per name; length-weighted grade_mean)",
              "", "| street | km | grade |", "|---|---:|---:|"]
    lines += [f"| {k} | {r.km:.2f} | {r.grade:.1f}% |" for k, r in top.iterrows()]

    e[["highway", "name", "freguesia", "structure", "L", "grade_mean_pct", "grade_max10_pct"]].round(2).to_csv(
        s.resolve(Path(f"data/{s.profile}/processed/lidar_audit_edges.csv")))
    out = PROJECT_ROOT / f"documentation/{s.profile}/v03_lidar_audit.md"
    out.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print("\n".join(lines))


if __name__ == "__main__":
    main()

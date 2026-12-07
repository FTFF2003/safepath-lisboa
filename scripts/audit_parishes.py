"""Data audit per parish (v0.2 Phase 2): where are the data weak?

Run after download_network.py and fetch_cml_data.py on a profile with parishes (lisboa):
    python scripts/audit_parishes.py
Writes documentation/<profile>/data_audit_freguesias.md, data/<profile>/processed/audit_parishes.csv and
figures in documentation/<profile>/figures/.

For the whole city, distances along segments are measured on points sampled every `sample_step_m`
(10 m) with a spatial index, not on unions of buffers. Segments are assigned to the parish that
contains their midpoint; segments in the 300 m margin are reported as "(outside municipality)". CML
variables (lighting, trees) are reported as unavailable there.
"""

from __future__ import annotations

import math

import _bootstrap  # noqa: F401
import geopandas as gpd
import numpy as np
import pandas as pd
import shapely
from shapely import STRtree

from app import storage
from app.core.config import get_settings
from app.network.parishes import canonical_map
from app.network.tags import ROAD_CLASSES
from app.scoring.inputs import commercial_activity

OUTSIDE = "(outside municipality)"
SIDEWALK_KEYS = ["sidewalk", "sidewalk:both", "sidewalk:left", "sidewalk:right"]
LIGHT_THRESHOLDS = (20, 25, 30)


# --- helpers ---------------------------------------------------------------------------------------

def col(df, name):
    return df[name] if name in df.columns else pd.Series([None] * len(df), index=df.index, dtype=object)


def present(s: pd.Series) -> pd.Series:
    t = s.astype(str).str.strip()
    return s.notna() & (t != "") & (t != "None") & (t != "nan")


def is_road(hw) -> bool:
    return any(p in ROAD_CLASSES for p in str(hw or "").split(";"))


def sample_points(geoms: np.ndarray, step: float):
    """Points every `step` m along each line (both ends included); returns (points, owner index)."""
    lengths = shapely.length(geoms)
    n = np.maximum(np.ceil(lengths / step).astype(int), 1) + 1
    owner = np.repeat(np.arange(len(geoms)), n)
    frac = np.concatenate([np.linspace(0, 1, k) for k in n])
    pts = shapely.line_interpolate_point(geoms[owner], frac, normalized=True)
    return pts, owner


def mean_nearest(geoms, targets, step) -> np.ndarray:
    """Mean distance, over sample points, to the nearest target geometry (NaN if no targets)."""
    if len(targets) == 0:
        return np.full(len(geoms), np.nan)
    pts, owner = sample_points(geoms, step)
    _, d = STRtree(targets).query_nearest(pts, return_distance=True, all_matches=False)
    return np.bincount(owner, weights=d, minlength=len(geoms)) / np.bincount(owner, minlength=len(geoms))


def share_within(geoms, targets, dist, step) -> np.ndarray:
    """Share of sample points within `dist` of any target (proxy for the share of length)."""
    if len(targets) == 0:
        return np.zeros(len(geoms))
    pts, owner = sample_points(geoms, step)
    _, d = STRtree(targets).query_nearest(pts, return_distance=True, all_matches=False)
    hit = (d <= dist).astype(float)
    return np.bincount(owner, weights=hit, minlength=len(geoms)) / np.bincount(owner, minlength=len(geoms))


def lw(values: pd.Series, lengths: pd.Series, mask=None):
    """Length-weighted share of True (or mean of numbers) over `mask`."""
    m = values.notna() if mask is None else (mask & values.notna())
    if lengths[m].sum() == 0:
        return None
    return float((values[m].astype(float) * lengths[m]).sum() / lengths[m].sum())


def wquant(values: np.ndarray, weights: np.ndarray, q: float):
    m = ~np.isnan(values)
    if not m.any():
        return None
    v, w = values[m], weights[m]
    o = np.argsort(v)
    c = np.cumsum(w[o]) / w.sum()
    return float(v[o][min(np.searchsorted(c, q), len(v) - 1)])


def pct(x, nd=0):
    return "—" if x is None or (isinstance(x, float) and math.isnan(x)) else f"{100 * x:.{nd}f}%"


def num(x, nd=0):
    return "—" if x is None or (isinstance(x, float) and math.isnan(x)) else f"{x:.{nd}f}"


# --- main ------------------------------------------------------------------------------------------

def main() -> None:
    s = get_settings()
    step = s.scoring.normalization.sample_step_m
    b_path, seg_path, feat_path = (s.resolve(p) for p in (s.network.boundary_file, s.network.segments_file,
                                                          s.network.features_file))
    if "parishes" not in storage.list_layers(b_path):
        raise SystemExit("this profile has no parishes layer (run download_network.py on a CAOP-based profile)")
    parishes = storage.read_layer(b_path, "parishes")
    muni = storage.read_layer(b_path, "study_area").union_all()
    edges = storage.read_layer(seg_path, "edges").reset_index(drop=True)
    nodes = storage.read_layer(seg_path, "nodes")
    layers = storage.list_layers(feat_path)
    fl = {name: storage.read_layer(feat_path, name) for name in
          ("cml_street_lamp", "cml_tree", "shop", "amenity", "park") if name in layers}
    print(f"{len(edges)} segments, {len(nodes)} nodes, parishes {len(parishes)}; layers {sorted(fl)}")

    g = edges.geometry.values
    L = edges["length_m"].astype(float)
    mids = gpd.GeoDataFrame(geometry=shapely.line_interpolate_point(g, 0.5, normalized=True), crs=edges.crs)
    j = gpd.sjoin(mids, parishes[["freguesia", "geometry"]], how="left", predicate="within")
    j = j[~j.index.duplicated()]
    edges["parish"] = j["freguesia"].fillna(OUTSIDE).values
    inside = edges["parish"] != OUTSIDE
    road = col(edges, "highway").map(is_road)
    print(f"  inside municipality: {inside.mean():.1%} of segments")

    # --- lighting (CML), inside the municipality only ---
    lamps = fl.get("cml_street_lamp", gpd.GeoDataFrame(geometry=[], crs=edges.crs))
    lamp_d = np.full(len(edges), np.nan)
    idx = np.flatnonzero(inside.values)
    lamp_d[idx] = mean_nearest(g[idx], lamps.geometry.values, step)
    edges["lamp_mean_distance_m"] = lamp_d
    # --- trees (CML, live) and parks ---
    trees = fl.get("cml_tree", gpd.GeoDataFrame(geometry=[], crs=edges.crs))
    live = trees[col(trees, "live_tree").astype(str) == "True"] if len(trees) else trees
    near_tree = np.full(len(edges), np.nan)
    near_tree[idx] = share_within(g[idx], live.geometry.values, s.scoring.normalization.tree_search_m, step)
    edges["tree_share_15m"] = near_tree
    # --- activity (OSM, proxy) ---
    act = commercial_activity(fl.get("shop", gpd.GeoDataFrame(geometry=[], crs=edges.crs)),
                              fl.get("amenity", gpd.GeoDataFrame(geometry=[], crs=edges.crs)), s)
    if len(act):
        src, _ = STRtree(act.geometry.values).query(g, predicate="dwithin", distance=s.scoring.normalization.activity_search_m)
        edges["activity_count_75m"] = np.bincount(src, minlength=len(edges))
    else:
        edges["activity_count_75m"] = 0
    # --- sidewalks: tag, inferred parallel footway=sidewalk, unknown (roads only) ---
    sw_tag = np.logical_or.reduce([present(col(edges, k)) for k in SIDEWALK_KEYS])
    sw_lines = g[(col(edges, "footway").astype(str) == "sidewalk").values]
    sw_share = np.zeros(len(edges))
    ridx = np.flatnonzero(road.values)
    sw_share[ridx] = share_within(g[ridx], sw_lines, s.estimation.sidewalk_inference_buffer_m, step)
    inferred = road.values & (sw_share >= s.estimation.sidewalk_inference_min_share)
    edges["sidewalk_status"] = np.where(~road.values, "pedestrian way",
                                        np.where(inferred, "inferred parallel sidewalk",
                                                 np.where(sw_tag, "tagged", "unknown")))
    edges["sidewalk_parallel_share"] = sw_share

    # --- crossings and kerbs per parish (nodes) ---
    nj = gpd.sjoin(nodes[["geometry"]].join(nodes[[c for c in ("highway", "crossing", "kerb", "barrier") if c in nodes]]),
                   parishes[["freguesia", "geometry"]], how="left", predicate="within")
    nj = nj[~nj.index.duplicated()]
    nj["parish"] = nj["freguesia"].fillna(OUTSIDE)
    cross = nj[col(nj, "highway").astype(str).str.contains("crossing", na=False)]
    kerbs = nj[present(col(nj, "kerb")) | (col(nj, "barrier").astype(str) == "kerb")]
    if len(cross) and len(kerbs):
        kn = gpd.sjoin_nearest(cross[["geometry"]], kerbs[["geometry"]], max_distance=10, how="left")
        kn = kn[~kn.index.duplicated()]
        cross = cross.assign(kerb_near=kn.iloc[:, -1].notna().values if kn.shape[1] > 1 else False)
    else:
        cross = cross.assign(kerb_near=False)

    # --- per-parish table ---
    tag_cols = ["lit", "surface", "smoothness", "width", "incline", "crossing", "foot"]
    rows = []
    order = sorted(parishes["freguesia"]) + [OUTSIDE]
    for p in order:
        m = edges["parish"] == p
        if not m.any():
            continue
        e, Lm, rm = edges[m], L[m], road[m]
        cp = cross[cross["parish"] == p]
        r = {"parish": p, "segments": int(m.sum()), "km": Lm.sum() / 1000, "road_km": Lm[rm].sum() / 1000,
             "steps_m": float(Lm[col(e, "highway").astype(str).str.contains("steps")].sum())}
        for t in tag_cols:
            r[f"tag_{t}"] = lw(present(col(e, t)), Lm)
        for t in ("maxspeed", "lanes"):
            r[f"tag_{t}_roads"] = lw(present(col(e, t)), Lm, rm)
        st_ = e["sidewalk_status"]
        for k in ("tagged", "inferred parallel sidewalk", "unknown"):
            r[f"roads_{k}"] = lw(st_ == k, Lm, rm)
        r["crossings"] = len(cp)
        r["crossing_type"] = float(present(col(cp, "crossing")).mean()) if len(cp) else None
        r["kerb_info"] = float(cp["kerb_near"].mean()) if len(cp) else None
        if p == OUTSIDE:
            r.update({"lamps": None, "lamp_d_p10": None, "lamp_d_p50": None, "lamp_d_p90": None,
                      **{f"dark_{t}": None for t in LIGHT_THRESHOLDS}, "live_trees": None, "tree_near": None})
        else:
            poly = parishes.loc[parishes["freguesia"] == p, "geometry"].iloc[0]
            ld = e["lamp_mean_distance_m"].to_numpy()
            r["lamps"] = int(lamps.within(poly).sum()) if len(lamps) else 0
            r["lamps_per_km"] = r["lamps"] / r["km"] if r["km"] else None
            r["lamp_d_p10"], r["lamp_d_p50"], r["lamp_d_p90"] = (wquant(ld, Lm.to_numpy(), q) for q in (.1, .5, .9))
            for t in LIGHT_THRESHOLDS:
                r[f"dark_{t}"] = lw(pd.Series(ld > t, index=e.index), Lm)
            r["live_trees"] = int(live.within(poly).sum()) if len(live) else 0
            r["tree_near"] = lw(e["tree_share_15m"], Lm)
        r["activity_median"] = float(np.median(e["activity_count_75m"]))
        r["activity_zero"] = lw(e["activity_count_75m"] == 0, Lm)
        # indicative completeness by dimension (as in the v0.1 audit): mean coverage of the scored variables
        ped_obs = lw(~rm | pd.Series(sw_tag, index=edges.index)[m], Lm)
        ped_est = lw(~rm | pd.Series(sw_tag, index=edges.index)[m] | pd.Series(inferred, index=edges.index)[m], Lm)
        cml = 0.0 if p == OUTSIDE else 1.0
        r["dim_perceived_safety"] = np.mean([cml, 1.0])                     # lighting (inventory), activity (proxy)
        r["dim_accessibility"] = np.nanmean([ped_obs, r["tag_surface"], 1.0,
                                             r["kerb_info"] if r["kerb_info"] is not None else np.nan,
                                             r["crossing_type"] if r["crossing_type"] is not None else np.nan])
        r["dim_accessibility_est"] = np.nanmean([ped_est, r["tag_surface"], 1.0,
                                                 r["kerb_info"] if r["kerb_info"] is not None else np.nan,
                                                 r["crossing_type"] if r["crossing_type"] is not None else np.nan])
        r["dim_road_safety"] = np.nanmean([1.0, 1.0, r["tag_maxspeed_roads"] or 0.0, r["tag_lanes_roads"] or 0.0,
                                           r["crossing_type"] if r["crossing_type"] is not None else np.nan])
        r["dim_comfort"] = np.mean([cml, 1.0])                              # trees (inventory proxy), parks (proxy)
        rows.append(r)
    df = pd.DataFrame(rows)
    out_csv = s.resolve(s.audit.summary_file).with_name("audit_parishes.csv")
    df.to_csv(out_csv, index=False)

    # --- tree parish names vs CAOP (normalization) ---
    name_note = ""
    if len(trees) and "FREG_2012" in trees:
        mapping, unmatched = canonical_map(trees["FREG_2012"].dropna().unique(), parishes["freguesia"])
        variants = {}
        for raw, canon in mapping.items():
            if canon is not None and raw != canon:
                variants.setdefault(canon, []).append(raw)
        tj = gpd.sjoin(trees[["FREG_2012", "geometry"]], parishes[["freguesia", "geometry"]], how="left", predicate="within")
        tj = tj[~tj.index.duplicated()]
        tj["norm"] = tj["FREG_2012"].map(mapping)
        ins = tj["freguesia"].notna()
        agree = (tj.loc[ins, "norm"] == tj.loc[ins, "freguesia"]).mean()
        name_note = (f"CML Arvoredo `FREG_2012`: {len(mapping)} distinct values; mapped to CAOP names with an accent- and "
                     f"case-insensitive key; variants merged: "
                     + (", ".join(f"{k} ← {', '.join(map(repr, v))}" for k, v in variants.items()) or "none")
                     + f"; unmatched: {unmatched or 'none'}. For trees inside the municipality, the normalized "
                     f"`FREG_2012` equals the CAOP parish containing the tree in {agree:.1%} of records.")

    # --- narrow-street parishes: sidewalk inference examples and figures ---
    figs = narrow_street_examples(s, edges, road, parishes, ["Santa Maria Maior", "São Vicente"])

    # --- report ---
    scored = scored_sections(s)
    write_report(s, df, edges, L, inside, name_note, figs, scored)
    print(f"wrote {out_csv} and {s.audit.report_file.with_name('data_audit_freguesias.md')}")


def parallel_check(edges, road, mask, step, buffer_m, min_share, max_angle=30.0) -> dict:
    """Quality of the sidewalk inference: at the sample points of inferred roads, is the nearest footway=sidewalk
    (within buffer_m) roughly parallel to the road (angle <= max_angle)? Low values flag likely false positives
    (a sidewalk of another street within 15 m)."""
    sw = edges[edges["footway"].astype(str) == "sidewalk"]
    r = edges[mask & road].reset_index(drop=True)
    if len(r) == 0 or len(sw) == 0:
        return {}
    g = r.geometry.values
    pts, owner = sample_points(g, step)
    (src, tgt), d = STRtree(sw.geometry.values).query_nearest(pts, return_distance=True, all_matches=False)

    def direction(lines, at):
        Ls = shapely.length(lines)
        a = shapely.get_coordinates(shapely.line_interpolate_point(lines, np.clip(at - 2, 0, Ls)))
        b = shapely.get_coordinates(shapely.line_interpolate_point(lines, np.clip(at + 2, 0, Ls)))
        return np.degrees(np.arctan2(b[:, 1] - a[:, 1], b[:, 0] - a[:, 0])) % 180

    within = d <= buffer_m
    lines_r, lines_s = g[owner], sw.geometry.values[tgt]
    ang = np.abs(direction(lines_r, shapely.line_locate_point(lines_r, pts))
                 - direction(lines_s, shapely.line_locate_point(lines_s, pts)))
    ang = np.minimum(ang, 180 - ang)
    n = np.bincount(owner, minlength=len(g))
    share = np.bincount(owner, weights=within, minlength=len(g)) / n
    par = np.bincount(owner, weights=within & (ang <= max_angle), minlength=len(g)) / np.maximum(
        np.bincount(owner, weights=within, minlength=len(g)), 1)
    inf = share >= min_share
    Lr = r["length_m"].to_numpy()
    tot = Lr[inf].sum()
    if tot == 0:
        return {"inferred_km": 0.0}
    weak = inf & (par < 0.5)
    ex = r[weak].assign(par=par[weak]).sort_values("length_m", ascending=False).head(5)
    return {"inferred_km": tot / 1000, "parallel_points": float(np.sum(Lr[inf] * par[inf]) / tot),
            "weak_share": float(Lr[weak].sum() / tot),
            "examples": [(str(x.get("name")), str(x.get("highway")), round(x["length_m"]), round(x["par"], 2))
                         for _, x in ex.iterrows()]}


def narrow_street_examples(s, edges, road, parishes, names):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    fig_dir = s.resolve(s.audit.report_file).parent / "figures"
    fig_dir.mkdir(parents=True, exist_ok=True)
    out = {}
    colors = {"tagged": "#0072B2", "inferred parallel sidewalk": "#D55E00", "unknown": "#999999"}
    for name in names:
        m = (edges["parish"] == name)
        e = edges[m]
        r = e[road[m]]
        Lr = r["length_m"]
        info = {"road_km": Lr.sum() / 1000,
                "share": {k: float(Lr[r["sidewalk_status"] == k].sum() / Lr.sum()) if Lr.sum() else None
                          for k in colors},
                "footway_sidewalk_km": float(e.loc[col(e, "footway").astype(str) == "sidewalk", "length_m"].sum() / 1000),
                "pedestrian_km": float(e.loc[~road[m], "length_m"].sum() / 1000),
                "highway": e.groupby(col(e, "highway").astype(str).str.split(";").str[0])["length_m"].sum()
                .sort_values(ascending=False).head(6).div(1000).round(2).to_dict(),
                "sidewalk_values": col(r, "sidewalk").astype(str).value_counts().head(5).to_dict()}
        inf = r[r["sidewalk_status"] == "inferred parallel sidewalk"].sort_values("length_m", ascending=False)
        unk = r[r["sidewalk_status"] == "unknown"].sort_values("length_m", ascending=False)
        info["inferred_examples"] = [(str(x.get("name")), str(x.get("highway")), round(x["length_m"]),
                                      round(x["sidewalk_parallel_share"], 2)) for _, x in inf.head(6).iterrows()]
        info["unknown_examples"] = [(str(x.get("name")), str(x.get("highway")), round(x["length_m"])) for _, x in unk.head(6).iterrows()]
        # figure
        poly = parishes.loc[parishes["freguesia"] == name, "geometry"].iloc[0]
        fig, ax = plt.subplots(figsize=(8, 8), dpi=110)
        gpd.GeoSeries([poly]).boundary.plot(ax=ax, color="black", linewidth=0.8, linestyle="--")
        e[~road[m]].plot(ax=ax, color="#bbbbbb", linewidth=0.5)
        sw = e[col(e, "footway").astype(str) == "sidewalk"]
        if len(sw):
            sw.plot(ax=ax, color="#009E73", linewidth=0.9)
        for k, c in colors.items():
            sub = r[r["sidewalk_status"] == k]
            if len(sub):
                sub.plot(ax=ax, color=c, linewidth=1.6 if k != "unknown" else 1.0)
        ax.set_title(f"{name}: road segments by sidewalk information\nblue tagged · orange inferred (footway=sidewalk "
                     f"within 15 m) · grey unknown · green footway=sidewalk · light grey other pedestrian ways", fontsize=8)
        ax.set_axis_off()
        fname = "sidewalks_" + name.lower().replace(" ", "_").replace("ã", "a").replace("é", "e") + ".png"
        fig.savefig(fig_dir / fname, bbox_inches="tight")
        plt.close(fig)
        info["figure"] = f"figures/{fname}"
        info["parallel"] = parallel_check(edges, road, m, s.scoring.normalization.sample_step_m,
                                          s.estimation.sidewalk_inference_buffer_m, s.estimation.sidewalk_inference_min_share)
        out[name] = info
    for name, mask in (("Areeiro", edges["parish"] == "Areeiro"),
                       ("Whole municipality", edges["parish"] != OUTSIDE)):
        out.setdefault("_reference", {})[name] = parallel_check(
            edges, road, mask, s.scoring.normalization.sample_step_m,
            s.estimation.sidewalk_inference_buffer_m, s.estimation.sidewalk_inference_min_share)
    return out


def scored_sections(s) -> list[str] | None:
    """Sections from the scored segments (calculate_indicators.py): effect of the 30 degree check on inferred
    sidewalks, streets vs green-area paths, weak lighting, and per-segment completeness by parish."""
    path = s.resolve(s.scoring.scored_file)
    if not path.exists() or "segments" not in storage.list_layers(path):
        return None
    cols = ["parish", "length_m", "is_road", "parallel_sidewalk", "parallel_sidewalk_no_angle", "setting",
            "lamp_distance_raw", "no_lamps_nearby", "completeness_default", "overall_default",
            *[f"{d}_completeness" for d in ("perceived_safety", "accessibility", "road_safety", "comfort")]]
    seg = storage.read_layer(path, "segments", columns=cols, ignore_geometry=True)
    if seg["parish"].isna().all():
        return None
    thr = s.scoring.lamp_distance_indicator.far_threshold_m
    est = s.estimation
    L = seg["length_m"].astype(float)
    ld = pd.to_numeric(seg["lamp_distance_raw"], errors="coerce")
    road = seg["is_road"].astype(str).isin(["True", "1", "true"])
    inf_new = seg["parallel_sidewalk"].astype(str).isin(["True", "1", "true"])
    inf_old = seg["parallel_sidewalk_no_angle"].astype(str).isin(["True", "1", "true"])
    w = []
    a = w.append
    order = sorted(p for p in seg["parish"].unique() if p != OUTSIDE) + [OUTSIDE]

    a("## 6. Sidewalk inference with the parallel check (scored network)\n")
    a(f"Decision of 2026-11-18: a road has an inferred separate sidewalk only if the `footway=sidewalk` within "
      f"{est.sidewalk_inference_buffer_m:g} m also runs within {est.sidewalk_inference_max_angle_deg:g}° of the road "
      f"at ≥ {est.sidewalk_inference_min_share:.0%} of the road's sample points that have one. Lengths of physical "
      "road segments.\n")
    a("| Parish | Road km | Inferred, v0.1 rule (km) | Inferred, with 30° check (km) | Change (km) | Change |")
    a("|---|---:|---:|---:|---:|---:|")
    for p in order + ["All"]:
        m = (seg["parish"] == p) if p != "All" else pd.Series(True, index=seg.index)
        o, n_ = L[m & inf_old].sum() / 1000, L[m & inf_new].sum() / 1000
        a(f"| {p} | {L[m & road].sum() / 1000:.1f} | {o:.1f} | {n_:.1f} | {n_ - o:+.1f} | "
          f"{'—' if o == 0 else f'{(n_ - o) / o:+.0%}'} |")
    a("")

    a("## 7. Streets and green-area paths; distance to public lighting\n")
    a(f"*Green-area paths*: pedestrian ways (not roads, not along a road, not sidewalks or crossings) with ≥ "
      f"{s.scoring.green_min_share:.0%} of their length inside an OSM park, garden, woodland or grass area "
      "(`fetch_green_areas.py`). *Streets*: everything else (roads, sidewalks, pedestrian streets, stairs, squares). "
      f"*Sem candeeiros públicos próximos*: mean distance to the nearest CML public lamp above {thr:g} m (CML "
      "inventory 2020; unavailable outside the municipality and, where no CML lamp is near, in areas without municipal "
      "lighting; not applicable in cemeteries).\n")
    a("| Parish | Streets km | Green-area paths km | Green share | Streets without nearby lamps km | Share | "
      "Green paths without nearby lamps km | Share |")
    a("|---|---:|---:|---:|---:|---:|---:|---:|")
    st, gr = seg["setting"] == "street", seg["setting"] == "green_area_path"
    dark = pd.to_numeric(seg["no_lamps_nearby"], errors="coerce") == 1
    for p in order + ["All (municipality)"]:
        m = (seg["parish"] == p) if not p.startswith("All") else (seg["parish"] != OUTSIDE)
        ks, kg = L[m & st].sum() / 1000, L[m & gr].sum() / 1000
        if p == OUTSIDE:
            a(f"| {p} | {ks:.1f} | {kg:.1f} | {pct(kg / (ks + kg) if ks + kg else None)} | — | — | — | — |")
            continue
        ds, dg = L[m & st & dark].sum() / 1000, L[m & gr & dark].sum() / 1000
        a(f"| {p} | {ks:.1f} | {kg:.1f} | {pct(kg / (ks + kg) if ks + kg else None)} | {ds:.1f} | "
          f"{pct(ds / ks if ks else None)} | {dg:.1f} | {pct(dg / kg if kg else None)} |")
    a("")

    a("## 8. Completeness by parish from the scored segments\n")
    a("Length-weighted mean of the per-segment completeness (share of applicable variables with a value), night. "
      "Replaces the indicative values of section 4.\n")
    a("| Parish | Perceived safety | Accessibility | Road safety | Comfort | Overall (default weights) | "
      "Length below the 50% threshold |")
    a("|---|---:|---:|---:|---:|---:|---:|")
    for p in order:
        m = seg["parish"] == p
        Lm = L[m]

        def lwm(c):
            v = pd.to_numeric(seg.loc[m, c], errors="coerce")
            ok = v.notna()
            return None if Lm[ok].sum() == 0 else float((v[ok] * Lm[ok]).sum() / Lm[ok].sum())
        cd = pd.to_numeric(seg.loc[m, "completeness_default"], errors="coerce")
        low = float(Lm[cd < s.scoring.completeness_threshold].sum() / Lm.sum()) if Lm.sum() else None
        a(f"| {p} | {pct(lwm('perceived_safety_completeness'))} | {pct(lwm('accessibility_completeness'))} | "
          f"{pct(lwm('road_safety_completeness'))} | {pct(lwm('comfort_completeness'))} | "
          f"{pct(lwm('completeness_default'))} | {pct(low, 1)} |")
    a("")
    return w


def write_report(s, df, edges, L, inside, name_note, figs, scored=None):
    rep = s.resolve(s.audit.report_file).with_name("data_audit_freguesias.md")
    city = df[df["parish"] != "(outside municipality)"]
    w = []
    a = w.append
    a("# Data audit by parish — Lisbon\n")
    a(f"Generated by `scripts/audit_parishes.py` (profile `{s.profile}`). Parishes: {s.boundaries.version} "
      "(24). A segment belongs to the parish containing its midpoint; segments in the 300 m margin are listed as "
      "*(outside municipality)*, where CML lighting and trees are unavailable by design. Shares are of network "
      f"length. Distances use points every {s.scoring.normalization.sample_step_m:g} m along each segment.\n")
    a("## 1. Network and OSM tag completeness\n")
    a("| Parish | km | Road km | Steps m | `lit` | `surface` | `smoothness` | `width` | `incline` | `maxspeed` (roads) | `lanes` (roads) | Crossings | Crossing type | Kerb info |")
    a("|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|")
    for _, r in df.iterrows():
        a(f"| {r['parish']} | {r['km']:.1f} | {r['road_km']:.1f} | {r['steps_m']:.0f} | {pct(r['tag_lit'])} | "
          f"{pct(r['tag_surface'])} | {pct(r['tag_smoothness'])} | {pct(r['tag_width'])} | {pct(r['tag_incline'])} | "
          f"{pct(r['tag_maxspeed_roads'])} | {pct(r['tag_lanes_roads'])} | {r['crossings']} | {pct(r['crossing_type'])} | "
          f"{pct(r['kerb_info'])} |")
    tot = df["km"].sum()
    a(f"\nTotal {tot:.0f} km ({city['km'].sum():.0f} km inside the municipality).\n")

    a("## 2. Sidewalk information on roads\n")
    a("| Parish | Road km | Tagged | Inferred parallel `footway=sidewalk` (≤ 15 m) | Unknown |")
    a("|---|---:|---:|---:|---:|")
    for _, r in df.iterrows():
        a(f"| {r['parish']} | {r['road_km']:.1f} | {pct(r['roads_tagged'])} | {pct(r['roads_inferred parallel sidewalk'])} | "
          f"{pct(r['roads_unknown'])} |")
    a("")

    a("## 3. CML lighting, trees and commercial activity\n")
    a("| Parish | Lamps | Lamps per km | Mean distance to lamp p10 / p50 / p90 (m) | > 20 m | > 25 m | > 30 m | Live trees | Length ≤ 15 m of a tree | Shops/POIs ≤ 75 m (median) | Length with no POI ≤ 75 m |")
    a("|---|---:|---:|---|---:|---:|---:|---:|---:|---:|---:|")
    for _, r in df.iterrows():
        a(f"| {r['parish']} | {num(r['lamps'])} | {num(r.get('lamps_per_km'), 1)} | {num(r['lamp_d_p10'], 1)} / "
          f"{num(r['lamp_d_p50'], 1)} / {num(r['lamp_d_p90'], 1)} | {pct(r['dark_20'])} | {pct(r['dark_25'])} | "
          f"{pct(r['dark_30'])} | {num(r['live_trees'])} | {pct(r['tree_near'])} | {num(r['activity_median'])} | "
          f"{pct(r['activity_zero'])} |")
    ld = edges.loc[inside, "lamp_mean_distance_m"].to_numpy()
    Lin = L[inside].to_numpy()
    a(f"\n**Distance to the nearest public lamp.** Mean distance from a segment to the nearest public lamp, "
      f"whole municipality (length-weighted): p10 {num(wquant(ld, Lin, .1), 1)} m, p25 {num(wquant(ld, Lin, .25), 1)} m, "
      f"median {num(wquant(ld, Lin, .5), 1)} m, p75 {num(wquant(ld, Lin, .75), 1)} m, p90 {num(wquant(ld, Lin, .9), 1)} m. "
      + "Share of the network beyond each distance: "
      + ", ".join(f"> {t} m: {pct(float(Lin[ld > t].sum() / Lin.sum()), 1)}" for t in LIGHT_THRESHOLDS)
      + ". Public lighting only (CML inventory 2020).\n")
    if name_note:
        a(name_note + "\n")

    a("## 4. Indicative completeness by dimension\n")
    a("Mean coverage of the scored variables of each dimension, as in the v0.1 audit (inventories and proxies count as "
      "covered; outside the municipality CML variables count as missing). Per-segment completeness is computed when "
      "scoring (Phase 3).\n")
    a("| Parish | Perceived safety | Accessibility (observed) | Accessibility (with estimates) | Road safety | Comfort |")
    a("|---|---:|---:|---:|---:|---:|")
    for _, r in df.iterrows():
        a(f"| {r['parish']} | {pct(r['dim_perceived_safety'])} | {pct(r['dim_accessibility'])} | "
          f"{pct(r['dim_accessibility_est'])} | {pct(r['dim_road_safety'])} | {pct(r['dim_comfort'])} |")
    a("")
    weak = []
    for col_, lab, th in (("tag_surface", "surface", 0.5), ("tag_lit", "`lit`", 0.2), ("tag_maxspeed_roads", "maxspeed", 0.2),
                          ("roads_unknown", "roads with unknown sidewalk", None), ("kerb_info", "kerb info", 0.3)):
        v = city.set_index("parish")[col_].dropna()
        if th is None:
            worst = v.sort_values(ascending=False).head(4)
            weak.append(f"- Highest share of {lab}: " + ", ".join(f"{k} {pct(x)}" for k, x in worst.items()))
        else:
            low = v[v < th].sort_values()
            weak.append(f"- {lab} below {pct(th)}: " + (", ".join(f"{k} {pct(x)}" for k, x in low.items()) or "none"))
    a("**Where the data are weakest (automatic summary):**\n")
    a("\n".join(weak) + "\n")

    a("## 5. Sidewalk inference in narrow-street parishes\n")
    a("Rule (v0.1): a road segment has an *inferred* separately mapped sidewalk when ≥ 50% of its length lies within "
      "15 m of a `footway=sidewalk` line. Quality check: at the sample points of inferred roads, is that nearest "
      "sidewalk roughly parallel to the road (≤ 30°)? Inferred segments where fewer than half of the points have a "
      "parallel sidewalk are likely false positives (the sidewalk of another street, e.g. at a square or a short "
      "connector).\n")
    ref = figs.get("_reference", {})
    rows_q = [(n, i["parallel"]) for n, i in figs.items() if n != "_reference"] + list(ref.items())
    a("| Area | Inferred road km | Points with a parallel sidewalk | Inferred length likely false positive |")
    a("|---|---:|---:|---:|")
    for n, q in rows_q:
        if q:
            a(f"| {n} | {q['inferred_km']:.1f} | {pct(q.get('parallel_points'))} | {pct(q.get('weak_share'))} |")
    a("")
    for name, info in figs.items():
        if name == "_reference":
            continue
        sh = info["share"]
        a(f"### {name}\n")
        a(f"![{name}]({info['figure']})\n")
        a(f"- Road length {info['road_km']:.1f} km: tagged {pct(sh['tagged'])}, inferred {pct(sh['inferred parallel sidewalk'])}, "
          f"unknown {pct(sh['unknown'])}. Separately mapped sidewalks (`footway=sidewalk`): {info['footway_sidewalk_km']:.1f} km; "
          f"other pedestrian ways: {info['pedestrian_km']:.1f} km.")
        a(f"- Length by main `highway` value (km): " + ", ".join(f"{k} {v}" for k, v in info["highway"].items()))
        a(f"- `sidewalk` values on roads (segments): " + ", ".join(f"{k} {v}" for k, v in info["sidewalk_values"].items()))
        a(f"- Longest roads with an inferred parallel sidewalk (name, highway, m, share within 15 m): "
          + ("; ".join(f"{n} ({h}, {l} m, {sh_:.0%})" for n, h, l, sh_ in info["inferred_examples"]) or "none"))
        a(f"- Longest roads with unknown sidewalk (name, highway, m): "
          + ("; ".join(f"{n} ({h}, {l} m)" for n, h, l in info["unknown_examples"]) or "none"))
        ex = info["parallel"].get("examples", [])
        a(f"- Likely false positives (name, highway, m, share of points with a parallel sidewalk): "
          + ("; ".join(f"{n} ({h}, {l} m, {p:.0%})" for n, h, l, p in ex) or "none") + "\n")
    if scored:
        w.extend(scored)
    rep.parent.mkdir(parents=True, exist_ok=True)
    rep.write_text("\n".join(w), encoding="utf-8")


if __name__ == "__main__":
    main()

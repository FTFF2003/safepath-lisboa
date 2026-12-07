"""Per-parish sensitivity of the v0.3 cycling mode and of GIRA trips (v0.3 Phase 6). NOT VALIDATED.

    python scripts/v03_parish_sensitivity.py [--pairs 50] [--gira-trips 50]

Cycling: for every parish, random local pairs on the cycling network (nodes at least 30 m inside the parish, 500–3000 m
apart in a straight line), default cycling weights, lambda 1, 2 (the default) and 4, night. Shortest vs best-score
route: overall score gain, detour, time, geometric overlap, length on a track / lane / calm street, and whether the
interface presents the best-score route (gain >= routing.min_alternative_gain; for cycling a route in the same
corridor is still presented with that gain, section 21). By parish: shares and medians, and the rank correlation
between the data completeness of the routes and the gain.

GIRA: for every parish, random trips from a node inside the parish to a node anywhere in the municipality 1–6 km away
(straight line), electric and classic, night. Share of trips with a station within the walking limit at both ends,
share where GIRA is worth it, median saving.

Writes data/<profile>/processed/v03_sensitivity_bike.csv, v03_sensitivity_gira.csv and
documentation/<profile>/v03_parish_sensitivity.md. Prints progress with time and memory.
"""

from __future__ import annotations

import argparse
import random
import time

import _bootstrap  # noqa: F401
import numpy as np
import pandas as pd
import shapely
from _progress import Progress
from scipy.stats import spearmanr

from safepath_core.graph import NoRoute, OutsideArea, TooFarFromNetwork
from safepath_core.routing import closed_edges, compute_routes, mutual_overlap, travel_time_min

from app import storage
from app.core.config import PROJECT_ROOT, get_settings
from app.core.core_params import routing_params, scoring_params
from app.network.service import NetworkService
from app.routing.gira import gira_trip, load_stations
from app.routing.profiles import cycling_summary
from app.routing.scores import route_scores

LAMBDAS = (1.0, 2.0, 4.0)
PERIOD = "night"


def inside_nodes(g, poly, margin=30.0) -> np.ndarray:
    return np.flatnonzero(shapely.contains_xy(poly.buffer(-margin), g.node_x, g.node_y))


def pairs_from(rng, g, a_nodes, b_nodes, n, dmin, dmax, tries=20000):
    out = []
    if len(a_nodes) == 0 or len(b_nodes) == 0:
        return out
    for _ in range(tries):
        a, b = int(a_nodes[rng.randrange(len(a_nodes))]), int(b_nodes[rng.randrange(len(b_nodes))])
        dist = float(np.hypot(g.node_x[a] - g.node_x[b], g.node_y[a] - g.node_y[b]))
        if dmin <= dist <= dmax:
            out.append((a, b, dist))
            if len(out) >= n:
                break
    return out


def main() -> None:
    s = get_settings()
    ap = argparse.ArgumentParser()
    ap.add_argument("--pairs", type=int, default=50)
    ap.add_argument("--gira-trips", type=int, default=50)
    ap.add_argument("--seed", type=int, default=2026)
    args = ap.parse_args()
    p = Progress("v0.3 parish sensitivity")
    p(f"profile {s.profile}: loading the networks")
    svc = NetworkService.from_files(s)
    bike, walk = svc.graph_for("bike"), svc.graphs["walk"]
    rp = routing_params(s, "bike")
    weights = dict(scoring_params(s, "bike").dimension_weights)
    th, buf, max_ov = s.scoring.completeness_threshold, s.routing.overlap_buffer_m, s.routing.max_overlap_share
    min_gain = s.routing.min_alternative_gain
    parishes = storage.read_layer(s.resolve(s.network.boundary_file), "parishes").to_crs(s.crs.projected)
    muni = svc.boundary
    shut_b = closed_edges(bike, PERIOD)
    shut_w = closed_edges(walk, PERIOD)
    rng = random.Random(args.seed)

    # --- cycling ---
    rows = []
    for k, (name, poly) in enumerate(zip(parishes["freguesia"], parishes.geometry.values), 1):
        nodes = inside_nodes(bike, poly)
        for pid, (a, b, dline) in enumerate(pairs_from(rng, bike, nodes, nodes, args.pairs, 500, 3000), 1):
            try:
                o = bike.snap(bike.node_x[a], bike.node_y[a], "Origin", exclude=shut_b)
                d = bike.snap(bike.node_x[b], bike.node_y[b], "Destination", exclude=shut_b)
            except (OutsideArea, TooFarFromNetwork):
                continue
            for lam in LAMBDAS:
                t0 = time.perf_counter()
                try:
                    res = {r.route_type: r for r in compute_routes(bike, o, d, weights, PERIOD, False, rp, frozenset(),
                                                                     lam, ("best_score",))}
                except NoRoute:
                    continue
                ms = (time.perf_counter() - t0) * 1000
                sh, be = res["shortest"], res["best_score"]
                rs_s = route_scores(sh.path, weights, th, frozenset(), PERIOD)
                rs_b = route_scores(be.path, weights, th, frozenset(), PERIOD)
                gain = (None if rs_s["overall"] is None or rs_b["overall"] is None
                        else rs_b["overall"] - rs_s["overall"])
                mo = mutual_overlap(sh.path.line(), be.path.line(), buf)
                cs, cb = cycling_summary(sh.path), cycling_summary(be.path)
                rows.append({
                    "parish": name, "pair": pid, "lambda": lam, "straight_m": round(dline),
                    "shortest_m": round(sh.path.length_m, 1), "best_m": round(be.path.length_m, 1),
                    "detour_ratio": round(be.path.length_m / sh.path.length_m, 4),
                    "shortest_min": round(travel_time_min(sh.path, s.cycling.base_speed_kmh), 2),
                    "best_min": round(travel_time_min(be.path, s.cycling.base_speed_kmh), 2),
                    "overall_shortest": None if rs_s["overall"] is None else round(rs_s["overall"], 2),
                    "overall_best": None if rs_b["overall"] is None else round(rs_b["overall"], 2),
                    "gain": None if gain is None else round(gain, 2),
                    "completeness_shortest": round(rs_s["completeness"], 3),
                    "calm_share_shortest": round(cs["protected_or_calm_km"] * 1000 / max(sh.path.length_m, 1), 3),
                    "calm_share_best": round(cb["protected_or_calm_km"] * 1000 / max(be.path.length_m, 1), 3),
                    "main_road_km_shortest": cs["main_road_km"], "main_road_km_best": cb["main_road_km"],
                    "mutual_overlap": round(mo, 3), "different_corridor": mo <= max_ov,
                    "presented": bool(gain is not None and gain >= min_gain), "routes_ms": round(ms, 1),
                })
        p(f"cycling {k}/{len(parishes)} {name}: {len(nodes)} nodes")
    bdf = pd.DataFrame(rows)
    out_b = PROJECT_ROOT / f"data/{s.profile}/processed/v03_sensitivity_bike.csv"
    bdf.to_csv(out_b, index=False)

    # --- GIRA ---
    load_stations(svc)
    all_w = np.flatnonzero(shapely.contains_xy(muni.buffer(-30), walk.node_x, walk.node_y))
    grows = []
    for k, (name, poly) in enumerate(zip(parishes["freguesia"], parishes.geometry.values), 1):
        nodes = inside_nodes(walk, poly)
        for tid, (a, b, dline) in enumerate(pairs_from(rng, walk, nodes, all_w, args.gira_trips, 1000, 6000), 1):
            try:
                o = walk.snap(walk.node_x[a], walk.node_y[a], "Origin", exclude=shut_w)
                d = walk.snap(walk.node_x[b], walk.node_y[b], "Destination", exclude=shut_w)
            except (OutsideArea, TooFarFromNetwork):
                continue
            for el in (True, False):
                t0 = time.perf_counter()
                tr = gira_trip(svc, o, d, weights, el, PERIOD)
                ms = (time.perf_counter() - t0) * 1000
                grows.append({"parish": name, "trip": tid, "electric": el, "straight_m": round(dline),
                              "status": tr.status, "worth": tr.worth,
                              "start_ok": tr.nearest_start_m is not None and tr.nearest_start_m <= s.gira.max_walk_m,
                              "nearest_start_m": None if tr.nearest_start_m is None else round(tr.nearest_start_m),
                              "walking_only_min": round(tr.walking_only_min, 2),
                              "total_min": round(tr.total_min, 2) if tr.status == "ok" else None,
                              "saving_min": round(tr.saving_min, 2) if tr.status == "ok" else None,
                              "saving_share": round(tr.saving_share, 3) if tr.status == "ok" else None,
                              "gira_ms": round(ms, 1)})
        p(f"GIRA {k}/{len(parishes)} {name}")
    gdf = pd.DataFrame(grows)
    out_g = PROJECT_ROOT / f"data/{s.profile}/processed/v03_sensitivity_gira.csv"
    gdf.to_csv(out_g, index=False)

    # --- summary ---
    def pc(x):
        return "—" if x is None or (isinstance(x, float) and np.isnan(x)) else f"{100 * x:.0f}%"

    def nf(x, nd=1, sign=False):
        if x is None or (isinstance(x, float) and np.isnan(x)):
            return "—"
        return f"{x:+.{nd}f}" if sign else f"{x:.{nd}f}"

    lines = [f"# v0.3 per-parish sensitivity: cycling mode and GIRA ({s.profile}) — NÃO VALIDADO", "",
             f"Generated by `scripts/v03_parish_sensitivity.py` (seed {args.seed}). Night, default cycling weights "
             f"({', '.join(f'{k} {v:g}' for k, v in weights.items())}).", "",
             "## Cycling: shortest vs best-score route", "",
             f"Local pairs per parish: up to {args.pairs} (500–3000 m apart, on the cycling network). \"Presented\": the "
             f"best-score route gains at least {min_gain:g} points (the interface shows it). Calm = track, lane or calm "
             "street (share of the route length).", ""]
    for lam in LAMBDAS:
        x = bdf[bdf["lambda"] == lam]
        lines.append(f"- λ {lam:g}{' (default)' if lam == rp.lambda_ else ''}: presented in {pc(x.presented.mean())} of "
                     f"{len(x)} pairs; median gain {nf(x.gain.median(), sign=True)}, of the presented "
                     f"{nf(x[x.presented].gain.median(), sign=True)}; median detour of the presented "
                     f"×{nf(x[x.presented].detour_ratio.median(), 2)}; calm share {pc(x.calm_share_shortest.mean())} → "
                     f"{pc(x.calm_share_best.mean())}.")
    lines += ["", f"By parish, λ {rp.lambda_:g}:", "",
              "| parish | pairs | presented | median gain (presented) | median detour (presented) | extra min (presented) | calm share shortest → best | main road km shortest → best | completeness |",
              "|---|---:|---:|---:|---:|---:|---:|---:|---:|"]
    x2 = bdf[bdf["lambda"] == rp.lambda_]
    by = []
    for pn, x in x2.groupby("parish"):
        pr = x[x.presented]
        by.append((pn, len(x), x.presented.mean(), pr.gain.median() if len(pr) else np.nan,
                   pr.detour_ratio.median() if len(pr) else np.nan,
                   (pr.best_min - pr.shortest_min).median() if len(pr) else np.nan,
                   x.calm_share_shortest.mean(), x.calm_share_best.mean(),
                   x.main_road_km_shortest.sum(), x.main_road_km_best.sum(), x.completeness_shortest.mean()))
    by.sort(key=lambda r: -r[2])
    for r in by:
        lines.append(f"| {r[0]} | {r[1]} | {pc(r[2])} | {nf(r[3], sign=True)} | ×{nf(r[4], 2)} | {nf(r[5], sign=True)} | "
                     f"{pc(r[6])} → {pc(r[7])} | {nf(r[8])} → {nf(r[9])} | {pc(r[10])} |")
    bp = pd.DataFrame(by, columns=["parish", "n", "presented", "gain", "detour", "extra", "c0", "c1", "m0", "m1", "compl"])
    rho = spearmanr(bp.compl, bp.presented)
    lines += ["", f"Rank correlation between the parish's route data completeness and the share presented: "
              f"ρ {rho.statistic:+.2f} (p {rho.pvalue:.2f}, {len(bp)} parishes).", ""]

    lines += ["## GIRA: trips from each parish", "",
              f"Up to {args.gira_trips} trips per parish, from a point in the parish to a point anywhere in the municipality "
              f"1–6 km away. Station within reach = a station in service within {s.gira.max_walk_m:g} m of walking at "
              "both ends. Worth it: saves at least "
              f"{s.gira.min_saving_min:g} min and {s.gira.min_saving_share:.0%} of the walking time.", "",
              "| parish | trips | station near the origin | GIRA trip possible | worth it (electric) | worth it (classic) | median saving, worth-it trips (electric) |",
              "|---|---:|---:|---:|---:|---:|---:|"]
    gby = []
    for pn, x in gdf.groupby("parish"):
        e, c = x[x.electric], x[~x.electric]
        gby.append((pn, len(e), e.start_ok.mean(), (e.status == "ok").mean(), e.worth.mean(), c.worth.mean(),
                    e[e.worth].saving_min.median() if e.worth.any() else np.nan))
    gby.sort(key=lambda r: -r[4])
    for r in gby:
        lines.append(f"| {r[0]} | {r[1]} | {pc(r[2])} | {pc(r[3])} | {pc(r[4])} | {pc(r[5])} | {nf(r[6], 0)} min |")
    e, c = gdf[gdf.electric], gdf[~gdf.electric]
    lines.append(f"| **Lisboa** | **{len(e)}** | **{pc(e.start_ok.mean())}** | **{pc((e.status == 'ok').mean())}** | "
                 f"**{pc(e.worth.mean())}** | **{pc(c.worth.mean())}** | **{nf(e[e.worth].saving_min.median(), 0)} min** |")
    cov = {}
    cov_md = PROJECT_ROOT / f"documentation/{s.profile}/v03_gira_coverage.md"
    if cov_md.exists():
        for ln in cov_md.read_text(encoding="utf-8").splitlines():
            parts = [q.strip() for q in ln.strip("|").split("|")]
            if len(parts) >= 4 and parts[3].endswith("%") and not parts[0].startswith("**"):
                cov[parts[0]] = float(parts[3].rstrip("%")) / 100
    if cov:
        g2 = pd.DataFrame(gby, columns=["parish", "n", "start", "ok", "we", "wc", "sav"])
        g2["cov"] = g2.parish.map(cov)
        r2 = spearmanr(g2["cov"], g2["we"], nan_policy="omit")
        lines += ["", f"Rank correlation between the GIRA coverage of the parish (share of the walking network within "
                  f"{s.gira.max_walk_m:g} m, `v03_gira_coverage.md`) and the share of trips where GIRA is worth it: "
                  f"ρ {r2.statistic:+.2f} (p {r2.pvalue:.2g})."]
    bt, gt = bdf[bdf["lambda"] == rp.lambda_].routes_ms, gdf.gira_ms
    lines += ["", "## Time per request (core, this run)", "",
              f"Cycling routes (shortest + best score, λ {rp.lambda_:g}): median {bt.median():.0f} ms, 95th percentile "
              f"{bt.quantile(0.95):.0f} ms ({len(bt)} requests). GIRA trip: median {gt.median():.0f} ms, 95th percentile "
              f"{gt.quantile(0.95):.0f} ms ({len(gt)} requests). Without the HTTP and JSON overhead of the API."]
    out = PROJECT_ROOT / f"documentation/{s.profile}/v03_parish_sensitivity.md"
    out.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print("\n".join(lines))
    p("done")


if __name__ == "__main__":
    main()

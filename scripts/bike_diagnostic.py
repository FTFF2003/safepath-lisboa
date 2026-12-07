"""Diagnostic of the cycling mode (v0.3 Phase 4, NOT VALIDATED): how often does it find a different route?

    python scripts/bike_diagnostic.py --tag before [--weights "cycling_infrastructure=30,road_safety=25,slope=30,surface=15"]

200 random pairs of network nodes inside the municipality, 1–6 km apart in a straight line (seed 2026), on the
scored cycling network; λ 1, 2 and 4; night. Per λ: share of trips whose best-score route runs in a different
corridor (mutual overlap ≤ routing.max_overlap_share within routing.overlap_buffer_m, as in the walking mode),
share presented (different corridor and gain ≥ routing.min_alternative_gain), median detour and median gain of the
different-corridor routes, share where λ had to be reduced to respect the detour limit. Also the length-weighted
distribution of the edges' overall score by infrastructure class. Several weight sets can be compared without
rescoring (the dimension scores do not depend on the dimension weights). Appends to
documentation/<profile>/v03_bike_diagnostic.md and data/<profile>/processed/bike_diagnostic_<tag>.csv.
"""

from __future__ import annotations

import argparse
import random

import _bootstrap  # noqa: F401
import numpy as np
import pandas as pd
from shapely.geometry import Point

from safepath_core import Graph
from safepath_core.routing import compute_routes, mutual_overlap, route_scores, segment_overall

from app import storage
from app.core.config import PROJECT_ROOT, get_settings
from app.core.core_params import routing_params, scoring_params

N_PAIRS, SEED, DMIN, DMAX = 200, 2026, 1000, 6000


def route_profile(path, g, infra) -> dict:
    ids, L = path.edge_ids, path.lengths
    gr = g.numeric("grade_pct")[ids]
    c = infra[ids]
    return {"climb": float(np.nansum(np.maximum(gr, 0) * L / 100)),
            "traffic": float(L[c == "traffic"].sum()) / path.length_m,
            "minor": float(L[c == "residential_estimated"].sum()) / path.length_m,
            "protected": float(L[np.isin(c, ["segregated", "shared_path", "painted_lane", "shared_calm"])].sum())
            / path.length_m}


def parse_weights(text: str | None, default: dict) -> dict:
    if not text:
        return dict(default)
    w = {k: 0.0 for k in default}
    for part in text.split(","):
        k, v = part.split("=")
        w[k.strip()] = float(v)
    return w


def main() -> None:
    s = get_settings()
    ap = argparse.ArgumentParser()
    ap.add_argument("--tag", required=True)
    ap.add_argument("--weights", action="append", default=None,
                    help="weight set dim=w,...; repeat for several (default: the configured weights)")
    args = ap.parse_args()
    sp, rp = scoring_params(s, "bike"), routing_params(s, "bike")
    f = s.resolve(s.cycling.scored_file)
    edges = storage.read_layer(f, "directed")
    nodes = storage.read_layer(f, "nodes")
    muni = storage.read_layer(s.resolve(s.network.boundary_file), "study_area").to_crs(s.crs.projected).union_all()
    area = storage.read_layer(s.resolve(s.network.boundary_file), "network_area").to_crs(s.crs.projected).union_all()
    g = Graph(edges, nodes, area, 150.0, mode="bike")
    inside = np.array([muni.buffer(-50).contains(Point(x, y)) for x, y in zip(g.node_x, g.node_y)])
    cand = np.flatnonzero(inside)
    rng = random.Random(SEED)
    pairs = []
    while len(pairs) < N_PAIRS:
        i, j = rng.choice(cand), rng.choice(cand)
        d = float(np.hypot(g.node_x[i] - g.node_x[j], g.node_y[i] - g.node_y[j]))
        if DMIN <= d <= DMAX:
            pairs.append((i, j, d))
    weight_sets = [parse_weights(w, sp.dimension_weights) for w in (args.weights or [None])]
    infra = g.attrs["cycle_infrastructure_raw"].fillna("").astype(str).to_numpy()
    L = g.line_length
    rows = []
    lines = [f"## {args.tag}", ""]
    for w in weight_sets:
        wl = ", ".join(f"{k} {v:g}" for k, v in w.items())
        # edge scores by infrastructure class
        seg = segment_overall(g, {k: v for k, v in w.items() if v > 0}, "night", rp.completeness_threshold)
        lines += [f"### Weights: {wl}", "", "Edge overall score by infrastructure class (length-weighted):", "",
                  "| class | km | p10 | median | p90 |", "|---|---:|---:|---:|---:|"]
        for c in sorted(set(infra), key=lambda c: -np.nanmedian(seg[infra == c]) if (infra == c).any() else 0):
            m = (infra == c) & ~np.isnan(seg)
            if not m.any():
                continue
            o = np.argsort(seg[m])
            cw = np.cumsum(L[m][o]) / L[m].sum()
            q = lambda p: seg[m][o][np.searchsorted(cw, p)]  # noqa: E731
            lines.append(f"| {c} | {L[m].sum() / 2000:.0f} | {q(0.1):.1f} | {q(0.5):.1f} | {q(0.9):.1f} |")
        lines += ["", "(km: directed length / 2, i.e. roughly the street length.)", "",
                  "| λ | trips | different corridor | presented | median detour (different) | median gain (different) | "
                  "median gain (all) | λ reduced |", "|---|---:|---:|---:|---:|---:|---:|---:|"]
        for lam in (1.0, 2.0, 4.0):
            for k, (i, j, d) in enumerate(pairs):
                o = g.snap(g.node_x[i], g.node_y[i])
                dd = g.snap(g.node_x[j], g.node_y[j])
                try:
                    res = compute_routes(g, o, dd, w, "night", False, rp, set(), lam)
                except Exception:  # noqa: BLE001
                    continue
                a, b = res[0], res[1]
                ra = route_scores(a.path, w, rp.completeness_threshold, set(), "night")
                rb = route_scores(b.path, w, rp.completeness_threshold, set(), "night")
                gain = None if ra["overall"] is None or rb["overall"] is None else rb["overall"] - ra["overall"]
                ov = mutual_overlap(a.path.line(), b.path.line(), rp.overlap_buffer_m)
                pa, pb = route_profile(a.path, g, infra), route_profile(b.path, g, infra)
                rows.append({"weights": wl, "lambda": lam, "pair": k, "straight_m": d, "shortest_m": a.path.length_m,
                             "best_m": b.path.length_m, "detour": b.path.length_m / a.path.length_m, "gain": gain,
                             "overlap": ov, "different": ov <= rp.max_overlap_share,
                             "lambda_reduced": b.lambda_used is not None and b.lambda_used < lam,
                             **{f"{k}_shortest": v for k, v in pa.items()}, **{f"{k}_best": v for k, v in pb.items()}})
            x = pd.DataFrame([r for r in rows if r["weights"] == wl and r["lambda"] == lam])
            dif = x[x.different]
            pres = dif[dif.gain.fillna(0) >= s.routing.min_alternative_gain]
            lines.append(f"| {lam:g} | {len(x)} | {len(dif) / len(x):.0%} | {len(pres) / len(x):.0%} | "
                         f"{dif.detour.median() if len(dif) else float('nan'):.2f} | "
                         f"{dif.gain.median() if len(dif) else float('nan'):+.1f} | {x.gain.median():+.1f} | "
                         f"{x.lambda_reduced.mean():.0%} |")
            print(f"{args.tag} | {wl} | λ {lam:g} done", flush=True)
        x = pd.DataFrame([r for r in rows if r["weights"] == wl])
        dif = x[x.different]
        lines += ["", "What the different-corridor routes change (median over those trips; share = of the route length):", "",
                  "| λ | trips | climb shortest → best (m) | less climb | share on main roads without infrastructure | "
                  "share on minor streets (estimated) | share protected or calm |", "|---|---:|---:|---:|---:|---:|---:|"]
        for lam, y in dif.groupby("lambda"):
            lines.append(f"| {lam:g} | {len(y)} | {y.climb_shortest.median():.0f} → {y.climb_best.median():.0f} | "
                         f"{(y.climb_best < y.climb_shortest - 1).mean():.0%} | {y.traffic_shortest.median():.0%} → "
                         f"{y.traffic_best.median():.0%} | {y.minor_shortest.median():.0%} → {y.minor_best.median():.0%} | "
                         f"{y.protected_shortest.median():.0%} → {y.protected_best.median():.0%} |")
        lines.append("")
    pd.DataFrame(rows).to_csv(s.resolve(s.scoring.scored_file).parent / f"bike_diagnostic_{args.tag}.csv", index=False)
    out = PROJECT_ROOT / f"documentation/{s.profile}/v03_bike_diagnostic.md"
    head = ("# v0.3 Phase 4: cycling mode diagnostic (lisboa) — NÃO VALIDADO\n\nGenerated by "
            "`scripts/bike_diagnostic.py`: 200 random pairs inside the municipality, 1–6 km apart in a straight line "
            "(seed 2026), night, detour limit 1.3. *Different corridor*: mutual overlap ≤ 80% within 15 m. "
            "*Presented*: different corridor and gain ≥ 2 points.\n\n")
    prev = out.read_text(encoding="utf-8") if out.exists() else head
    out.write_text(prev + "\n".join(lines) + "\n", encoding="utf-8")
    print("\n".join(lines))


if __name__ == "__main__":
    main()

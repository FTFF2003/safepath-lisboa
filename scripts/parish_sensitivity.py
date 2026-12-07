"""Per-parish sensitivity (v0.2 Phase 5): where does SafePath make a difference?

    python scripts/parish_sensitivity.py [--pairs 100]

For every parish: random local pairs (origin and destination are network nodes at least 30 m inside the parish,
500–2000 m apart in a straight line), default weights, lambda 1 and 2, in two versions of perceived safety (config
`parish_sensitivity.lighting_variants`): "sem_iluminacao" = the default scoring (lighting weight 0; main result);
"com_iluminacao" = the experimental variant with the CML lighting variables (sensitivity only). For each route pair:
shortest vs best-score route, overall score gain, detour, geometric overlap, whether the interface would present
the best-score route as an alternative (different corridor and gain >= routing.min_alternative_gain), and the data
completeness of the shortest route. By parish: shares and medians, and the rank correlation between data completeness
and gain (does a low gain come from missing data or from real homogeneity?).

Writes data/<profile>/processed/parish_sensitivity.csv and documentation/<profile>/parish_sensitivity_summary.md.
Prints progress with time and memory.
"""

from __future__ import annotations

import argparse
import random

import _bootstrap  # noqa: F401
import numpy as np
import pandas as pd
import shapely
from _progress import Progress
from scipy.stats import spearmanr

from safepath_core.graph import NoRoute, OutsideArea, TooFarFromNetwork
from safepath_core.routing import closed_edges, compute_routes, mutual_overlap, route_scores

from app import storage
from app.api.routes import unavailable_dimensions
from app.core.config import get_settings
from app.core.core_params import routing_params
from app.network.service import NetworkService

DIMS = ("perceived_safety", "accessibility", "road_safety", "comfort")


def parish_pairs(g, poly, n: int, dmin: float, dmax: float, rng: random.Random, tries: int = 20000):
    inner = poly.buffer(-30)
    inside = np.flatnonzero(shapely.contains_xy(inner, g.node_x, g.node_y))
    out = []
    if len(inside) < 2:
        return out
    for _ in range(tries):
        a, b = rng.sample(list(inside), 2) if len(inside) < 50 else (inside[rng.randrange(len(inside))],
                                                                     inside[rng.randrange(len(inside))])
        d = float(np.hypot(g.node_x[a] - g.node_x[b], g.node_y[a] - g.node_y[b]))
        if dmin <= d <= dmax:
            out.append((a, b, d))
            if len(out) >= n:
                break
    return out


def main() -> None:
    s = get_settings()
    cfg = s.parish_sensitivity
    ap = argparse.ArgumentParser()
    ap.add_argument("--pairs", type=int, default=cfg.pairs_per_parish)
    args = ap.parse_args()
    p = Progress("parish sensitivity")
    p(f"profile {s.profile}: loading the network")
    svc = NetworkService.from_files(s)
    g = svc.graph
    rp = routing_params(s)
    unav = unavailable_dimensions(s)
    weights = dict(s.sensitivity.weight_sets[cfg.weight_set])
    th, buf = s.scoring.completeness_threshold, s.routing.overlap_buffer_m
    max_ov, min_gain = s.routing.max_overlap_share, s.routing.min_alternative_gain
    parishes = storage.read_layer(s.resolve(s.network.boundary_file), "parishes").to_crs(s.crs.projected)
    rng = random.Random(cfg.seed)
    shut = {per: closed_edges(g, per) for per in set(cfg.lighting_variants.values())}
    rows = []
    for k, (name, poly) in enumerate(zip(parishes["freguesia"], parishes.geometry.values), 1):
        pairs = parish_pairs(g, poly, args.pairs, cfg.min_distance_m, cfg.max_distance_m, rng)
        for pid, (a, b, dline) in enumerate(pairs, 1):
            for variant, period in cfg.lighting_variants.items():
                try:
                    o = g.snap(g.node_x[a], g.node_y[a], "Origin", exclude=shut[period])
                    d = g.snap(g.node_x[b], g.node_y[b], "Destination", exclude=shut[period])
                except (OutsideArea, TooFarFromNetwork):
                    continue
                for lam in cfg.lambdas:
                    try:
                        res = {r.route_type: r for r in compute_routes(g, o, d, weights, period, False, rp, unav, lam,
                                                                         ("best_score",))}
                    except NoRoute:
                        continue
                    sh, be = res["shortest"], res["best_score"]
                    rs_s = route_scores(sh.path, weights, th, unav, period)
                    rs_b = route_scores(be.path, weights, th, unav, period)
                    gain = (None if rs_s["overall"] is None or rs_b["overall"] is None
                            else rs_b["overall"] - rs_s["overall"])
                    mo = mutual_overlap(sh.path.line(), be.path.line(), buf)
                    rows.append({
                        "parish": name, "pair": pid, "variant": variant, "period": period, "lambda": lam,
                        "straight_m": round(dline), "shortest_m": round(sh.path.length_m, 1),
                        "best_m": round(be.path.length_m, 1), "detour_ratio": round(be.path.length_m / sh.path.length_m, 4),
                        "overall_shortest": None if rs_s["overall"] is None else round(rs_s["overall"], 2),
                        "overall_best": None if rs_b["overall"] is None else round(rs_b["overall"], 2),
                        "gain": None if gain is None else round(gain, 2),
                        **{f"gain_{dd}": (None if rs_s["dimensions"][dd]["score"] is None or rs_b["dimensions"][dd]["score"] is None
                                          else round(rs_b["dimensions"][dd]["score"] - rs_s["dimensions"][dd]["score"], 2))
                           for dd in DIMS},
                        "completeness_shortest": round(rs_s["completeness"], 3),
                        "mutual_overlap": round(mo, 3), "different_corridor": mo <= max_ov,
                        "presented": bool(mo <= max_ov and gain is not None and gain >= min_gain),
                        "lambda_used": be.lambda_used,
                    })
        p(f"{k}/{len(parishes)} {name}: {len(pairs)} pairs")
    df = pd.DataFrame(rows)
    out_csv = s.resolve(cfg.output_csv)
    out_csv.parent.mkdir(parents=True, exist_ok=True)
    df.to_csv(out_csv, index=False)

    # parish completeness from the scored segments (length-weighted, night, default weights)
    seg = storage.read_layer(s.resolve(s.scoring.scored_file), "segments",
                             columns=["parish", "length_m", "completeness_default", "completeness_default_day",
                                      "completeness_default_lit", "completeness_default_nightact",
                                      "accessibility_completeness"], ignore_geometry=True)

    def lwm(x, col):
        v = pd.to_numeric(x[col], errors="coerce")
        m = v.notna()
        return float((v[m] * x.loc[m, "length_m"]).sum() / x.loc[m, "length_m"].sum())
    comp = {pn: {"night": lwm(x, "completeness_default"), "day": lwm(x, "completeness_default_day"),
                 "night_lit": lwm(x, "completeness_default_lit"),
                 "night_nightact": lwm(x, "completeness_default_nightact"),
                 "access": lwm(x, "accessibility_completeness")}
            for pn, x in seg.groupby("parish")}

    def summarize(x: pd.DataFrame) -> dict:
        diff = x[x["different_corridor"]]
        return {"pairs": int(len(x)), "different": float(x["different_corridor"].mean()),
                "presented": float(x["presented"].mean()),
                "gain_median_all": float(x["gain"].median()) if x["gain"].notna().any() else np.nan,
                "gain_median_different": float(diff["gain"].median()) if len(diff) and diff["gain"].notna().any() else np.nan,
                "gain_p90": float(x["gain"].quantile(0.9)) if x["gain"].notna().any() else np.nan,
                "detour_median_presented": float(x.loc[x["presented"], "detour_ratio"].median()) if x["presented"].any() else np.nan,
                "completeness_routes": float(x["completeness_shortest"].mean())}

    summ = []
    for (pn, var, lam), x in df.groupby(["parish", "variant", "lambda"]):
        period = cfg.lighting_variants[var]
        summ.append({"parish": pn, "variant": var, "lambda": lam, **summarize(x),
                     "completeness_parish": comp.get(pn, {}).get(period, np.nan),
                     "access_completeness_parish": comp.get(pn, {}).get("access", np.nan)})
    sm = pd.DataFrame(summ)
    p("summary")

    def f(x, nd=1, pctv=False, sign=False):
        if x is None or (isinstance(x, float) and np.isnan(x)):
            return "—"
        if pctv:
            return f"{100 * x:.0f}%"
        return f"{x:+.{nd}f}" if sign else f"{x:.{nd}f}"

    w = ["# Per-parish sensitivity — where does SafePath make a difference?\n",
         f"Generated by `scripts/parish_sensitivity.py` (profile `{s.profile}`). {args.pairs} local pairs per parish "
         f"(network nodes ≥ 30 m inside the parish, {cfg.min_distance_m:g}–{cfg.max_distance_m:g} m apart, seed {cfg.seed}), "
         f"weights `{cfg.weight_set}` {weights}, λ {', '.join(f'{l:g}' for l in cfg.lambdas)}. Two versions of perceived "
         "safety, both at night: **sem iluminação**, the default scoring (lighting weight 0), the **main result**; and "
         "**com iluminação**, the experimental variant with the CML lighting variables (v0.1 weights), a sensitivity "
         "analysis only. *Different corridor*: mutual overlap ≤ "
         f"{max_ov:.0%} within {buf:g} m. *Presented*: different corridor and gain ≥ {min_gain:g} points (what the "
         "interface shows as an alternative). Gains are overall-score points (0–100).\n",
         "Lighting is out of the default scoring because three manual checks could not validate it (methodology, "
         "sections 15 and 17); the second version shows how much each result would depend on it.\n"]
    for lam in cfg.lambdas:
        w += [f"## λ = {lam:g}\n",
              "| Parish | Pairs | Different corridor (sem / com) | Presented (sem / com) | Median gain, different corridor (sem / com) | "
              "Median gain, all (sem / com) | Median detour, presented (sem) | Parish completeness (sem / com) |",
              "|---|---:|---:|---:|---:|---:|---:|---:|"]
        a = sm[(sm["lambda"] == lam) & (sm["variant"] == "sem_iluminacao")].set_index("parish")  # main result
        b = sm[(sm["lambda"] == lam) & (sm["variant"] == "com_iluminacao")].set_index("parish")  # sensitivity
        for pn in a.sort_values("presented", ascending=False).index:
            ra, rb = a.loc[pn], b.loc[pn] if pn in b.index else None
            w.append(f"| {pn} | {int(ra['pairs'])} | {f(ra['different'], pctv=True)} / {f(rb['different'], pctv=True) if rb is not None else '—'} | "
                     f"{f(ra['presented'], pctv=True)} / {f(rb['presented'], pctv=True) if rb is not None else '—'} | "
                     f"{f(ra['gain_median_different'], sign=True)} / {f(rb['gain_median_different'], sign=True) if rb is not None else '—'} | "
                     f"{f(ra['gain_median_all'], sign=True)} / {f(rb['gain_median_all'], sign=True) if rb is not None else '—'} | "
                     f"{f(ra['detour_median_presented'], 2)} | {f(ra['completeness_parish'], pctv=True)} / "
                     f"{f(rb['completeness_parish'], pctv=True) if rb is not None else '—'} |")
        allc = df[(df["lambda"] == lam)].groupby("variant").apply(summarize, include_groups=False)
        w.append("")
        for var, r in allc.items():
            w.append(f"- Whole city, {var}: {r['pairs']} route pairs, different corridor {f(r['different'], pctv=True)}, "
                     f"presented {f(r['presented'], pctv=True)}, median gain in a different corridor "
                     f"{f(r['gain_median_different'], sign=True)}, 90th percentile of gain {f(r['gain_p90'], sign=True)}.")
        w.append("")

    w += ["## Data completeness and gain\n",
          "Rank correlations (Spearman) across the parishes (n = number of parishes) and across route pairs. A positive "
          "correlation with completeness means gains appear where data are complete, i.e. low gains elsewhere may come "
          "from missing data; no correlation points to real homogeneity of the streets.\n",
          "| λ | Version | Parish completeness vs share presented | Parish completeness vs median gain (all) | Accessibility completeness vs share presented | Route completeness vs gain (pairs) |",
          "|---:|---|---:|---:|---:|---:|"]
    for lam in cfg.lambdas:
        for var in cfg.lighting_variants:
            x = sm[(sm["lambda"] == lam) & (sm["variant"] == var)].dropna(subset=["completeness_parish"])
            y = df[(df["lambda"] == lam) & (df["variant"] == var)].dropna(subset=["gain"])

            def rho(u, v):
                if len(u) < 3:
                    return "—"
                r = spearmanr(u, v)
                return f"{r.correlation:+.2f} (p {r.pvalue:.2f})"
            w.append(f"| {lam:g} | {var} | {rho(x['completeness_parish'], x['presented'])} (n {len(x)}) | "
                     f"{rho(x['completeness_parish'], x['gain_median_all'])} | "
                     f"{rho(x['access_completeness_parish'], x['presented'])} | "
                     f"{rho(y['completeness_shortest'], y['gain'])} (n {len(y)}) |")
    w.append("")
    storage.write_text("\n".join(w) + "\n", s.resolve(cfg.summary_file))
    p(f"wrote {out_csv.name} ({len(df)} rows) and {s.resolve(cfg.summary_file).name}")


if __name__ == "__main__":
    main()

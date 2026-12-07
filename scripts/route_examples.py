"""Sample origin-destination pairs and compare the shortest and the best-score route.

    python scripts/route_examples.py [--pairs 150] [--seed 42] [--period night]

Pairs are network nodes inside the study area (30 m from its edge), at least --min-dist apart.
Writes data/<profile>/processed/route_examples.csv. Uses the same code as the API (default weights).
This is a quick look before the full sensitivity analysis of Phase 6.
"""

from __future__ import annotations

import argparse
import csv
import random

import _bootstrap  # noqa: F401
from shapely.geometry import Point

from app.api.routes import unavailable_dimensions
from app.core.config import get_settings
from app.network.service import NetworkService
from app.routing.alternatives import compute_routes, mutual_overlap
from app.routing.paths import NoRoute
from app.routing.scores import route_scores


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--pairs", type=int, default=150)
    ap.add_argument("--seed", type=int, default=42)
    ap.add_argument("--min-dist", type=float, default=500)
    ap.add_argument("--period", choices=["day", "night"], default=None)
    args = ap.parse_args()

    s = get_settings()
    svc = NetworkService.from_files(s)
    period = args.period or s.scoring.default_period
    weights = s.weights.model_dump()
    unavailable = unavailable_dimensions(s)
    th, buf = s.scoring.completeness_threshold, s.routing.overlap_buffer_m

    inner = svc.boundary.buffer(-30)
    pts = [Point(x, y) for x, y in zip(svc.graph.node_x.tolist(), svc.graph.node_y.tolist())]
    pts = [p for p in pts if inner.contains(p)]
    rng = random.Random(args.seed)
    rows, tries = [], 0
    while len(rows) < args.pairs and tries < args.pairs * 20:
        tries += 1
        a, b = rng.sample(pts, 2)
        if a.distance(b) < args.min_dist:
            continue
        ga, gb = svc.to_geographic(a), svc.to_geographic(b)
        o, d = svc.snap(ga.x, ga.y, "Origin"), svc.snap(gb.x, gb.y, "Destination")
        try:
            res = {r.route_type: r for r in compute_routes(svc, o, d, weights, period, False, unavailable)}
        except NoRoute:
            continue
        sh, be = res["shortest"], res["best_score"]
        rs_sh = route_scores(sh.path, weights, th, unavailable, period)
        rs_be = route_scores(be.path, weights, th, unavailable, period)
        ov = mutual_overlap(sh.path.line(), be.path.line(), buf)
        row = {
            "pair": len(rows) + 1,
            "o_lat": round(ga.y, 6), "o_lon": round(ga.x, 6), "d_lat": round(gb.y, 6), "d_lon": round(gb.x, 6),
            "shortest_m": round(sh.path.length_m, 1), "best_m": round(be.path.length_m, 1),
            "detour_ratio": round(be.path.length_m / sh.path.length_m, 3),
            "extra_m": round(be.path.length_m - sh.path.length_m, 1),
            "overall_shortest": None if rs_sh["overall"] is None else round(rs_sh["overall"], 1),
            "overall_best": None if rs_be["overall"] is None else round(rs_be["overall"], 1),
            "lambda_used": be.lambda_used, "mutual_overlap": round(ov, 3),
            "effectively_same": ov > s.routing.max_overlap_share,
        }
        for dim in ("perceived_safety", "accessibility", "road_safety", "comfort"):
            a_, b_ = rs_sh["dimensions"][dim]["score"], rs_be["dimensions"][dim]["score"]
            row[f"{dim}_gain"] = None if a_ is None or b_ is None else round(b_ - a_, 1)
        row["overall_gain"] = (None if row["overall_shortest"] is None or row["overall_best"] is None
                               else round(row["overall_best"] - row["overall_shortest"], 1))
        rows.append(row)

    out = s.resolve(s.scoring.scored_file).with_name("route_examples.csv")
    with open(out, "w", newline="", encoding="utf-8") as f:
        wr = csv.DictWriter(f, fieldnames=list(rows[0]))
        wr.writeheader()
        wr.writerows(rows)

    n = len(rows)
    diff = [r for r in rows if not r["effectively_same"]]
    print(f"{n} pairs (seed {args.seed}, period {period}, lambda {s.routing.lambda_:g}, default weights)")
    print(f"best-score route differs from the shortest (mutual overlap <= {s.routing.max_overlap_share:.0%}): "
          f"{len(diff)} ({len(diff) / n:.0%})")
    if diff:
        g = sorted(r["overall_gain"] for r in diff if r["overall_gain"] is not None)
        e = sorted(r["detour_ratio"] for r in diff)
        print(f"  among those: overall gain median {g[len(g) // 2]:+.1f} (min {g[0]:+.1f}, max {g[-1]:+.1f}); "
              f"detour ratio median {e[len(e) // 2]:.2f} (max {e[-1]:.2f})")
    lowered = sum(1 for r in rows if r["lambda_used"] is not None and r["lambda_used"] < s.routing.lambda_)
    print(f"lambda lowered for the detour limit: {lowered} pairs")
    print(f"wrote {out}")


if __name__ == "__main__":
    main()

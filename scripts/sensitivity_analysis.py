"""Sensitivity analysis (Section 10): how often, by how much and at what cost the best-score route
differs from the shortest route, across lambda values and weight sets.

    python scripts/sensitivity_analysis.py [--pairs N] [--seed S]

For N random origin-destination pairs (config `sensitivity`), and for every lambda x weight set
(night) plus lambda x default weights (day), records: detour ratio, score gain over the shortest
route, share of the best-score route within overlap_buffer_m of the shortest, mutual overlap,
completeness, lambda actually used. Writes a CSV and a markdown summary.
"""

from __future__ import annotations

import argparse
import csv
import statistics as st
import time

import _bootstrap  # noqa: F401

from app import storage
from app.api.routes import unavailable_dimensions
from app.core.config import get_settings
from app.network.service import NetworkService
from safepath_core.routing import make_scorer, mutual_overlap, overlap_share, score_route

from app.core.core_params import routing_params
from app.routing.paths import NoRoute
from app.routing.sampling import random_pairs
from app.routing.scores import route_scores


def q(values, p):
    v = sorted(values)
    return None if not v else v[min(len(v) - 1, int(round(p * (len(v) - 1))))]


def fmt(x, nd=1, sign=False):
    if x is None:
        return "—"
    return f"{x:+.{nd}f}" if sign else f"{x:.{nd}f}"


def main() -> None:
    s = get_settings()
    cfg = s.sensitivity
    ap = argparse.ArgumentParser()
    ap.add_argument("--pairs", type=int, default=cfg.pairs)
    ap.add_argument("--seed", type=int, default=cfg.seed)
    args = ap.parse_args()

    svc = NetworkService.from_files(s)
    rp = routing_params(s)
    unavailable = unavailable_dimensions(s)
    th, buf, max_ov = s.scoring.completeness_threshold, s.routing.overlap_buffer_m, s.routing.max_overlap_share
    combos = [(lam, ws, "night") for lam in cfg.lambdas for ws in cfg.weight_sets]
    if "day" in cfg.periods:
        combos += [(lam, "default", "day") for lam in cfg.lambdas]

    rows = []
    t0 = time.time()
    gen = random_pairs(svc, args.seed, cfg.min_distance_m, cfg.edge_margin_m)
    done = 0
    while done < args.pairs:
        pair = next(gen)
        try:
            search = svc.graph.searcher(pair.origin, pair.destination, rp.v01_endpoints)
            shortest = search.search(None)
            line_s = shortest.line()
            for lam, ws, period in combos:
                weights = cfg.weight_sets[ws]
                scorer = make_scorer(svc.graph, "overall", weights, period, rp, unavailable)
                best = score_route(search, shortest, "best_score", scorer, None, lam, rp)
                line_b = best.path.line()
                rs_s = route_scores(shortest, weights, th, unavailable, period)
                rs_b = route_scores(best.path, weights, th, unavailable, period)
                mo = mutual_overlap(line_s, line_b, buf)
                gain = (None if rs_s["overall"] is None or rs_b["overall"] is None
                        else rs_b["overall"] - rs_s["overall"])
                rows.append({
                    "pair": pair.pair_id, "o_lat": pair.o_lat, "o_lon": pair.o_lon,
                    "d_lat": pair.d_lat, "d_lon": pair.d_lon,
                    "lambda": lam, "weight_set": ws, "period": period,
                    "shortest_m": round(shortest.length_m, 1), "best_m": round(best.path.length_m, 1),
                    "detour_ratio": round(best.path.length_m / shortest.length_m, 4),
                    "extra_m": round(best.path.length_m - shortest.length_m, 1),
                    "overall_shortest": None if rs_s["overall"] is None else round(rs_s["overall"], 2),
                    "overall_best": None if rs_b["overall"] is None else round(rs_b["overall"], 2),
                    "score_gain": None if gain is None else round(gain, 2),
                    "share_best_within_shortest": round(overlap_share(line_b, line_s, buf), 4),
                    "mutual_overlap": round(mo, 4),
                    "different_corridor": mo <= max_ov,
                    # what the interface would present as an alternative (different corridor, gain >= minimum)
                    "presented_as_alternative": mo <= max_ov and gain is not None
                    and gain >= s.routing.min_alternative_gain,
                    "completeness_shortest": round(rs_s["completeness"], 3),
                    "completeness_best": round(rs_b["completeness"], 3),
                    "lambda_used": best.lambda_used,
                    "score_guard_fallback": any("scored below the shortest" in w_ for w_ in best.warnings),
                    "lambda_lowered": best.lambda_used is not None and best.lambda_used < lam
                    and not any("scored below the shortest" in w_ for w_ in best.warnings),
                    "neutral_share_best": round(best.neutral_share, 4),
                })
        except NoRoute:
            continue
        done += 1
        if done % 25 == 0:
            print(f"  {done}/{args.pairs} pairs ({time.time() - t0:.0f} s)")

    out = s.resolve(cfg.output_csv)
    out.parent.mkdir(parents=True, exist_ok=True)
    with open(out, "w", newline="", encoding="utf-8") as f:
        wr = csv.DictWriter(f, fieldnames=list(rows[0]))
        wr.writeheader()
        wr.writerows(rows)

    # --- summary ---
    def group(lam, ws, period):
        return [r for r in rows if r["lambda"] == lam and r["weight_set"] == ws and r["period"] == period]

    lines = ["# Sensitivity analysis", "",
             f"Generated by `scripts/sensitivity_analysis.py`: {args.pairs} random origin-destination pairs inside the "
             f"study area (seed {args.seed}, at least {cfg.min_distance_m:g} m apart, network nodes at least "
             f"{cfg.edge_margin_m:g} m inside the boundary). Detour limit {s.routing.max_detour_ratio:g}x; "
             f"*different corridor* = mutual geometric overlap with the shortest route at most "
             f"{max_ov:.0%} within {buf:g} m. Score gain = overall score of the best-score route minus that of the "
             "shortest route, both computed with the same weight set and period (overall = length-weighted mean of "
             "the segments' overall scores, the quantity the cost optimizes). *Presented as alternative* = different "
             f"corridor and gain of at least {s.routing.min_alternative_gain:g} (`routing.min_alternative_gain`). "
             "Full data: "
             f"`{cfg.output_csv.as_posix()}`.", "",
             "Weights are illustrative; this analysis shows how results depend on them, it does not validate them.", ""]

    def table(title, keys):
        lines.extend([f"## {title}", "",
                      "| λ | Weight set | Period | Different corridor | Presented as alternative | "
                      "Gain, median (p90) when different | "
                      "Gain, median, all pairs | Detour, median (p90) when different | Extra m, median when different | "
                      "λ lowered | Completeness best, median |",
                      "|---:|---|---|---:|---:|---:|---:|---:|---:|---:|---:|"])
        for lam, ws, period in keys:
            g = group(lam, ws, period)
            if not g:
                continue
            diff = [r for r in g if r["different_corridor"]]
            gains_d = [r["score_gain"] for r in diff if r["score_gain"] is not None]
            gains_all = [r["score_gain"] for r in g if r["score_gain"] is not None]
            det = [r["detour_ratio"] for r in diff]
            ext = [r["extra_m"] for r in diff]
            low = sum(r["lambda_lowered"] for r in g)
            comp = [r["completeness_best"] for r in g]
            alt = sum(r["presented_as_alternative"] for r in g)
            lines.append(
                f"| {lam:g} | {ws} | {period} | {len(diff)}/{len(g)} ({len(diff) / len(g):.0%}) | "
                f"{alt}/{len(g)} ({alt / len(g):.0%}) | "
                f"{fmt(q(gains_d, .5), 1, True)} ({fmt(q(gains_d, .9), 1, True)}) | {fmt(q(gains_all, .5), 1, True)} | "
                f"{fmt(q(det, .5), 2)} ({fmt(q(det, .9), 2)}) | {fmt(q(ext, .5), 0)} | {low} | {fmt(q(comp, .5), 2)} |")
        lines.append("")

    table("Lambda (default weights, night)", [(lam, "default", "night") for lam in cfg.lambdas])
    table("Weight sets (night)", [(lam, ws, "night") for ws in cfg.weight_sets for lam in cfg.lambdas])
    if "day" in cfg.periods:
        table("Day vs night (default weights)", [(lam, "default", p) for lam in cfg.lambdas for p in ("night", "day")])

    neg = [r for r in rows if r["score_gain"] is not None and r["score_gain"] < -0.05]
    lines += ["## Checks", "",
              f"- Rows: {len(rows)} ({args.pairs} pairs x {len(combos)} combinations).",
              f"- Rows where the best-score route scores lower than the shortest route: {len(neg)}.",
              f"- Rows where lambda had to be lowered for the detour limit: {sum(r['lambda_lowered'] for r in rows)}.",
              f"- Rows where the score guard fell back to the shortest route (neutral-score segments made the cheaper route "
              f"score lower on the segments with data): {sum(r['score_guard_fallback'] for r in rows)}.",
              f"- Maximum detour ratio: {max(r['detour_ratio'] for r in rows):.3f}.",
              ""]
    storage.write_text("\n".join(lines), s.resolve(cfg.summary_file))
    print("\n".join(lines))
    print(f"wrote {out} and {cfg.summary_file} in {time.time() - t0:.0f} s")


if __name__ == "__main__":
    main()

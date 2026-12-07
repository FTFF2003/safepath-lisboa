"""Export route pairs for a perception survey (Section 10).

    python scripts/export_survey_routes.py [--pairs N] [--seed S] [--pairs-file pairs.csv]

For each origin-destination pair, exports the shortest and the best-score route (default weights,
config `survey.period`, lambda `survey.selection_lambda` — the app itself keeps `routing.lambda`)
labelled A and B in random order:
  survey_routes.geojson  routes (label A/B, pair id) and origin/destination points — no route type, no scores
  survey_routes.csv      pair id, label, distance, duration — what participants may see
  survey_key.csv         which label is which route type, with overall and per-dimension scores and
                         completeness, plus pair-level gains per dimension, extra metres, overlap (keep apart)
  survey_meta.json       parameters, seed, date, how many pairs were examined and why others were skipped

Selection (decision of 2026-11-17): a pair is kept only if the two routes follow clearly different streets
(mutual geometric overlap below `survey.max_mutual_overlap` within overlap_buffer_m) and the best-score
route scores at least `survey.min_overall_gain` higher. Up to `survey.pairs` pairs are exported; fewer if
not enough are found within `survey.candidate_pairs`.
A --pairs-file CSV (columns o_lat, o_lon, d_lat, d_lon) replaces the random sampling.
"""

from __future__ import annotations

import argparse
import csv
import json
import random
from datetime import datetime, timezone

import _bootstrap  # noqa: F401
from shapely.geometry import mapping

from app.api.routes import unavailable_dimensions
from app.core.config import get_settings
from app.network.service import NetworkService
from app.routing.alternatives import compute_routes, mutual_overlap
from app.routing.paths import NoRoute
from app.routing.sampling import Pair, random_pairs
from app.routing.scores import route_scores


def pairs_from_file(svc, path):
    with open(path, encoding="utf-8") as f:
        for i, r in enumerate(csv.DictReader(f), start=1):
            o_lat, o_lon, d_lat, d_lon = (float(r[k]) for k in ("o_lat", "o_lon", "d_lat", "d_lon"))
            yield Pair(i, o_lat, o_lon, d_lat, d_lon, svc.snap(o_lon, o_lat, "Origin"), svc.snap(d_lon, d_lat, "Destination"))


def main() -> None:
    s = get_settings()
    cfg = s.survey
    ap = argparse.ArgumentParser()
    ap.add_argument("--pairs", type=int, default=cfg.pairs)
    ap.add_argument("--seed", type=int, default=cfg.seed)
    ap.add_argument("--pairs-file", default=None)
    args = ap.parse_args()

    svc = NetworkService.from_files(s)
    unavailable = unavailable_dimensions(s)
    weights = s.weights.model_dump()
    th, buf = s.scoring.completeness_threshold, s.routing.overlap_buffer_m
    speed = s.walking_speed_kmh * 1000 / 60
    rng = random.Random(args.seed + 1)  # A/B order; separate stream from the pair sampling
    # Balanced: the shortest route is A in half of the requested pairs, in random order.
    shortest_is_a = [True] * (args.pairs // 2) + [False] * (args.pairs - args.pairs // 2)
    rng.shuffle(shortest_is_a)

    source = (pairs_from_file(svc, args.pairs_file) if args.pairs_file
              else random_pairs(svc, args.seed, cfg.min_distance_m, s.sensitivity.edge_margin_m))
    features, visible, key = [], [], []
    examined = skipped_same = skipped_gain = skipped_noroute = skipped_duplicate = 0
    chosen_lines = []
    for pair in source:
        if len(key) // 2 >= args.pairs or (not args.pairs_file and examined >= cfg.candidate_pairs):
            break
        examined += 1
        try:
            res = {r.route_type: r for r in compute_routes(svc, pair.origin, pair.destination, weights, cfg.period,
                                                           False, unavailable, lam=cfg.selection_lambda,
                                                           types=("best_score",))}
        except NoRoute:
            skipped_noroute += 1
            continue
        sh, be = res["shortest"].path, res["best_score"].path
        ov = mutual_overlap(sh.line(), be.line(), buf)
        if ov >= cfg.max_mutual_overlap:
            skipped_same += 1
            continue
        rs = {"shortest": route_scores(sh, weights, th, unavailable, cfg.period),
              "best_score": route_scores(be, weights, th, unavailable, cfg.period)}
        if rs["shortest"]["overall"] is None or rs["best_score"]["overall"] is None:
            skipped_gain += 1
            continue
        gain = rs["best_score"]["overall"] - rs["shortest"]["overall"]
        if gain < cfg.min_overall_gain:
            skipped_gain += 1
            continue
        be_line = be.line()
        if any(mutual_overlap(be_line, other, buf) > cfg.max_overlap_between_pairs for other in chosen_lines):
            skipped_duplicate += 1
            continue
        chosen_lines.append(be_line)
        pid = len(key) // 2 + 1
        labels = ["A", "B"] if shortest_is_a[pid - 1] else ["B", "A"]
        dims = list(rs["shortest"]["dimensions"])

        def dscore(r, d):
            v = r["dimensions"][d]["score"]
            return None if v is None else round(v, 1)

        pair_cols = {"pair_overall_gain": round(gain, 2),
                     **{f"pair_{d}_gain": (None if dscore(rs["best_score"], d) is None or dscore(rs["shortest"], d) is None
                                           else round(dscore(rs["best_score"], d) - dscore(rs["shortest"], d), 1))
                        for d in dims},
                     "pair_extra_m": round(be.length_m - sh.length_m, 1),
                     "pair_mutual_overlap": round(ov, 3)}
        for rtype, path, label in (("shortest", sh, labels[0]), ("best_score", be, labels[1])):
            features.append({"type": "Feature", "properties": {"pair_id": pid, "label": label, "kind": "route"},
                             "geometry": mapping(svc.to_geographic(path.line()))})
            visible.append({"pair_id": pid, "label": label, "distance_m": round(path.length_m),
                            "duration_min": round(path.length_m / speed)})
            r = rs[rtype]
            key.append({
                "pair_id": pid, "label": label, "route_type": rtype,
                "distance_m": round(path.length_m, 1),
                "detour_ratio": round(path.length_m / sh.length_m, 4),
                "overall_score": round(r["overall"], 1),
                **{f"{d}_score": dscore(r, d) for d in dims},
                **{f"{d}_completeness": round(r["dimensions"][d]["completeness"], 3) for d in dims},
                "data_completeness": round(r["completeness"], 3),
                **pair_cols,
                "o_lat": pair.o_lat, "o_lon": pair.o_lon, "d_lat": pair.d_lat, "d_lon": pair.d_lon,
            })
        for role, lat, lon in (("origin", pair.o_lat, pair.o_lon), ("destination", pair.d_lat, pair.d_lon)):
            features.append({"type": "Feature", "properties": {"pair_id": pid, "kind": role},
                             "geometry": {"type": "Point", "coordinates": [lon, lat]}})

    # Order by pair and label so that row/feature order does not reveal which route is the shortest.
    order = {"A": 0, "B": 1, None: 2}
    features.sort(key=lambda f: (f["properties"]["pair_id"], order.get(f["properties"].get("label")), f["properties"]["kind"]))
    visible.sort(key=lambda r: (r["pair_id"], r["label"]))
    key.sort(key=lambda r: (r["pair_id"], r["label"]))

    out = s.resolve(cfg.output_dir)
    out.mkdir(parents=True, exist_ok=True)
    for old in ("survey_routes.geojson", "survey_routes.csv", "survey_key.csv", "survey_meta.json"):
        (out / old).unlink(missing_ok=True)  # never leave files from an earlier export behind
    if not key:
        print(f"no pair met the criteria (examined {examined}); nothing exported")
        return
    (out / "survey_routes.geojson").write_text(
        json.dumps({"type": "FeatureCollection", "features": features}, ensure_ascii=False), encoding="utf-8")
    for name, rows in (("survey_routes.csv", visible), ("survey_key.csv", key)):
        with open(out / name, "w", newline="", encoding="utf-8") as f:
            wr = csv.DictWriter(f, fieldnames=list(rows[0]))
            wr.writeheader()
            wr.writerows(rows)
    n = len(key) // 2
    meta = {"created_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"), "pairs": n,
            "pairs_requested": args.pairs, "pairs_examined": examined,
            "skipped_overlap": skipped_same, "skipped_gain": skipped_gain, "skipped_no_route": skipped_noroute,
            "skipped_duplicate_of_chosen": skipped_duplicate, "max_overlap_between_pairs": cfg.max_overlap_between_pairs,
            "seed": args.seed, "period": cfg.period, "weights": weights,
            "selection_lambda": cfg.selection_lambda, "app_lambda": s.routing.lambda_,
            "max_mutual_overlap": cfg.max_mutual_overlap, "min_overall_gain": cfg.min_overall_gain,
            "overlap_buffer_m": buf, "pairs_file": args.pairs_file,
            "note": "survey_key.csv reveals which label is which route: keep it away from participants."}
    (out / "survey_meta.json").write_text(json.dumps(meta, indent=2), encoding="utf-8")
    a_short = sum(1 for k in key if k["route_type"] == "shortest" and k["label"] == "A")
    print(f"exported {n} of {args.pairs} requested pairs to {out}; examined {examined} pairs: skipped "
          f"{skipped_same} with overlap >= {cfg.max_mutual_overlap:.0%}, {skipped_gain} with gain < "
          f"{cfg.min_overall_gain:g}, {skipped_duplicate} duplicating a chosen pair, {skipped_noroute} without route; "
          f"shortest labelled A in {a_short}/{n} pairs")
    if n < args.pairs:
        print(f"WARNING: only {n} of {args.pairs} requested pairs found; raise survey.candidate_pairs")


if __name__ == "__main__":
    main()

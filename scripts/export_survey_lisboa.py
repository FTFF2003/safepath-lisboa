"""Perception survey for Lisbon (v0.2, 2026-11-26): 20 A/B route pairs and one image per pair.

    python scripts/export_survey_lisboa.py [--pairs 20 --min-discordant 6 --seed 2026]

Pairs: local trips (network nodes >= 30 m inside one parish, 500–2000 m apart), several parishes. For each, the
shortest route and the best-score route with the current v0.2 configuration (default weights, night, lighting weight
0, lambda survey.selection_lambda). Kept only if the two routes follow different corridors (mutual overlap below
survey.max_mutual_overlap) and the best-score route gains at least survey.min_overall_gain. At least
--min-discordant pairs are cases where the current activity proxy and the experimental night activity disagree on
which route is better (route means of activity_x and activity_night_x, each difference at least 0.5 points), so the
survey can tell the two hypotheses apart. A/B order random, balanced.

Writes to documentation/lisboa/inquerito/ (methodology, section 18):
  pares.csv              pair, label, distance and duration — what participants may see
  rotas.geojson          the routes (pair, label) and origin/destination points, no scores
  imagens/par_XX.png     the two routes (A blue, B orange), origin and destination, scale; light basemap drawn from
                         OSM data (the OpenFreeMap tiles of the app may not be fetched by scripts)
  chave.csv              KEEP APART: for each route, type (shortest / best score), overall score, each dimension,
                         current and night activity, distance, overlap, completeness; pair-level discordance
  meta.json              parameters, seed, date, candidates examined and why others were skipped
"""

from __future__ import annotations

import argparse
import json
import random
from datetime import datetime, timezone
from pathlib import Path

import _bootstrap  # noqa: F401
import geopandas as gpd
import matplotlib
import numpy as np
import pandas as pd
import shapely
from shapely.geometry import mapping

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
from matplotlib.patches import Rectangle  # noqa: E402

from safepath_core.graph import NoRoute, OutsideArea, TooFarFromNetwork  # noqa: E402
from safepath_core.routing import closed_edges, compute_routes, mutual_overlap, route_scores  # noqa: E402

from app import storage  # noqa: E402
from app.api.routes import unavailable_dimensions  # noqa: E402
from app.core.config import PROJECT_ROOT, get_settings  # noqa: E402
from app.core.core_params import routing_params  # noqa: E402
from app.network.service import NetworkService  # noqa: E402

DIMS = ("perceived_safety", "accessibility", "road_safety", "comfort")
BLUE, ORANGE = "#0072B2", "#E69F00"
MIN_ACT_DIFF = 0.5


def route_mean(path, values: np.ndarray) -> float | None:
    v = values[path.edge_ids]
    L = path.lengths
    m = ~np.isnan(v)
    return None if L[m].sum() == 0 else float((v[m] * L[m]).sum() / L[m].sum())


def candidate_pairs(g, parishes, rng, per_parish: int, dmin=500.0, dmax=2000.0):
    """Round-robin over parishes (shuffled), yielding (parish, node a, node b) at the right distance."""
    pools = {}
    for name, poly in zip(parishes["freguesia"], parishes.geometry.values):
        inner = poly.buffer(-30)
        pools[name] = np.flatnonzero(shapely.contains_xy(inner, g.node_x, g.node_y))
    names = list(pools)
    rng.shuffle(names)
    for _ in range(per_parish):
        for name in names:
            idx = pools[name]
            if len(idx) < 2:
                continue
            for _try in range(200):
                a, b = idx[rng.randrange(len(idx))], idx[rng.randrange(len(idx))]
                d = float(np.hypot(g.node_x[a] - g.node_x[b], g.node_y[a] - g.node_y[b]))
                if dmin <= d <= dmax:
                    yield name, a, b
                    break


def draw_pair(ax, pid, lines_ab, o_pt, d_pt, base, s):
    """Light basemap from OSM data, the two routes, origin/destination and a scale bar."""
    edges, green, names = base
    union = shapely.union_all([lines_ab["A"], lines_ab["B"], o_pt, d_pt])
    minx, miny, maxx, maxy = union.bounds
    w, h = maxx - minx, maxy - miny
    side = max(w, h) * 1.25 + 150
    cx, cy = (minx + maxx) / 2, (miny + maxy) / 2
    box = shapely.box(cx - side / 2, cy - side / 2, cx + side / 2, cy + side / 2)
    ax.set_facecolor("#f4f3ef")
    g_in = green[green.intersects(box)]
    if len(g_in):
        g_in.clip(box).plot(ax=ax, color="#dcebd2", edgecolor="none", zorder=1)
    e_in = edges[edges.intersects(box)]
    roads = e_in[e_in["is_road"]]
    paths = e_in[~e_in["is_road"]]
    if len(paths):
        paths.plot(ax=ax, color="#d2d0ca", linewidth=0.6, zorder=2)
    if len(roads):
        roads.plot(ax=ax, color="#ffffff", linewidth=3.2, zorder=3)
        roads.plot(ax=ax, color="#c8c6bf", linewidth=0.5, zorder=3.1)
    # street names: the longest piece of each main named road in view
    lab = roads[roads["name"].notna() & roads["cls"].isin(["primary", "secondary", "tertiary", "residential"])]
    if len(lab):
        lab = lab.assign(L=lab.geometry.length).sort_values("L", ascending=False).drop_duplicates("name").head(10)
        for _, r in lab.iterrows():
            p = r.geometry.interpolate(0.5, normalized=True)
            if box.buffer(-side * 0.05).contains(p):
                ax.text(p.x, p.y, str(r["name"]), fontsize=6.5, color="#6f6d66", ha="center", va="center", zorder=4,
                        bbox=dict(boxstyle="round,pad=0.15", fc="#f4f3ef", ec="none", alpha=0.75))
    # routes: same width (no route looks more important); where they share a street, A is drawn dashed over B so
    # the shared stretch shows both colours alternating
    width = 5.0
    for label in ("A", "B"):
        gpd.GeoSeries([lines_ab[label]]).plot(ax=ax, color="white", linewidth=width + 2.5, zorder=5)
    gpd.GeoSeries([lines_ab["A"]]).plot(ax=ax, color=BLUE, linewidth=width, zorder=6, capstyle="round")
    gpd.GeoSeries([lines_ab["B"]]).plot(ax=ax, color=ORANGE, linewidth=width, zorder=6.5, capstyle="round")
    shared = shapely.intersection(lines_ab["A"], lines_ab["B"].buffer(4))
    if not shared.is_empty and shared.length > 0:
        gpd.GeoSeries([shared]).plot(ax=ax, color=BLUE, linewidth=width, zorder=7, linestyle=(0, (2, 2)))
    for pt, txt in ((o_pt, "Partida"), (d_pt, "Chegada")):
        ax.scatter([pt.x], [pt.y], s=180, c="white", edgecolors="#111", linewidths=2, zorder=8)
        ax.scatter([pt.x], [pt.y], s=40, c="#111", zorder=9)
        ax.annotate(txt, (pt.x, pt.y), xytext=(8, 8), textcoords="offset points", fontsize=9, fontweight="bold",
                    color="#111", zorder=10, bbox=dict(boxstyle="round,pad=0.2", fc="white", ec="#111", lw=0.8))
    # scale bar
    bar = 200 if side < 1800 else 500
    x0, y0 = cx - side / 2 + side * 0.05, cy - side / 2 + side * 0.05
    ax.add_patch(Rectangle((x0, y0), bar, side * 0.008, color="#111", zorder=10))
    ax.text(x0 + bar / 2, y0 + side * 0.02, f"{bar} m", ha="center", va="bottom", fontsize=8, zorder=10)
    ax.set_xlim(cx - side / 2, cx + side / 2)
    ax.set_ylim(cy - side / 2, cy + side / 2)
    ax.set_aspect("equal")
    ax.set_xticks([])
    ax.set_yticks([])
    ax.set_xlabel("")
    ax.set_ylabel("")
    for sp in ax.spines.values():
        sp.set_visible(False)
    handles = [plt.Line2D([], [], color=BLUE, lw=5, label="Rota A"), plt.Line2D([], [], color=ORANGE, lw=5, label="Rota B")]
    ax.legend(handles=handles, loc="upper right", fontsize=9, frameon=True, framealpha=0.9)
    ax.set_title(f"Par {pid}", fontsize=12, loc="left")
    ax.text(0.99, 0.005, "Dados: © contribuidores do OpenStreetMap", transform=ax.transAxes, fontsize=6,
            ha="right", va="bottom", color="#6f6d66")


def main() -> None:
    s = get_settings()
    cfg = s.survey
    ap = argparse.ArgumentParser()
    ap.add_argument("--pairs", type=int, default=20)
    ap.add_argument("--min-discordant", type=int, default=6)
    ap.add_argument("--max-per-parish", type=int, default=1)
    ap.add_argument("--seed", type=int, default=2026)
    ap.add_argument("--out", default="documentation/lisboa/inquerito")
    args = ap.parse_args()
    out = PROJECT_ROOT / args.out
    (out / "imagens").mkdir(parents=True, exist_ok=True)
    for old in list(out.glob("*.csv")) + list(out.glob("*.geojson")) + list((out / "imagens").glob("*.png")):
        old.unlink()
    rng = random.Random(args.seed)

    svc = NetworkService.from_files(s)
    g = svc.graph
    rp = routing_params(s)
    unav = unavailable_dimensions(s)
    weights = s.weights.model_dump()
    period = cfg.period
    th, buf = s.scoring.completeness_threshold, s.routing.overlap_buffer_m
    act, actn = g.numeric("activity_x"), g.numeric("activity_night_x")
    if actn is None or np.all(np.isnan(actn)):
        raise SystemExit("activity_night_x missing: rescore with scripts/calculate_indicators.py")
    shut = closed_edges(g, period)
    parishes = storage.read_layer(s.resolve(s.network.boundary_file), "parishes").to_crs(s.crs.projected)

    cands, skipped, examined = [], {"overlap": 0, "gain": 0, "no_route": 0}, 0
    for parish, a, b in candidate_pairs(g, parishes, rng, per_parish=60):
        if examined >= cfg.candidate_pairs * 3:
            break
        examined += 1
        try:
            o = g.snap(g.node_x[a], g.node_y[a], "Origin", exclude=shut)
            d = g.snap(g.node_x[b], g.node_y[b], "Destination", exclude=shut)
            res = {r.route_type: r for r in compute_routes(g, o, d, weights, period, False, rp, unav,
                                                             cfg.selection_lambda, ("best_score",))}
        except (NoRoute, OutsideArea, TooFarFromNetwork):
            skipped["no_route"] += 1
            continue
        sh, be = res["shortest"], res["best_score"]
        ls, lb = sh.path.line(), be.path.line()
        mo = mutual_overlap(ls, lb, buf)
        if mo >= cfg.max_mutual_overlap:
            skipped["overlap"] += 1
            continue
        rs_s, rs_b = route_scores(sh.path, weights, th, unav, period), route_scores(be.path, weights, th, unav, period)
        if rs_s["overall"] is None or rs_b["overall"] is None or rs_b["overall"] - rs_s["overall"] < cfg.min_overall_gain:
            skipped["gain"] += 1
            continue
        a_s, a_b = route_mean(sh.path, act), route_mean(be.path, act)
        n_s, n_b = route_mean(sh.path, actn), route_mean(be.path, actn)
        da, dn = (a_b or 0) - (a_s or 0), (n_b or 0) - (n_s or 0)
        disc = abs(da) >= MIN_ACT_DIFF and abs(dn) >= MIN_ACT_DIFF and np.sign(da) != np.sign(dn)
        cands.append({"parish": parish, "sh": sh, "be": be, "ls": ls, "lb": lb, "rs_s": rs_s, "rs_b": rs_b,
                      "act": (a_s, a_b), "actn": (n_s, n_b), "mo": mo, "disc": bool(disc), "o": o, "d": d})

    # selection: discordant pairs first (at least --min-discordant), at most --max-per-parish per parish, no repeats
    chosen, per_parish = [], {}

    def ok(c):
        if per_parish.get(c["parish"], 0) >= args.max_per_parish:
            return False
        return all(mutual_overlap(c["lb"], x["lb"], buf) < cfg.max_overlap_between_pairs for x in chosen)

    for c in [c for c in cands if c["disc"]] + [c for c in cands if not c["disc"]]:
        if len(chosen) >= args.pairs:
            break
        if c["disc"] and sum(x["disc"] for x in chosen) >= max(args.min_discordant, 8):
            continue  # keep room for ordinary pairs once the minimum (and a small margin) is reached
        if ok(c):
            chosen.append(c)
            per_parish[c["parish"]] = per_parish.get(c["parish"], 0) + 1
    if len(chosen) < args.pairs:  # second pass: allow a second pair per parish
        for c in cands:
            if len(chosen) >= args.pairs:
                break
            if c not in chosen and per_parish.get(c["parish"], 0) < 2 and \
                    all(mutual_overlap(c["lb"], x["lb"], buf) < cfg.max_overlap_between_pairs for x in chosen):
                chosen.append(c)
                per_parish[c["parish"]] = per_parish.get(c["parish"], 0) + 1
    rng.shuffle(chosen)
    shortest_is_a = [True] * (len(chosen) // 2) + [False] * (len(chosen) - len(chosen) // 2)
    rng.shuffle(shortest_is_a)

    # basemap layers (OSM data of the profile)
    seg = storage.read_layer(s.resolve(s.scoring.scored_file), "segments", columns=["highway", "name", "is_road"])
    seg["is_road"] = seg["is_road"].astype(str).isin(["True", "1"])
    seg["cls"] = seg["highway"].astype(str).str.split(";").str[0].str.replace("_link", "")
    feat = s.resolve(s.network.features_file)
    green = storage.read_layer(feat, "green_area") if "green_area" in storage.list_layers(feat) else \
        gpd.GeoDataFrame(geometry=[], crs=s.crs.projected)
    base = (seg, green, None)

    speed = s.walking_speed_kmh * 1000 / 60
    visible, keyrows, feats = [], [], []
    for k, (c, sh_a) in enumerate(zip(chosen, shortest_is_a), start=1):
        lab = {"A": "shortest", "B": "best_score"} if sh_a else {"A": "best_score", "B": "shortest"}
        routes = {"shortest": (c["sh"], c["ls"], c["rs_s"], c["act"][0], c["actn"][0]),
                  "best_score": (c["be"], c["lb"], c["rs_b"], c["act"][1], c["actn"][1])}
        o_pt, d_pt = c["o"].point, c["d"].point
        for label in ("A", "B"):
            rr, line, rs, a_, n_ = routes[lab[label]]
            visible.append({"par": k, "rota": label, "distancia_m": round(rr.path.length_m),
                            "duracao_min": round(rr.path.length_m / speed)})
            keyrows.append({
                "pair": k, "label": label, "route_type": lab[label], "parish": c["parish"],
                "distance_m": round(rr.path.length_m, 1), "overall": round(rs["overall"], 2),
                **{d: (None if rs["dimensions"][d]["score"] is None else round(rs["dimensions"][d]["score"], 2)) for d in DIMS},
                "activity_current": None if a_ is None else round(a_, 2),
                "activity_night": None if n_ is None else round(n_, 2),
                "completeness": round(rs["completeness"], 3), "mutual_overlap": round(c["mo"], 3),
                "pair_gain_overall": round(c["rs_b"]["overall"] - c["rs_s"]["overall"], 2),
                "pair_activity_discordant": c["disc"],
                "better_by_current_activity": None if None in c["act"] else ("best_score" if c["act"][1] > c["act"][0] else "shortest"),
                "better_by_night_activity": None if None in c["actn"] else ("best_score" if c["actn"][1] > c["actn"][0] else "shortest"),
                "o_lon": round(svc.to_geographic(o_pt).x, 6), "o_lat": round(svc.to_geographic(o_pt).y, 6),
                "d_lon": round(svc.to_geographic(d_pt).x, 6), "d_lat": round(svc.to_geographic(d_pt).y, 6)})
            feats.append({"type": "Feature", "properties": {"par": k, "rota": label},
                          "geometry": mapping(svc.to_geographic(line))})
        for role, pt in (("partida", o_pt), ("chegada", d_pt)):
            feats.append({"type": "Feature", "properties": {"par": k, "ponto": role},
                          "geometry": mapping(svc.to_geographic(pt))})
        fig, ax = plt.subplots(figsize=(8, 8), dpi=150)
        draw_pair(ax, k, {"A": routes[lab["A"]][1], "B": routes[lab["B"]][1]}, o_pt, d_pt, base, s)
        fig.savefig(out / "imagens" / f"par_{k:02d}.png", bbox_inches="tight", facecolor="white")
        plt.close(fig)

    pd.DataFrame(visible).to_csv(out / "pares.csv", index=False, encoding="utf-8")
    pd.DataFrame(keyrows).to_csv(out / "chave.csv", index=False, encoding="utf-8")
    (out / "rotas.geojson").write_text(json.dumps({"type": "FeatureCollection", "features": feats}), encoding="utf-8")
    meta = {"generated_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"), "profile": s.profile,
            "seed": args.seed, "pairs": len(chosen), "discordant_pairs": sum(c["disc"] for c in chosen),
            "parishes": sorted({c["parish"] for c in chosen}), "candidates_examined": examined,
            "candidates_kept": len(cands), "candidates_discordant": sum(c["disc"] for c in cands), "skipped": skipped,
            "criteria": {"max_mutual_overlap": cfg.max_mutual_overlap, "min_overall_gain": cfg.min_overall_gain,
                         "selection_lambda": cfg.selection_lambda, "period": period, "weights": weights,
                         "min_activity_difference": MIN_ACT_DIFF},
            "shortest_labelled_A": sum(shortest_is_a)}
    (out / "meta.json").write_text(json.dumps(meta, indent=1, ensure_ascii=False), encoding="utf-8")
    print(json.dumps({k: v for k, v in meta.items() if k != "criteria"}, ensure_ascii=False))


if __name__ == "__main__":
    main()

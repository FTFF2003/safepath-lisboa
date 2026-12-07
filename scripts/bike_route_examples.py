"""Cycling route examples (v0.3 Phase 4, NOT VALIDATED): best-score route against the shortest one.

    python scripts/bike_route_examples.py

Three trips across Lisbon (Baixa–Campo Grande, Alcântara–Estrela, Parque das Nações–Areeiro), on the scored cycling
network (scripts/calculate_indicators.py --mode bike), default cycling weights, λ 1 and 2, night. For each route:
distance, travel time, detour, overall score and gain, accumulated climb, km on segregated infrastructure, on
calçada / setts and along tram rails, metres walking with the bicycle. Writes documentation/<profile>/
v03_bike_examples.md and one PNG per trip in documentation/<profile>/figures/ (both routes over a light basemap
drawn from the local OSM data: no tiles are fetched).
"""

from __future__ import annotations

from pathlib import Path

import _bootstrap  # noqa: F401
import geopandas as gpd
import matplotlib
import numpy as np
from shapely.geometry import Point

matplotlib.use("Agg")
import matplotlib.patheffects as pe  # noqa: E402
import matplotlib.pyplot as plt  # noqa: E402
from matplotlib.patches import Rectangle  # noqa: E402

from safepath_core import Graph  # noqa: E402
from safepath_core.routing import compute_routes, route_scores, travel_time_min  # noqa: E402

from app import storage  # noqa: E402
from app.core.config import PROJECT_ROOT, get_settings  # noqa: E402
from app.core.core_params import routing_params, scoring_params  # noqa: E402

TRIPS = [  # (label, origin (lat, lon), destination (lat, lon)); points on public squares / stations
    ("Baixa (Rossio) → Campo Grande", ("Rossio", 38.71395, -9.13940), ("Campo Grande", 38.75980, -9.15800)),
    ("Alcântara (Largo do Calvário) → Estrela (Basílica)", ("Largo do Calvário", 38.70360, -9.17820),
     ("Basílica da Estrela", 38.71300, -9.16000)),
    ("Parque das Nações (Oriente) → Areeiro", ("Gare do Oriente", 38.76790, -9.09950),
     ("Praça do Areeiro", 38.74250, -9.13360)),
]
ROUGH = ("sett", "cobblestone", "unhewn_cobblestone")
BLUE, ORANGE = "#0072B2", "#E69F00"


def pt_num(x: float, nd: int) -> str:
    return f"{x:.{nd}f}".replace(".", ",")


def metrics(path, g: Graph) -> dict:
    ids, L = path.edge_ids, path.lengths
    gr = g.numeric("grade_pct")[ids]
    infra = g.attrs["cycle_infrastructure_raw"].fillna("").astype(str).to_numpy()[ids]
    surf = g.attrs["riding_surface_raw"].fillna("").astype(str).to_numpy()[ids]
    tram = g.attrs["tram_rails"].fillna("").astype(str).str.lower().isin(["true", "1"]).to_numpy()[ids]
    return {
        "climb_m": float(np.nansum(np.maximum(gr, 0) * L / 100)),
        "segregated_km": float(L[infra == "segregated"].sum() / 1000),
        "shared_path_km": float(L[infra == "shared_path"].sum() / 1000),
        "lane_calm_km": float(L[np.isin(infra, ["painted_lane", "shared_calm"])].sum() / 1000),
        "traffic_km": float(L[infra == "traffic"].sum() / 1000),
        "minor_km": float(L[infra == "residential_estimated"].sum() / 1000),
        "rough_km": float(L[np.array([s.startswith(ROUGH) for s in surf])].sum() / 1000),
        "tram_km": float(L[tram].sum() / 1000),
        "dismount_m": float(L[infra == "dismount"].sum()),
        "max_up_pct": float(np.nanmax(np.where(L >= 20, gr, np.nan))) if (L >= 20).any() else float("nan"),
    }


def sentence(a: dict, b: dict, ra: dict, rb: dict) -> str:
    """What changed from the shortest (a) to the best-score route (b), largest differences first."""
    sg = lambda x, nd: pt_num(x, nd) if x < 0 else "+" + pt_num(x, nd)  # noqa: E731
    diffs = [  # (difference, decimals, text, importance unit)
        (b["segregated_km"] + b["shared_path_km"] - a["segregated_km"] - a["shared_path_km"], 1,
         "km em pista segregada ou percurso partilhado com peões", 1.0),
        (b["traffic_km"] - a["traffic_km"], 1, "km em vias principais sem infraestrutura", 1.0),
        (b["minor_km"] - a["minor_km"], 1, "km em ruas residenciais (estimadas)", 2.0),
        (b["climb_m"] - a["climb_m"], 0, "m de subida acumulada", 50.0),
        (b["rough_km"] - a["rough_km"], 1, "km em calçada ou paralelepípedo", 0.5),
        (b["tram_km"] - a["tram_km"], 1, "km junto a carris", 0.5),
    ]
    items = sorted([(abs(d) / u, f"{sg(d, nd)} {txt}") for d, nd, txt, u in diffs
                    if abs(d) >= (5 if nd == 0 else 0.05)], reverse=True)
    if not items:
        return "As duas rotas são praticamente equivalentes nos critérios medidos."
    dims = {k: (rb["dimensions"][k]["score"] or 0) - (ra["dimensions"][k]["score"] or 0) for k in ra["dimensions"]
            if ra["dimensions"][k]["score"] is not None and rb["dimensions"][k]["score"] is not None}
    top = max(dims, key=lambda k: dims[k]) if dims else None
    names = {"cycling_infrastructure": "infraestrutura ciclável", "road_safety": "segurança rodoviária",
             "slope": "declive", "surface": "piso"}
    tail = f" A dimensão que mais ganha é {names.get(top, top)} ({sg(dims[top], 0)})." if top else ""
    return "Em relação à mais curta: " + "; ".join(x for _, x in items[:3]) + "." + tail


def draw(i, label, o, d, routes, g, base, green, out: Path, km: dict) -> None:
    lines = {r.route_type: r.path.line() for r in routes}
    allb = gpd.GeoSeries(list(lines.values()) + [o, d], crs=g_crs).total_bounds
    side = max(allb[2] - allb[0], allb[3] - allb[1]) * 1.15 + 300
    cx, cy = (allb[0] + allb[2]) / 2, (allb[1] + allb[3]) / 2
    bbox = (cx - side / 2, cy - side / 2, cx + side / 2, cy + side / 2)
    fig, ax = plt.subplots(figsize=(8, 8), dpi=150)
    ax.set_facecolor("#f2f1ee")
    if len(green):
        green.cx[bbox[0]:bbox[2], bbox[1]:bbox[3]].plot(ax=ax, color="#dfe9d4", linewidth=0, zorder=1)
    b = base.cx[bbox[0]:bbox[2], bbox[1]:bbox[3]]
    b.plot(ax=ax, color="#ffffff", linewidth=2.2, zorder=2)
    b.plot(ax=ax, color="#d2d0cb", linewidth=0.4, zorder=2.1)
    # best-score route wide underneath, shortest narrow on top: both stay visible where they share a corridor
    for rtype, col, z, w in (("best_score", ORANGE, 5, 7.0), ("shortest", BLUE, 6, 3.0)):
        if rtype in lines:
            gpd.GeoSeries([lines[rtype]]).plot(ax=ax, color="white", linewidth=w + 3, zorder=z, capstyle="round")
            gpd.GeoSeries([lines[rtype]]).plot(ax=ax, color=col, linewidth=w, zorder=z + 0.5, capstyle="round")
    for pt, txt in ((o, "Partida"), (d, "Chegada")):
        ax.scatter([pt.x], [pt.y], s=220, c="#111", edgecolors="white", linewidths=2.5, zorder=9)
        ax.annotate(txt, (pt.x, pt.y), xytext=(9, 9), textcoords="offset points", fontsize=10, fontweight="bold",
                    zorder=10, bbox=dict(boxstyle="round,pad=0.25", fc="white", ec="#111", lw=1))
    bar = 500 if side < 4000 else 1000
    x0, y0 = bbox[0] + side * 0.04, bbox[1] + side * 0.04
    ax.add_patch(Rectangle((x0, y0), bar, side * 0.008, color="#111", zorder=10))
    ax.text(x0 + bar / 2, y0 + side * 0.014, f"{bar} m", ha="center", va="bottom", fontsize=9, zorder=10,
            path_effects=[pe.withStroke(linewidth=3, foreground="white")])
    h = [plt.Line2D([], [], color=BLUE, lw=3, label=f"Mais curta ({pt_num(km['shortest'], 1)} km)"),
         plt.Line2D([], [], color=ORANGE, lw=7, label=f"Melhor pontuação ({pt_num(km['best_score'], 1)} km)")]
    ax.legend(handles=h, loc="upper right", fontsize=9, framealpha=0.95)
    ax.text(0.99, 0.01, "Dados: © contribuidores do OpenStreetMap; CML (rede ciclável); DGT (LiDAR)",
            transform=ax.transAxes, fontsize=7, ha="right", va="bottom",
            bbox=dict(boxstyle="round,pad=0.2", fc="white", ec="none", alpha=0.85))
    ax.set_xlim(bbox[0], bbox[2])
    ax.set_ylim(bbox[1], bbox[3])
    ax.set_aspect("equal")
    ax.set_axis_off()
    ax.set_title(f"Bicicleta, exemplo {i}: {label}\n(modo bicicleta não validado)", fontsize=11, loc="left")
    fig.savefig(out, bbox_inches="tight", facecolor="white")
    plt.close(fig)


g_crs = None


def typical_trip(s, g, rp, w):
    """The diagnostic's typical different-corridor trip (λ 1, configured weights), rebuilt from its seed."""
    import pandas as pd
    import bike_diagnostic as bd
    from safepath_core.routing import mutual_overlap
    import random
    f = s.resolve(s.scoring.scored_file).parent / "bike_diagnostic_depois (com rua residencial estimada).csv"
    if not f.exists():
        return None
    x = pd.read_csv(f)
    wl = ", ".join(f"{k} {v:g}" for k, v in w.items())
    x = x[(x["weights"] == wl) & (x["lambda"] == 1.0) & x["different"]]
    if x.empty:
        return None
    score = (x.detour - x.detour.median()).abs() / x.detour.std() + (x.gain - x.gain.median()).abs() / x.gain.std()
    k = int(x.loc[score.idxmin(), "pair"])
    muni = storage.read_layer(s.resolve(s.network.boundary_file), "study_area").to_crs(g_crs).union_all()
    inside = np.array([muni.buffer(-50).contains(Point(a, b)) for a, b in zip(g.node_x, g.node_y)])
    cand = np.flatnonzero(inside)
    rng = random.Random(bd.SEED)
    pairs = []
    while len(pairs) <= k:
        i, j = rng.choice(cand), rng.choice(cand)
        d = float(np.hypot(g.node_x[i] - g.node_x[j], g.node_y[i] - g.node_y[j]))
        if bd.DMIN <= d <= bd.DMAX:
            pairs.append((i, j))
    i, j = pairs[k]
    ll = gpd.GeoSeries([Point(g.node_x[i], g.node_y[i]), Point(g.node_x[j], g.node_y[j])], crs=g_crs).to_crs(4326)
    return (f"Exemplo típico do diagnóstico (par {k})", ("origem", ll.iloc[0].y, ll.iloc[0].x),
            ("destino", ll.iloc[1].y, ll.iloc[1].x))


def main() -> None:
    global g_crs
    s = get_settings()
    g_crs = s.crs.projected
    sp, rp = scoring_params(s, "bike"), routing_params(s, "bike")
    f = s.resolve(s.cycling.scored_file)
    edges = storage.read_layer(f, "directed")
    nodes = storage.read_layer(f, "nodes")
    area = storage.read_layer(s.resolve(s.network.boundary_file), "network_area").to_crs(g_crs).union_all()
    g = Graph(edges, nodes, area, 150.0, mode="bike")
    base = edges[edges["is_road"].fillna("").astype(str).str.lower().isin(["true", "1"])].geometry
    fp = s.resolve(s.network.features_file)
    green = storage.read_layer(fp, "green_area").to_crs(g_crs) if "green_area" in storage.list_layers(fp) else \
        gpd.GeoDataFrame(geometry=[], crs=g_crs)
    figs = PROJECT_ROOT / f"documentation/{s.profile}/figures"
    figs.mkdir(parents=True, exist_ok=True)
    w = sp.dimension_weights
    to_proj = lambda lat, lon: gpd.GeoSeries([Point(lon, lat)], crs=4326).to_crs(g_crs).iloc[0]  # noqa: E731
    lines = [f"# v0.3 Phase 4: cycling route examples ({s.profile}) — NÃO VALIDADO", "",
             "Generated by `scripts/bike_route_examples.py`. Cycling network and criteria of methodology section 21; "
             f"weights {w} (illustrative); detour limit {rp.max_detour_ratio}; night; travel time at "
             f"{s.cycling.base_speed_kmh:g} km/h on the flat, slower uphill and on rough surfaces. Climb = sum of the "
             "rises along the route (LiDAR MDT 2 m). *Calçada/paralelepípedo* = OSM surface sett, cobblestone, "
             "unhewn_cobblestone. *Carris* = tram rails within 3 m along the edge.", ""]
    trips = list(TRIPS)
    typ = typical_trip(s, g, rp, w)
    if typ:
        trips.append(typ)
        lines += ["Trip 4 is not a named place pair: it is the *typical* different-corridor trip of the diagnostic "
                  "(`v03_bike_diagnostic.md`, λ 1, configured weights): the one closest to the median detour and the "
                  "median gain among the trips whose best-score route takes another corridor.", ""]
    for i, (label, (on, olat, olon), (dn, dlat, dlon)) in enumerate(trips, 1):
        o_p, d_p = to_proj(olat, olon), to_proj(dlat, dlon)
        o, d = g.snap(o_p.x, o_p.y, on), g.snap(d_p.x, d_p.y, dn)
        lines += [f"## {i}. {label}", "",
                  f"Start: {on} (snapped {o.distance_m:.0f} m); end: {dn} (snapped {d.distance_m:.0f} m).", "",
                  "| λ | route | km | min | detour | score | gain | climb m | segregated km | shared path km | "
                  "lane / calm km | minor street (est.) km | main road km | calçada/setts km | tram rails km | "
                  "walk-the-bike m |",
                  "|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|"]
        texts = []
        for lam in (1.0, 2.0):
            res = compute_routes(g, o, d, w, "night", False, rp, set(), lam)
            sc = {r.route_type: route_scores(r.path, w, rp.completeness_threshold, set(), "night") for r in res}
            mt = {r.route_type: metrics(r.path, g) for r in res}
            L0 = res[0].path.length_m
            for r in res:
                m, rs = mt[r.route_type], sc[r.route_type]
                gain = None if r.route_type == "shortest" or rs["overall"] is None or sc["shortest"]["overall"] is None \
                    else rs["overall"] - sc["shortest"]["overall"]
                lines.append(
                    f"| {lam:g} | {'shortest' if r.route_type == 'shortest' else 'best score'} | {r.path.length_m / 1000:.2f} | "
                    f"{travel_time_min(r.path, s.cycling.base_speed_kmh):.0f} | {r.path.length_m / L0:.2f} | "
                    f"{'–' if rs['overall'] is None else f'{rs['overall']:.1f}'} | {'–' if gain is None else f'{gain:+.1f}'} | "
                    f"{m['climb_m']:.0f} | {m['segregated_km']:.2f} | {m['shared_path_km']:.2f} | {m['lane_calm_km']:.2f} | "
                    f"{m['minor_km']:.2f} | {m['traffic_km']:.2f} | {m['rough_km']:.2f} | {m['tram_km']:.2f} | {m['dismount_m']:.0f} |")
            best = [r for r in res if r.route_type == "best_score"][0]
            same = abs(best.path.length_m - L0) < 1 and list(best.path.edge_ids) == list(res[0].path.edge_ids)
            txt = ("A rota de melhor pontuação coincide com a mais curta." if same
                   else sentence(mt["shortest"], mt["best_score"], sc["shortest"], sc["best_score"]))
            if best.lambda_used is not None and best.lambda_used < lam:
                txt += f" (λ reduzido para {best.lambda_used:g} para respeitar o desvio máximo.)"
            texts.append(f"- λ = {lam:g}: {txt}")
            if lam == 1.0:
                png = figs / f"bike_example_{i}.png"
                draw(i, label, o.point, d.point, res, g, base, green, png,
                     {r.route_type: r.path.length_m / 1000 for r in res})
        lines += [""] + texts + ["", f"![Exemplo {i}](figures/bike_example_{i}.png)", ""]
        print(f"example {i} done", flush=True)
    out = PROJECT_ROOT / f"documentation/{s.profile}/v03_bike_examples.md"
    out.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print("\n".join(lines))


if __name__ == "__main__":
    main()

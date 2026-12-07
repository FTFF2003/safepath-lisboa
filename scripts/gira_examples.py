"""GIRA trip examples and timing (v0.3, GIRA). NOT VALIDATED.

    python scripts/gira_examples.py

Examples (electric and classic): Baixa (Praça do Comércio) → Campo Grande, Alcântara (Largo do Calvário) → Estrela
(Basílica), a short trip where GIRA should not be worth it (Praça do Comércio → Cais do Sodré), and Rossio → Campo
Grande (no station within the limit with the EMEL file of G1; stations from OpenStreetMap since 2026-12-01). For each: stations, walking and cycling minutes and metres (station ↔ node
links included in the walking), docking, total, walking-only time, saving and whether it is worth it; one PNG per
example (walking parts dashed, cycling part solid, stations marked). Timing: 200 random trips 1–6 km apart inside
the municipality, electric, wall time of plan_gira per request. Writes documentation/<profile>/v03_gira_examples.md
and figures gira_example_*.png.
"""

from __future__ import annotations

import random
import time

import _bootstrap  # noqa: F401
import geopandas as gpd
import matplotlib
import numpy as np
from shapely.geometry import Point

matplotlib.use("Agg")
import matplotlib.patheffects as pe  # noqa: E402
import matplotlib.pyplot as plt  # noqa: E402
from matplotlib.patches import Rectangle  # noqa: E402

from app import storage  # noqa: E402
from app.core.config import PROJECT_ROOT, get_settings  # noqa: E402
from app.core.core_params import scoring_params  # noqa: E402
from app.network.service import NetworkService  # noqa: E402
from app.routing.gira import gira_trip, load_stations  # noqa: E402

TRIPS = [
    ("Baixa (Praça do Comércio) → Campo Grande", (38.70760, -9.13650), (38.75980, -9.15800)),
    ("Alcântara (Largo do Calvário) → Estrela (Basílica)", (38.70360, -9.17820), (38.71300, -9.16000)),
    ("Short trip: Praça do Comércio → Cais do Sodré", (38.70760, -9.13650), (38.70560, -9.14520)),
    ("Rossio → Campo Grande", (38.71395, -9.13940), (38.75980, -9.15800)),
]
WALK_C, BIKE_C = "#333333", "#D55E00"


def fmt(x, nd=1):
    return f"{x:.{nd}f}".replace(".", ",")


def draw(i, label, tr, st, svc, base, green, out):
    crs = svc.settings.crs.projected
    parts = [p for p in (tr.walk1, tr.bike, tr.walk2) if p is not None]
    geoms = [p.line() for p in parts] + [Point(st.x[tr.start], st.y[tr.start]), Point(st.x[tr.end], st.y[tr.end])]
    b = gpd.GeoSeries(geoms, crs=crs).total_bounds
    side = max(b[2] - b[0], b[3] - b[1]) * 1.15 + 300
    cx, cy = (b[0] + b[2]) / 2, (b[1] + b[3]) / 2
    bbox = (cx - side / 2, cy - side / 2, cx + side / 2, cy + side / 2)
    fig, ax = plt.subplots(figsize=(8, 8), dpi=150)
    ax.set_facecolor("#f2f1ee")
    if len(green):
        green.cx[bbox[0]:bbox[2], bbox[1]:bbox[3]].plot(ax=ax, color="#dfe9d4", linewidth=0, zorder=1)
    bb = base.cx[bbox[0]:bbox[2], bbox[1]:bbox[3]]
    bb.plot(ax=ax, color="#ffffff", linewidth=2.2, zorder=2)
    bb.plot(ax=ax, color="#d2d0cb", linewidth=0.4, zorder=2.1)
    # cycling part underneath, walking parts on top (they may share streets with it)
    gpd.GeoSeries([tr.bike.line()]).plot(ax=ax, color="white", linewidth=8, zorder=5, capstyle="round")
    gpd.GeoSeries([tr.bike.line()]).plot(ax=ax, color=BIKE_C, linewidth=5, zorder=6, capstyle="round")
    for p in (tr.walk1, tr.walk2):
        gpd.GeoSeries([p.line()]).plot(ax=ax, color="white", linewidth=4.5, zorder=7)
        gpd.GeoSeries([p.line()]).plot(ax=ax, color=WALK_C, linewidth=2.5, linestyle=(0, (2, 1.5)), zorder=7.5)
    o, d = tr.walk1.line().coords[0], tr.walk2.line().coords[-1]
    for (x, y), txt in ((o, "Partida"), (d, "Chegada")):
        ax.scatter([x], [y], s=200, c="#111", edgecolors="white", linewidths=2.5, zorder=9)
        ax.annotate(txt, (x, y), xytext=(9, 9), textcoords="offset points", fontsize=10, fontweight="bold", zorder=10,
                    bbox=dict(boxstyle="round,pad=0.25", fc="white", ec="#111", lw=1))
    for k, txt in ((tr.start, "GIRA"), (tr.end, "GIRA")):
        ax.scatter([st.x[k]], [st.y[k]], s=180, marker="s", c="#0072B2", edgecolors="white", linewidths=2, zorder=9)
        ax.annotate(f"{txt}: {st.names[k]}", (st.x[k], st.y[k]), xytext=(9, -14), textcoords="offset points",
                    fontsize=8.5, zorder=10, bbox=dict(boxstyle="round,pad=0.2", fc="white", ec="#0072B2", lw=1))
    bar = 500 if side < 4000 else 1000
    x0, y0 = bbox[0] + side * 0.04, bbox[1] + side * 0.04
    ax.add_patch(Rectangle((x0, y0), bar, side * 0.008, color="#111", zorder=10))
    ax.text(x0 + bar / 2, y0 + side * 0.014, f"{bar} m", ha="center", va="bottom", fontsize=9, zorder=10,
            path_effects=[pe.withStroke(linewidth=3, foreground="white")])
    h = [plt.Line2D([], [], color=WALK_C, lw=3, ls=(0, (2, 1.5)), label=f"A pé ({fmt(tr.walk_min, 0)} min)"),
         plt.Line2D([], [], color=BIKE_C, lw=5, label=f"GIRA ({fmt(tr.bike_min, 0)} min)"),
         plt.Line2D([], [], color="#0072B2", marker="s", lw=0, markersize=9, label="Estação GIRA")]
    ax.legend(handles=h, loc="upper right", fontsize=9, framealpha=0.95)
    ax.text(0.99, 0.01, "Dados: © contribuidores do OpenStreetMap (ruas e estações GIRA, ODbL); DGT (LiDAR)",
            transform=ax.transAxes, fontsize=6.5, ha="right", va="bottom",
            bbox=dict(boxstyle="round,pad=0.2", fc="white", ec="none", alpha=0.85))
    ax.set_xlim(bbox[0], bbox[2])
    ax.set_ylim(bbox[1], bbox[3])
    ax.set_aspect("equal")
    ax.set_axis_off()
    ax.set_title(f"GIRA, exemplo {i}: {label}\n({'elétrica' if tr.electric else 'clássica'}; não validado; "
                 f"total {fmt(tr.total_min, 0)} min, a pé de ponta a ponta {fmt(tr.walking_only_min, 0)} min)",
                 fontsize=10.5, loc="left")
    fig.savefig(out, bbox_inches="tight", facecolor="white")
    plt.close(fig)


def main() -> None:
    s = get_settings()
    svc = NetworkService.from_files(s)
    st, meta = load_stations(svc)
    w = scoring_params(s, "bike").dimension_weights
    walk = svc.graphs["walk"]
    edges = storage.read_layer(s.resolve(s.cycling.scored_file), "directed", columns=["is_road"])
    base = edges[edges["is_road"].fillna("").astype(str).str.lower().isin(["true", "1"])].geometry
    fp = s.resolve(s.network.features_file)
    green = storage.read_layer(fp, "green_area").to_crs(s.crs.projected) if "green_area" in storage.list_layers(fp) \
        else gpd.GeoDataFrame(geometry=[], crs=s.crs.projected)
    figs = PROJECT_ROOT / f"documentation/{s.profile}/figures"
    g = s.gira
    lines = [f"# v0.3 GIRA: examples and timing ({s.profile}) — NÃO VALIDADO", "",
             f"Generated by `scripts/gira_examples.py`. Stations: {meta['in_service']} in service of {meta['count']} "
             f"(OpenStreetMap, data of {meta['data_date']}; {len(meta['disabled'])} checked as out of service in the "
             f"GIRA app and left out: {', '.join(d['ref'] for d in meta['disabled'])}; locations only: confirm bikes "
             f"and free docks in the GIRA app). Parameters: "
             f"{g.candidates} candidate stations each side, at most {g.max_walk_m:g} m of walking, walking minutes × "
             f"{g.walk_factor:g}, pickup {g.pickup_min:g} + return {g.return_min:g} min, worth it only if it saves ≥ "
             f"{g.min_saving_min:g} min AND ≥ {g.min_saving_share:.0%} of the walking time; walking "
             f"{s.walking_speed_kmh:g} km/h. Walking includes the station ↔ node links.", ""]
    n = 0
    for label, a, b in TRIPS:
        o = svc.snap(a[1], a[0], "o", "night", "walk")
        d = svc.snap(b[1], b[0], "d", "night", "walk")
        lines += [f"## {label}", "", "| bicycle | start → end station | walk m (links) | walk min | bike km | bike min | "
                  "dock min | total min | walking only min | saving | worth it |", "|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---|"]
        notes = []
        for el in (True, False):
            tr = gira_trip(svc, o, d, w, el)
            if tr.status != "ok":
                lines.append(f"| {'electric' if el else 'classic'} | — | — | — | — | — | — | — | {tr.walking_only_min:.0f} | — | "
                             f"no ({tr.status}) |")
                notes.append(f"- {'Electric' if el else 'Classic'}: {tr.reason}")
                continue
            lines.append(f"| {'electric' if el else 'classic'} | {st.names[tr.start]} → {st.names[tr.end]} | "
                         f"{tr.walk1_m + tr.walk2_m:.0f} ({tr.link_m:.0f}) | {tr.walk_min:.1f} | {tr.bike.length_m / 1000:.2f} | "
                         f"{tr.bike_min:.1f} | {tr.dock_min:g} | {tr.total_min:.1f} | {tr.walking_only_min:.1f} | "
                         f"{tr.saving_min:+.1f} min ({tr.saving_share:+.0%}) | {'yes' if tr.worth else 'no'} |")
            notes.append(f"- {'Electric' if el else 'Classic'}: {tr.reason}")
            if el:
                n += 1
                draw(n, label, tr, st, svc, base, green, figs / f"gira_example_{n}.png")
                notes.append(f"![GIRA example {n}](figures/gira_example_{n}.png)")
        lines += [""] + notes + [""]
        print(label, "done", flush=True)

    # timing: random trips inside the municipality
    rng = random.Random(2026)
    muni = svc.boundary.buffer(-50)
    nodes = [i for i in range(walk.n_nodes) if i % 7 == 0 and muni.contains(Point(walk.node_x[i], walk.node_y[i]))]
    times, status, worth = [], [], 0
    k = 0
    while k < 200:
        i, j = rng.choice(nodes), rng.choice(nodes)
        dist = float(np.hypot(walk.node_x[i] - walk.node_x[j], walk.node_y[i] - walk.node_y[j]))
        if not 1000 <= dist <= 6000:
            continue
        k += 1
        o, d = walk.snap(walk.node_x[i], walk.node_y[i]), walk.snap(walk.node_x[j], walk.node_y[j])
        t0 = time.perf_counter()
        tr = gira_trip(svc, o, d, w, True)
        times.append(time.perf_counter() - t0)
        status.append(tr.status)
        worth += tr.worth
    t = np.array(times) * 1000
    lines += ["## Timing (200 random trips, 1–6 km apart, electric)", "",
              f"plan_gira per request: median {np.median(t):.0f} ms, 95th percentile {np.percentile(t, 95):.0f} ms, max "
              f"{t.max():.0f} ms (walking searches from the origin and to the destination, one cycling search per "
              f"candidate start station, then the three parts rebuilt). Status: "
              f"{ {k_: status.count(k_) for k_ in sorted(set(status))} }; worth it in {worth} of 200 trips.", ""]
    out = PROJECT_ROOT / f"documentation/{s.profile}/v03_gira_examples.md"
    out.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print("\n".join(lines))


if __name__ == "__main__":
    main()

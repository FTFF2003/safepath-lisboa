"""Real measurements of time and memory for the API of a profile.

    python scripts/benchmark.py --pairs 100

Measures, in this process: loading the network service (as the backend does at startup), route requests
through the API (POST /api/routes/calculate: three routes, scores, explanations) for random pairs, and
segment requests by bounding box at zoom 15 (GET /api/segments). Writes data/<profile>/processed/benchmark.json.
"""

from __future__ import annotations

import argparse
import json
import random
import statistics
import time
from itertools import islice

import _bootstrap  # noqa: F401
from _progress import Progress, memory_mb

from app.core.config import get_settings
from app import storage


def pct(values, q):
    v = sorted(values)
    return v[min(int(q * len(v)), len(v) - 1)]


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--pairs", type=int, default=100)
    ap.add_argument("--boxes", type=int, default=30)
    ap.add_argument("--seed", type=int, default=11)
    args = ap.parse_args()
    s = get_settings()
    p = Progress("benchmark")
    mem0, _ = memory_mb()
    p(f"profile {s.profile}: starting the API (loads the network once)")
    from fastapi.testclient import TestClient
    from app.main import app
    t0 = time.perf_counter()
    with TestClient(app) as client:
        load_s = time.perf_counter() - t0
        svc = app.state.network
        mem_loaded, peak_loaded = memory_mb()
        p(f"loaded in {load_s:.1f} s: {svc.graph.n_nodes} nodes, {svc.graph.n_edges} directed edges, "
          f"{len(svc.scored_segments)} map segments")

        from app.routing.sampling import random_pairs
        pairs = list(islice(random_pairs(svc, args.seed, 500, 30), args.pairs))
        times, dists, errors = [], [], 0
        for i, pr in enumerate(pairs, 1):
            body = {"origin": {"lat": pr.o_lat, "lon": pr.o_lon}, "destination": {"lat": pr.d_lat, "lon": pr.d_lon}}
            t = time.perf_counter()
            r = client.post("/api/routes/calculate", json=body)
            times.append(time.perf_counter() - t)
            if r.status_code != 200:
                errors += 1
            else:
                dists.append(r.json()["routes"][0]["distance_m"])
            if i % 25 == 0:
                p(f"routes: {i}/{len(pairs)} requests, median {statistics.median(times) * 1000:.0f} ms so far")
        mem_routes, peak_routes = memory_mb()

        # bounding boxes the size of a phone screen at zoom 15 (about 1.4 x 2.0 km), centred on random nodes
        rng = random.Random(args.seed)
        lon0, lat0, lon1, lat1 = svc.boundary_wgs84.bounds
        dlon, dlat = 0.0165, 0.018
        btimes, sizes, counts, gz = [], [], [], []
        for i in range(args.boxes):
            k = rng.randrange(svc.graph.n_nodes)
            c = svc.to_geographic(__import__("shapely").Point(svc.graph.node_x[k], svc.graph.node_y[k]))
            bbox = f"{c.x - dlon / 2},{c.y - dlat / 2},{c.x + dlon / 2},{c.y + dlat / 2}"
            t = time.perf_counter()
            r = client.get("/api/segments", params={"bbox": bbox, "zoom": 15}, headers={"Accept-Encoding": "gzip"})
            btimes.append(time.perf_counter() - t)
            sizes.append(len(r.content))
            gz.append(int(r.headers.get("content-length", len(r.content))))
            counts.append(len(r.json().get("features", [])) if r.status_code == 200 else -1)
        p(f"segments: {args.boxes} bounding boxes at zoom 15")
        t = time.perf_counter()
        r = client.get(f"/api/segments/{counts and 0}")
        detail_ms = (time.perf_counter() - t) * 1000
        mem_end, peak_end = memory_mb()

    out = {
        "profile": s.profile,
        "machine_note": "Windows 11, 16 logical CPUs, 25 GB RAM; single process, TestClient (no network I/O)",
        "service_load_s": round(load_s, 2),
        "memory_mb": {"before_load": round(mem0), "after_load": round(mem_loaded), "peak_after_load": round(peak_loaded),
                      "after_routes": round(mem_routes), "end": round(mem_end), "peak_end": round(peak_end)},
        "routes": {"requests": len(times), "errors": errors,
                   "median_ms": round(statistics.median(times) * 1000), "p95_ms": round(pct(times, 0.95) * 1000),
                   "max_ms": round(max(times) * 1000),
                   "median_shortest_m": round(statistics.median(dists)) if dists else None},
        "segments_bbox_zoom15": {"requests": len(btimes), "box_deg": [dlon, dlat],
                                 "median_ms": round(statistics.median(btimes) * 1000),
                                 "p95_ms": round(pct(btimes, 0.95) * 1000),
                                 "median_features": int(statistics.median(counts)), "max_features": max(counts),
                                 "median_kb": round(statistics.median(sizes) / 1024), "max_kb": round(max(sizes) / 1024),
                                 "median_kb_gzip": round(statistics.median(gz) / 1024)},
        "segment_detail_first_ms": round(detail_ms),
        "run": p.summary(),
    }
    storage.write_json(out, s.resolve(s.scoring.scored_file).with_name("benchmark.json"))
    p("wrote benchmark.json")
    print(json.dumps({k: v for k, v in out.items() if k != "run"}, indent=1))


if __name__ == "__main__":
    main()

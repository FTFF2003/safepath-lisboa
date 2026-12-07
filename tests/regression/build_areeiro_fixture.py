"""Build the Areeiro regression fixture (run once, on the v0.1 code, with the Areeiro data).

    python tests/regression/build_areeiro_fixture.py

Records, for 20 reproducible pairs and four request variants, the length and the scores of the three
routes. tests/test_regression_areeiro.py checks that later code (profiles, new scoring, new routing
engine) reproduces these values on the Areeiro profile. Generated with the code of the v0.1 stage.
"""

import json
import os
import sys
from itertools import islice
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backend"))
os.environ.setdefault("SAFEPATH_PROFILE", "areeiro")

from app.api.routes import unavailable_dimensions  # noqa: E402
from app.core.config import get_settings  # noqa: E402
from app.network.service import NetworkService  # noqa: E402
from app.routing.alternatives import compute_routes  # noqa: E402
from app.routing.sampling import random_pairs  # noqa: E402
from app.routing.scores import route_scores  # noqa: E402

VARIANTS = {
    "default_night_l1": {"weights": "default", "period": "night", "lam": 1.0, "step_free": False},
    "default_day_l1": {"weights": "default", "period": "day", "lam": 1.0, "step_free": False},
    "access_night_l2": {"weights": "access_first", "period": "night", "lam": 2.0, "step_free": False},
    "road_night_l1_stepfree": {"weights": "road_first", "period": "night", "lam": 1.0, "step_free": True},
}


def main() -> None:
    s = get_settings()
    svc = NetworkService.from_files(s)
    unav = unavailable_dimensions(s)
    th = s.scoring.completeness_threshold
    out = {"note": "SafePath v0.1 regression fixture, Areeiro profile", "pairs": []}
    for pair in islice(random_pairs(svc, 42, 500, 30), 20):
        rec = {"o_lat": pair.o_lat, "o_lon": pair.o_lon, "d_lat": pair.d_lat, "d_lon": pair.d_lon, "variants": {}}
        for name, v in VARIANTS.items():
            w = s.sensitivity.weight_sets[v["weights"]]
            res = compute_routes(svc, pair.origin, pair.destination, w, v["period"], v["step_free"], unav, lam=v["lam"])
            routes = {}
            for r in res:
                rs = route_scores(r.path, w, th, unav, v["period"])
                routes[r.route_type] = {
                    "length_m": round(r.path.length_m, 6),
                    "overall": None if rs["overall"] is None else round(rs["overall"], 6),
                    **{d: (None if x["score"] is None else round(x["score"], 6)) for d, x in rs["dimensions"].items()},
                }
            rec["variants"][name] = routes
        out["pairs"].append(rec)
    target = Path(__file__).with_name("areeiro_v0_1_routes.json")
    target.write_text(json.dumps({"variants": VARIANTS, **out}, indent=1), encoding="utf-8")
    print(f"wrote {target} ({len(out['pairs'])} pairs x {len(VARIANTS)} variants)")


if __name__ == "__main__":
    main()

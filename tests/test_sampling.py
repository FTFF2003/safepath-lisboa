"""Reproducible pair sampling, on SYNTHETIC test data (tests/synthetic.py)."""

from itertools import islice

from app.routing.sampling import random_pairs
from synthetic import synthetic_service


def take(svc, seed, n=5):
    return [(p.o_lat, p.o_lon, p.d_lat, p.d_lon) for p in islice(random_pairs(svc, seed, 100, 0), n)]


def test_same_seed_same_pairs():
    svc = synthetic_service()
    assert take(svc, 1) == take(svc, 1)


def test_pairs_respect_min_distance():
    svc = synthetic_service()
    for p in islice(random_pairs(svc, 3, 150, 0), 10):
        assert p.origin.point.distance(p.destination.point) >= 150 - 25  # snapped points: within snap tolerance

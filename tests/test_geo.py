import random

import pytest
from pyproj import Transformer
from shapely.geometry import Polygon, box

from spatial_lineage import geo


@pytest.mark.parametrize("crs", ["EPSG:32632", "EPSG:32633", "EPSG:3857", "EPSG:32719"])
def test_transforms_match_pyproj(crs):
    t = Transformer.from_crs("EPSG:4326", crs, always_xy=True)
    rng = random.Random(1)
    for _ in range(200):
        if "719" in crs:
            lon, lat = rng.uniform(-72, -66), rng.uniform(-40, -20)
        else:
            lon, lat = rng.uniform(9, 15), rng.uniform(44, 52)
        x, y = geo.from_lonlat(crs, lon, lat)
        rx, ry = t.transform(lon, lat)
        assert abs(x - rx) < 2e-3 and abs(y - ry) < 2e-3
        lon2, lat2 = geo.to_lonlat(crs, x, y)
        assert abs(lon2 - lon) < 1e-8 and abs(lat2 - lat) < 1e-8


def test_unsupported_crs():
    with pytest.raises(geo.UnsupportedCrs):
        geo.parse_crs("EPSG:2056")


def _rand_poly(rng):
    cx, cy = rng.uniform(0, 10), rng.uniform(0, 10)
    pts = [(cx + rng.uniform(1, 3) * c, cy + rng.uniform(1, 3) * s) for c, s in ((1, 0), (0, 1), (-1, 0), (0, -1))]
    return pts + [pts[0]]


def test_ring_intersection_matches_shapely():
    rng = random.Random(7)
    hits = 0
    for _ in range(600):
        a, b = _rand_poly(rng), _rand_poly(rng)
        expect = Polygon(a).intersects(Polygon(b))
        hits += expect
        assert geo.rings_intersect(a, b) == expect
    assert 50 < hits < 550


def test_containment_and_touching():
    big = geo.rect_ring(0, 0, 10, 10)
    small = geo.rect_ring(4, 4, 5, 5)
    assert geo.rings_intersect(big, small) and geo.rings_intersect(small, big)
    assert not geo.rings_intersect(geo.rect_ring(0, 0, 1, 1), geo.rect_ring(2, 2, 3, 3))
    touch = geo.rings_intersect(geo.rect_ring(0, 0, 1, 1), geo.rect_ring(1, 1, 2, 2))
    assert touch == box(0, 0, 1, 1).intersects(box(1, 1, 2, 2))


def test_window_ring_is_rotated_in_other_zone():
    ring = geo.window_ring((690000, 5330000, 720000, 5360000), "EPSG:32633")
    assert len({round(p[0], 3) for p in ring}) > 4

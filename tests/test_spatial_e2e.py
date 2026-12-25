import pytest
from pyproj import Geod, Transformer
from shapely.geometry import Polygon

from spatial_lineage import eo, geo
from spatial_lineage.graph_store import GraphStore
from spatial_lineage.model import Principal
from spatial_lineage.oracle import Oracle
from spatial_lineage.sql_store import SqlStore

ROOT = Principal.root()
CRSS = ["EPSG:4326", "EPSG:3857", "EPSG:32632", "EPSG:32633"]
CENTERS = [(11.576, 48.137), (11.35, 47.95), (12.35, 48.25)]


@pytest.fixture(scope="module")
def wl():
    return eo.build_eo_workload()


@pytest.fixture(scope="module")
def stores(wl):
    g, s = GraphStore(), SqlStore()
    g.ingest_many(wl.events)
    s.ingest_many(wl.events)
    return g, s


def _shapely_window(win, crs, per_edge=8):
    t = Transformer.from_crs(crs, "EPSG:4326", always_xy=True)
    return Polygon([t.transform(x, y) for x, y in geo.rect_ring(*win, per_edge=per_edge)])


@pytest.mark.parametrize("crs", CRSS)
@pytest.mark.parametrize("half_km", [5, 25])
def test_end_to_end_agreement_with_shapely_and_pyproj(wl, stores, crs, half_km):
    g, s = stores
    orc = Oracle(g.dump(), ROOT)
    maps = [e["out"]["id"] for e in wl.events if e["out"]["plevel"] == "L4"][5::9]
    n_hits = 0
    for lon, lat in CENTERS:
        win = eo.window_around(lon, lat, half_km, crs)
        poly = _shapely_window(win, crs)
        for v in maps:
            ref = {a for a in g.upstream(v, ROOT)[0]
                   if Polygon(geo.footprint_ring(g.nodes[a].bbox, g.nodes[a].geom)).intersects(poly)}
            n_hits += len(ref)
            assert g.spatial_upstream(v, win, ROOT, crs=crs) == ref
            assert s.spatial_upstream(v, win, ROOT, crs=crs) == ref
            assert s.spatial_upstream(v, win, ROOT, use_rtree=True, crs=crs) == ref
            assert orc.spatial_upstream(v, win, crs) == ref
    assert n_hits > 0


@pytest.mark.parametrize("crs", CRSS)
def test_window_spans_the_requested_ground_distance(crs):
    geod = Geod(ellps="WGS84")
    win = eo.window_around(11.576, 48.137, 25, crs)
    x0, y0, x1, y1 = win
    t = Transformer.from_crs(crs, "EPSG:4326", always_xy=True)
    ym, xm = (y0 + y1) / 2, (x0 + x1) / 2
    a, b = t.transform(x0, ym), t.transform(x1, ym)
    c, d = t.transform(xm, y0), t.transform(xm, y1)
    assert geod.inv(*a, *b)[2] / 1000.0 == pytest.approx(50, rel=0.01)
    assert geod.inv(*c, *d)[2] / 1000.0 == pytest.approx(50, rel=0.01)


def test_footprints_include_non_convex_polygons(wl):
    polys = [Polygon(f["geom"]) for f in wl.footprints.values() if f["geom"]]
    nonconvex = sum(1 for p in polys if p.area < 0.9999 * p.convex_hull.area)
    assert 0 < nonconvex < len(polys)

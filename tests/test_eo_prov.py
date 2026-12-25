import copy
import random

import pytest
from pyproj import Transformer
from shapely.geometry import Polygon

from spatial_lineage import eo, geo, prov_export
from spatial_lineage.graph_store import GraphStore
from spatial_lineage.model import Principal
from spatial_lineage.oracle import Oracle
from spatial_lineage.sql_store import SqlStore

ROOT = Principal.root()


@pytest.fixture(scope="module")
def wl():
    return eo.build_eo_workload()


@pytest.fixture(scope="module")
def stores(wl):
    g, s = GraphStore(), SqlStore()
    g.ingest_many(wl.events)
    s.ingest_many(wl.events)
    return g, s


def test_workload_is_deterministic_and_ordered(wl):
    again = eo.build_eo_workload()
    assert again.events == wl.events
    ts = [e["ts"] for e in wl.events]
    assert ts == sorted(ts)
    seen = set()
    for e in wl.events:
        assert all(v[0] in seen for v in e["in"])
        seen.add(e["out"]["id"])


def test_processing_chain_levels(wl):
    by_id = {e["out"]["id"]: e for e in wl.events}
    parent_level = {"L1C": {"L0"}, "L2A": {"L1C"}, "L2SP": {"L1TP", "L1GT"}, "L3-LC": {"L3"}, "L4": {"L3-LC"}}
    for e in wl.events:
        pl = e["out"]["plevel"]
        if pl in parent_level:
            assert e["in"] and {by_id[v[0]]["out"]["plevel"] for v in e["in"]} <= parent_level[pl]
    assert wl.stats["l2a_without_l1c"] == 0 and len(wl.stats["crs"]) == 3


def test_reprocessed_tiles_keep_every_l2a_item(wl):
    snap = eo.load_snapshot()
    n_l2a = sum(1 for f in snap["items"] if f["collection"] == "sentinel-2-l2a")
    n_l1c = sum(1 for f in snap["items"] if f["collection"] == "sentinel-2-l1c")
    assert wl.stats["by_level"]["L2A"] == n_l2a and wl.stats["by_level"]["L1C"] == n_l1c
    assert wl.stats["reprocessed_tile_keys"] > 0
    by_id = {e["out"]["id"]: e for e in wl.events}
    for e in wl.events:
        if e["out"]["plevel"] == "L2A":
            assert len(e["in"]) == 1 and by_id[e["in"][0][0]]["out"]["plevel"] == "L1C"


def test_stores_agree_and_policy_matches_oracle(wl, stores):
    g, s = stores
    assert g.dump() == s.dump()
    assert g.a1_violations()[0] == 0
    maps = [e["out"]["id"] for e in wl.events if e["out"]["plevel"] == "L4"]
    rng = random.Random(0)
    for p in (Principal(0, frozenset()), Principal(1, frozenset()), Principal(2, frozenset())):
        orc = Oracle(g.dump(), p)
        kept = GraphStore()
        kept.ingest_many([e for e in wl.events if p.sees(e["out"]["lvl"], e["out"]["cmp"])])
        for v in [m for m in maps if m in orc.vis][:60:6] or []:
            assert g.upstream(v, p)[0] == s.upstream(v, p)[0] == orc.upstream(v)[0]
            assert kept.upstream(v, p) == g.upstream(v, p)
    assert rng is not None


@pytest.mark.parametrize("crs", ["EPSG:4326", "EPSG:3857", "EPSG:32632", "EPSG:32633"])
def test_crs_aware_window_matches_shapely_reference(wl, stores, crs):
    g, s = stores
    to_ll = Transformer.from_crs(crs, "EPSG:4326", always_xy=True)
    win = eo.window_around(11.576, 48.137, 25, crs)
    x0, y0, x1, y1 = win
    corners = [to_ll.transform(x, y) for x, y in ((x0, y0), (x1, y0), (x1, y1), (x0, y1))]
    poly = Polygon(corners)
    maps = [e["out"]["id"] for e in wl.events if e["out"]["plevel"] == "L4"]
    orc = Oracle(g.dump(), ROOT)
    for v in maps[10:200:40]:
        ref = {a for a in g.upstream(v, ROOT)[0]
               if Polygon(geo.footprint_ring(g.nodes[a].bbox, g.nodes[a].geom)).intersects(poly)}
        assert g.spatial_upstream(v, win, ROOT, crs=crs) == ref
        assert s.spatial_upstream(v, win, ROOT, crs=crs) == ref
        assert s.spatial_upstream(v, win, ROOT, use_rtree=False, crs=crs) == ref
        assert orc.spatial_upstream(v, win, crs) == ref


def test_prov_export_valid_and_roundtrips(wl, stores):
    g, _ = stores
    doc = prov_export.export_prov_json(g, unit="days")
    rep = prov_export.validate_prov_json(doc)
    assert rep["violations"] == [] and len(rep["checked"]) == len(prov_export.CHECKS)
    assert prov_export.prov_json_roundtrip(doc)["match"]
    rg = prov_export.to_rdf(doc, g)
    maps = [e["out"]["id"] for e in wl.events if e["out"]["plevel"] == "L4"]
    for v in maps[::60]:
        assert prov_export.sparql_upstream(rg, v) == g.upstream(v, ROOT)[0]


def test_prov_validator_detects_injected_faults(stores):
    g, _ = stores
    doc = prov_export.export_prov_json(g, unit="days")
    gen_id = next(iter(doc["wasGeneratedBy"]))

    d = copy.deepcopy(doc)
    d["wasGeneratedBy"]["ex:extra"] = dict(d["wasGeneratedBy"][gen_id], **{"prov:activity": "ex:act1"})
    assert any(n == "unique-generation" for n, _ in prov_export.validate_prov_json(d)["violations"])

    d = copy.deepcopy(doc)
    d["used"][next(iter(d["used"]))]["prov:entity"] = "ex:missing"
    assert any(n == "typing" for n, _ in prov_export.validate_prov_json(d)["violations"])

    d = copy.deepcopy(doc)
    act = next(iter(d["activity"]))
    d["activity"][act]["prov:startTime"], d["activity"][act]["prov:endTime"] = (
        d["activity"][act]["prov:endTime"], "2000-01-01T00:00:00.000000Z")
    assert any(n == "start-precedes-end" for n, _ in prov_export.validate_prov_json(d)["violations"])


def test_mapping_covers_every_edge_type():
    names = {m[0] for m in prov_export.MAPPING}
    for n in ("used", "wasGeneratedBy", "wasAssociatedWith", "wasAttributedTo", "wasStoredAt", "specializationOf",
              "supersedes", "AssetVersion", "Activity", "Agent", "Asset"):
        assert n in names


def test_repeated_tile_keys_are_split_into_reprocessing_and_adjacent_datastrips(wl):
    snap = eo.load_snapshot()
    l1c = [f for f in snap["items"] if f["collection"] == "sentinel-2-l1c"]
    repro, multi = eo.duplicate_key_classes(l1c)
    assert len(repro) == wl.stats["reprocessed_tile_keys"] and len(multi) == wl.stats["multi_datastrip_tile_keys"]
    assert repro.isdisjoint(multi) and len(repro) + len(multi) == len(eo._duplicate_keys(l1c))
    for k in repro:
        copies = [f for f in l1c if eo._tile_key(f) == k]
        assert len({eo.datastrip_token(f) for f in copies}) == 1
        assert len({f["properties"]["processing:datetime"] for f in copies}) == len(copies)


def test_reprocessing_makes_versions_of_one_asset_and_composites_use_the_newest(wl):
    by_id = {e["out"]["id"]: e for e in wl.events}
    chained = [e for e in wl.events if e["out"]["plevel"] in ("L1C", "L2A") and e["out"]["prev"] is not None]
    assert len(chained) == 2 * wl.stats["reprocessed_tile_keys"]
    for e in chained:
        old = by_id[e["out"]["prev"]]
        assert old["out"]["asset"] == e["out"]["asset"] and old["ts"] < e["ts"]
    for e in wl.events:
        if e["out"]["plevel"] == "L3":
            assets = [by_id[v[0]]["out"]["asset"] for v in e["in"]]
            assert len(assets) == len(set(assets))


def test_workload_links_l2a_to_the_l1c_of_the_same_datastrip(wl):
    snap = eo.load_snapshot()
    l1c = [f for f in snap["items"] if f["collection"] == "sentinel-2-l1c"]
    l2a = [f for f in snap["items"] if f["collection"] == "sentinel-2-l2a"]
    by_key = {}
    for f in l1c:
        by_key.setdefault(eo._tile_key(f), []).append(f)
    l1c_events = {e["out"]["id"] for e in wl.events if e["out"]["plevel"] == "L1C"}
    assert len(l1c_events) == len(l1c)
    time_only_differs = 0
    for a in l2a:
        before = [t for t in by_key[eo._tile_key(a)]
                  if t["properties"]["processing:datetime"] <= a["properties"]["processing:datetime"]]
        same = [t for t in before if eo.datastrip_token(t) == eo.datastrip_token(a)]
        assert same
        time_rule = max(before, key=lambda t: (t["properties"]["processing:datetime"], t["id"]))
        time_only_differs += int(max(same, key=lambda t: (t["properties"]["processing:datetime"], t["id"])) is not time_rule)
    assert time_only_differs == 5  # a tile/time-only rule would link five L2A items to another datastrip's L1C


def test_reprocessing_experiment_runs_and_stores_agree(tmp_path):
    import csv

    from spatial_lineage.bench.eo_experiments import exp_eo_reprocessing

    exp_eo_reprocessing({}, tmp_path)
    cases = list(csv.DictReader(open(tmp_path / "eo_reprocessing_cases.csv")))
    assert cases and all(c["stores_agree"] == "1" and c["oracle_ok"] == "1" and c["supersedes_ok"] == "1" for c in cases)
    assert all(int(c["only_old"]) <= int(c["asset_level"]) for c in cases)

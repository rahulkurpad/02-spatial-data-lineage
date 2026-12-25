from conftest import small_cfg

from spatial_lineage.generator import generate_workflow
from spatial_lineage.graph_store import GraphStore
from spatial_lineage.model import Principal


def _event(eid, vid, ins, lvl, ts):
    return {"eid": eid, "ts": ts, "act": {"id": vid + 1, "kind": "x", "sw": "s", "lvl": lvl, "cmp": -1},
            "agent": {"id": 1}, "loc": {"id": 2}, "in": ins,
            "out": {"id": vid, "asset": vid + 2, "seq": 0, "bbox": [0, 0, 1, 1], "crs": "EPSG:4326",
                    "sum": "0" * 16, "lvl": lvl, "cmp": -1, "prev": None, "slv": lvl}}


def _build(events):
    g = GraphStore()
    g.ingest_many(events)
    return g


def test_edge_below_hidden_input_leaks_existence_through_flag():
    p = Principal(0, frozenset())
    secret = _event(1, 10, [], 3, 1.0)
    for edge_level, leaks in ((3, False), (0, True)):
        public = _event(2, 20, [[10, edge_level, 1.0, 0, 0]], 0, 2.0)
        full = _build([secret, public])
        without = _build([public])
        assert (full.upstream(20, p) != without.upstream(20, p)) is leaks


def test_generated_workloads_satisfy_a1_unless_violation_requested():
    ok = _build(generate_workflow(small_cfg(n_versions=400, p_restricted=0.3)).events)
    assert ok.a1_violations()[0] == 0
    bad = _build(generate_workflow(small_cfg(n_versions=400, p_restricted=0.3, p_a1_violate=0.3)).events)
    assert bad.a1_violations()[0] > 0

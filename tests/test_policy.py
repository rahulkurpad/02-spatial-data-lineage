"""Policy tests: restricted entities must not leak through paths, counts, flags or errors.

The central property is non-interference: for a principal p, deleting or adding content that p may not
see must leave every query answer for p unchanged. It is checked on both engines.
"""

import copy
import random

import pytest
from conftest import small_cfg

from spatial_lineage.generator import generate_workflow
from spatial_lineage.graph_store import GraphStore
from spatial_lineage.model import NodeNotFound, Principal
from spatial_lineage.oracle import Oracle, naive_upstream
from spatial_lineage.sql_store import SqlStore

LOW = [Principal(0, frozenset()), Principal(1, frozenset({0})), Principal(2, frozenset({0, 1})),
       Principal(3, frozenset({2}))]
WINDOW = (100.0, 100.0, 700.0, 700.0)


def build(events):
    g, s = GraphStore(), SqlStore()
    g.ingest_many(events)
    s.ingest_many(events)
    return g, s


def hidden_event(ev, p):
    o = ev["out"]
    return not p.sees(o["lvl"], o["cmp"])


def inject_hidden(events, p, rng, k=40):
    """Add events that p cannot see, hanging off random visible versions."""
    visible = [e["out"] for e in events if not hidden_event(e, p)]
    nid = 10**7
    extra = []
    for i in range(k):
        src = rng.choice(visible)
        if p.comps is not None and p.clearance >= 3:
            hidden_cmp = next(c for c in range(3) if c not in p.comps)
            lvl, cmp_, cm = 0, hidden_cmp, 1 << hidden_cmp
        else:
            lvl, cmp_, cm = 3, -1, 0
        nid += 10
        extra.append({
            "eid": nid, "ts": 1e6 + i,
            "act": {"id": nid + 1, "kind": "export", "sw": "x", "lvl": lvl, "cmp": cmp_},
            "agent": {"id": events[0]["agent"]["id"]}, "loc": {"id": events[0]["loc"]["id"]},
            "in": [[src["id"], 3 if lvl == 3 else 0, 1.0, 0, cm]],
            "out": {"id": nid + 2, "asset": nid + 3, "seq": 0, "bbox": list(src["bbox"]), "crs": "EPSG:4326",
                    "sum": "0" * 16, "lvl": lvl, "cmp": cmp_, "prev": None, "slv": lvl},
        })
    return events + extra


def answers(store, p, vids):
    out = {}
    rng = random.Random(1)
    for v in vids:
        up, flag = store.upstream(v, p)
        out[v] = (up, flag, store.upstream(v, p, 3), store.downstream(v, p), store.downstream(v, p, 2),
                  store.spatial_upstream(v, WINDOW, p))
        other = rng.choice(vids)
        out[(v, other)] = store.compare(v, other, p)
        tgt = rng.choice(sorted(up)) if up else other
        pth = store.path(v, tgt, p)
        out[(v, tgt)] = None if pth is None else len(pth)
    return out


@pytest.fixture(scope="module")
def base():
    wf = generate_workflow(small_cfg(n_versions=500, p_restricted=0.3, n_comps=3, p_comp=0.5, seed=11))
    return wf.events


@pytest.mark.parametrize("pi", range(len(LOW)))
def test_non_interference_under_hidden_mutation(base, pi):
    p = LOW[pi]
    g0, s0 = build(base)
    vids = [v for v in sorted(g0.version_ids()) if g0._visible(v, p)]
    vids = random.Random(0).sample(vids, min(25, len(vids)))
    assert vids
    removed = [e for e in base if not hidden_event(e, p)]
    assert len(removed) < len(base), "policy must hide something"
    injected = inject_hidden(copy.deepcopy(base), p, random.Random(5))
    for mutated in (removed, injected):
        g1, s1 = build(mutated)
        for a, b in ((g0, g1), (s0, s1), (g0, s1), (s0, g1)):
            assert answers(a, p, vids) == answers(b, p, vids)


def test_hidden_and_absent_errors_are_indistinguishable(base):
    p = LOW[0]
    g, s = build(base)
    hidden = next(v for v in g.version_ids() if not g._visible(v, p))
    absent = 10**9
    for st in (g, s):
        with pytest.raises(NodeNotFound) as eh:
            st.upstream(hidden, p)
        with pytest.raises(NodeNotFound) as ea:
            st.upstream(absent, p)
        assert str(eh.value) == f"version {hidden} not found"
        assert str(eh.value).replace(str(hidden), "N") == str(ea.value).replace(str(absent), "N")
        assert type(eh.value) is type(ea.value)
        for call in (lambda: st.downstream(hidden, p), lambda: st.compare(hidden, hidden, p),
                     lambda: st.spatial_upstream(hidden, WINDOW, p)):
            with pytest.raises(NodeNotFound):
                call()
        vis = next(v for v in g.version_ids() if g._visible(v, p))
        assert st.path(vis, hidden, p) is None
        assert st.path(vis, absent, p) is None


def test_paths_never_transit_hidden_nodes(base):
    g, s = build(base)
    root = Principal.root()
    rng = random.Random(2)
    checked = 0
    for p in LOW:
        orc = Oracle(g.dump(), p)
        vids = [v for v in g.version_ids() if v in orc.vis]
        for v in rng.sample(vids, min(30, len(vids))):
            anc, _ = g.upstream(v, root)
            for t in rng.sample(sorted(anc), min(5, len(anc))):
                for st in (g, s):
                    path = st.path(v, t, p)
                    if path is not None:
                        assert all(x in orc.vis for x in path) and orc.valid_path(path)
                        checked += 1
                    else:
                        assert orc.path_length(v, t) is None
    assert checked > 50


def test_naive_strategies_do_leak_positive_control(base):
    """Guards the guard: the leakage metrics must be able to detect leaks."""
    g, _ = build(base)
    p = LOW[0]
    leaks_none = leaks_out = 0
    for v in g.version_ids():
        if not g._visible(v, p):
            continue
        truth, _ = g.upstream(v, p)
        leaks_none += naive_upstream(g, v, p, "none") != truth
        leaks_out += naive_upstream(g, v, p, "output") != truth
    assert leaks_none > 0 and leaks_out > 0


def test_incomplete_flag_ignores_hidden_missing_content(base):
    """A visible lineage whose only gaps are hidden must not be flagged incomplete."""
    p = LOW[0]
    dropped = [e for e in base if hidden_event(e, p)]
    kept = [e for e in base if not hidden_event(e, p)]
    g, _ = build(kept)
    flagged = [v for v in g.version_ids() if g._visible(v, p) and g.upstream(v, p)[1]]
    assert flagged == [] and dropped

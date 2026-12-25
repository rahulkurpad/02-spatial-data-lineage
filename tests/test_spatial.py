import random

import pytest
from conftest import small_cfg

from spatial_lineage.generator import generate_workflow
from spatial_lineage.graph_store import GraphStore
from spatial_lineage.model import Principal
from spatial_lineage.oracle import Oracle
from spatial_lineage.sql_store import SqlStore

ROOT = Principal.root()


@pytest.fixture(scope="module")
def stores():
    wf = generate_workflow(small_cfg(n_versions=500, depth=10))
    g, s = GraphStore(), SqlStore()
    g.ingest_many(wf.events)
    s.ingest_many(wf.events)
    return g, s


def test_window_drives_rtree_scan(stores):
    _, s = stores
    plan = [ln for ln in s.explain_spatial(True) if "VIRTUAL TABLE" in ln]
    assert plan and "INDEX 2:" in plan[0] and "INDEX 1:" not in plan[0]
    assert not [ln for ln in s.explain_spatial(False) if "VIRTUAL TABLE" in ln]


def test_spatial_strategies_agree(stores):
    g, s = stores
    orc = Oracle(g.dump(), ROOT)
    rng = random.Random(3)
    for v in rng.sample(sorted(g.version_ids()), 40):
        x, y = rng.uniform(0, 800), rng.uniform(0, 800)
        w = (x, y, x + rng.uniform(5, 300), y + rng.uniform(5, 300))
        ref = orc.spatial_upstream(v, w)
        assert g.spatial_upstream(v, w, ROOT) == ref
        assert s.spatial_upstream(v, w, ROOT, use_rtree=True) == ref
        assert s.spatial_upstream(v, w, ROOT, use_rtree=False) == ref


def test_sql_variants_agree(stores):
    g, s = stores
    rng = random.Random(4)
    for v in rng.sample(sorted(g.version_ids()), 40):
        for hops in (None, 1, 3):
            ref = g.upstream(v, ROOT, hops)
            assert s.upstream(v, ROOT, hops) == ref == s.upstream(v, ROOT, hops, two_pass=True)
        for t in sorted(g.upstream(v, ROOT)[0])[:5]:
            a, b, c = s.path(v, t, ROOT), s.path(v, t, ROOT, early_stop=False), g.path(v, t, ROOT)
            assert len(a) == len(b) == len(c)
            assert a[0] == v and a[-1] == t


def test_unlabelled_equals_root_and_view_equals_enforced(stores):
    g, s = stores
    unl = Principal.unlabelled()
    p = Principal(1, frozenset({0}))
    view = g.visible_view(p)
    rng = random.Random(5)
    for v in rng.sample(sorted(g.version_ids()), 40):
        assert g.upstream(v, unl) == g.upstream(v, ROOT) == s.upstream(v, unl) == s.upstream(v, ROOT)
        assert g.downstream(v, unl) == g.downstream(v, ROOT) == s.downstream(v, unl)
        if g._visible(v, p):
            assert view.upstream(v, unl) == g.upstream(v, p)
            assert view.downstream(v, unl) == g.downstream(v, p)

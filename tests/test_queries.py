import random

import pytest
from conftest import PRINCIPALS, sample_versions

from spatial_lineage.model import NodeNotFound, Principal
from spatial_lineage.oracle import Oracle

WINDOW = (200.0, 200.0, 600.0, 600.0)


def test_stores_hold_identical_graphs(stores):
    g, s = stores
    assert g.dump() == s.dump()


@pytest.mark.parametrize("pi", range(len(PRINCIPALS)))
def test_engines_match_oracle(stores, pi):
    g, s = stores
    p = PRINCIPALS[pi]
    orc = Oracle(g.dump(), p)
    rng = random.Random(pi)
    vis = [v for v in sample_versions(g, 60, seed=pi) if v in orc.vis]
    assert vis
    for v in vis[:20]:
        for hops in (None, 2, 5):
            ref = orc.upstream(v, hops)
            assert g.upstream(v, p, hops) == ref
            assert s.upstream(v, p, hops) == ref
            assert g.downstream(v, p, hops) == orc.downstream(v, hops)
            assert s.downstream(v, p, hops) == orc.downstream(v, hops)
        assert g.spatial_upstream(v, WINDOW, p) == orc.spatial_upstream(v, WINDOW)
        assert s.spatial_upstream(v, WINDOW, p) == orc.spatial_upstream(v, WINDOW)
        assert s.spatial_upstream(v, WINDOW, p, use_rtree=False) == orc.spatial_upstream(v, WINDOW)
        other = rng.choice(vis)
        assert g.compare(v, other, p) == orc.compare(v, other) == s.compare(v, other, p)
        anc = sorted(orc.upstream(v)[0])
        targets = rng.sample(anc, min(3, len(anc))) + [rng.choice(vis)]
        for t in targets:
            n = orc.path_length(v, t)
            for st in (g, s):
                path = st.path(v, t, p)
                if n is None:
                    assert path is None
                else:
                    assert path is not None and len(path) == n
                    assert path[0] == v and path[-1] == t and orc.valid_path(path)


def test_min_confidence_filters_inferred_edges(stores):
    g, s = stores
    root = Principal.root()
    sizes = []
    for v in sample_versions(g, 30):
        full, _ = g.upstream(v, root)
        strict, _ = g.upstream(v, root, None, 1.0)
        assert strict <= full
        assert s.upstream(v, root, None, 1.0) == (strict, g.upstream(v, root, None, 1.0)[1])
        sizes.append(len(full) - len(strict))
    assert max(sizes) > 0


def test_bounded_hops_monotone(stores):
    g, _ = stores
    root = Principal.root()
    v = max(sample_versions(g, 40), key=lambda x: len(g.upstream(x, root)[0]))
    prev: set[int] = set()
    for h in range(0, 10):
        cur, _ = g.upstream(v, root, h)
        assert prev <= cur
        prev = cur
    assert prev <= g.upstream(v, root)[0]


def test_unknown_node_error_is_uniform(stores):
    g, s = stores
    root = Principal.root()
    for st in (g, s):
        with pytest.raises(NodeNotFound) as e:
            st.upstream(10**9, root)
        assert str(e.value) == "version 1000000000 not found"
        assert st.path(sample_versions(g, 1)[0], 10**9, root) is None


def test_version_comparison_of_consecutive_versions(stores, wf):
    g, _ = stores
    root = Principal.root()
    by_asset: dict[int, list] = {}
    for e in wf.events:
        by_asset.setdefault(e["out"]["asset"], []).append(e["out"])
    n = 0
    for outs in by_asset.values():
        outs.sort(key=lambda o: o["seq"])
        for a, b in zip(outs, outs[1:]):
            only_a, only_b, shared = g.compare(a["id"], b["id"], root)
            assert only_a.isdisjoint(only_b)
            n += 1
        if n > 40:
            break

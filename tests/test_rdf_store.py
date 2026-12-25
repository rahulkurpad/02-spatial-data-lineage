import os
import random

import pytest

from spatial_lineage.generator import WorkflowConfig, generate_workflow, make_stream
from spatial_lineage.graph_store import GraphStore
from spatial_lineage.model import Principal
from spatial_lineage.rdf_store import BACKENDS, build_sparql_store

PRINCIPALS = {"root": Principal.root(), "L1": Principal(1, frozenset()), "c0": Principal(3, frozenset({0}))}


@pytest.fixture(scope="module")
def graph():
    cfg = WorkflowConfig(n_versions=500, depth=6, seed=3, p_miss=0.05, p_restricted=0.3)
    wf = generate_workflow(cfg)
    events = [e for _, e in make_stream(wf)]
    g = GraphStore()
    g.ingest_many(events)
    return g


@pytest.mark.parametrize("backend", BACKENDS)
@pytest.mark.parametrize("form", ["tuned", "naive"])
def test_sparql_matches_graph_store(graph, backend, form):
    st = build_sparql_store(graph, PRINCIPALS, backend, form)
    rng = random.Random(1)
    try:
        for name, p in PRINCIPALS.items():
            vis = [v for v in graph.version_ids() if graph._visible(v, p)]
            for v in rng.sample(vis, 15):
                assert st.upstream(name, v) == graph.upstream(v, p)
                assert st.downstream(name, v) == graph.downstream(v, p)
    finally:
        st.close()
    assert st.n_quads > 0


def test_flag_is_exercised(graph):
    p = Principal.root()
    assert any(graph.upstream(v, p)[1] for v in graph.version_ids())


def test_disk_store_is_removed(graph):
    st = build_sparql_store(graph, {"root": Principal.root()}, "oxigraph-disk")
    d = st.dir
    assert st.size_bytes() > 0
    st.close()
    assert not os.path.exists(d)

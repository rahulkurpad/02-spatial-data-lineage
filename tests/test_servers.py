"""Shared SPARQL text on embedded Oxigraph, and, when the pinned binaries are present, on the two local servers.

Server tests start a process bound to 127.0.0.1, assert that nothing else is listening, and remove the data directory.
They are skipped (with the reason) when scripts/fetch_servers.sh has not been run.
"""

import random

import pytest

from spatial_lineage import geo, servers
from spatial_lineage.bench import server_experiments as se
from spatial_lineage.eo import build_eo_workload, window_around
from spatial_lineage.graph_store import GraphStore
from spatial_lineage.model import Principal
from spatial_lineage.sql_store import SqlStore

P = se.PRINCIPALS


@pytest.fixture(scope="module")
def eo(tmp_path_factory):
    g = GraphStore()
    g.ingest_many(build_eo_workload().events)
    d = tmp_path_factory.mktemp("srv")
    nq = d / "data.nq"
    servers.write_nquads(g, P, nq)
    return g, nq, d


def _queries(g, n=4):
    rng = random.Random(3)
    return {pn: se.sample_queries(g, "eo", p, rng, n, True, 10.0) for pn, p in P.items()}


def _check(engine, g, queries):
    bad = []
    for pn, qs in queries.items():
        for kind, lst in qs.items():
            for a in lst:
                got = se.norm(kind, se.call(engine, kind, pn, a))
                if got != se.reference(g, kind, pn, a):
                    bad.append((pn, kind, a))
    return bad


def test_versions_sql_matches_graph(eo):
    g, _, _ = eo
    s = SqlStore()
    s.ingest_many(build_eo_workload().events)
    for p in P.values():
        for v in random.Random(1).sample(sorted(g.version_ids()), 200):
            if g._visible(v, p):
                assert g.versions(v, p) == s.versions(v, p)


def test_embedded_oxigraph_answers_shared_text(eo, tmp_path):
    g, nq, _ = eo
    emb = se.EmbeddedSparql(tmp_path / "ox")
    emb.bulk_load(nq)
    q = _queries(g)
    assert sum(len(v) for qs in q.values() for v in qs.values()) > 40
    assert _check(se.SparqlEngine(emb, False), g, q) == []
    emb.close()


def test_any_graph_query_exposes_hidden_versions(eo, tmp_path):
    """The endpoint enforces nothing: a client that names no graph reads every principal's view."""
    g, nq, _ = eo
    emb = se.EmbeddedSparql(tmp_path / "ox")
    emb.bulk_load(nq)
    p = P["L1"]
    vis = {n.id for n in g.nodes.values() if n.resolved and p.sees(n.level, n.comp)}
    hidden_up = [v for v in sorted(vis, reverse=True) if g.nodes[v].type == 0
                 and g.upstream(v, P["root"])[0] - g.upstream(v, p)[0]][:20]
    assert hidden_up
    for v in hidden_up:
        assert servers.ids_of(emb.select(servers.q_up_set("L1", v, any_graph=True))) - vis
        assert servers.ids_of(emb.select(servers.q_up_set("L1", v))) <= vis
    emb.close()


def test_insert_quads_is_one_update():
    u = servers.insert_quads(['<a> <b> <c> <g1> .', '<a> <b> "x y"^^<t> <g2> .', '<d> <b> <c> <g1> .'])
    assert u.count("GRAPH <g1>") == 1 and u.count("GRAPH <g2>") == 1 and u.startswith("INSERT DATA")


@pytest.mark.parametrize("kind", ["oxigraph", "fuseki"])
def test_server_loopback_and_answers(eo, kind, tmp_path):
    why = servers.available()[kind]
    if why:
        pytest.skip(why)
    g, nq, _ = eo
    s = servers.Server(kind, tmp_path / kind)
    try:
        s.bulk_load(nq)
        s.start()
        assert s.listen and all(a in servers.LOOPBACK for a in s.listen)
        q = _queries(g, 2)
        assert _check(se.SparqlEngine(s.client, kind == "fuseki"), g, q) == []
        if kind == "fuseki":
            assert _check(se.SparqlEngine(s.client, True, index=True), g,
                          {pn: {"window": qs["window"]} for pn, qs in q.items()}) == []
    finally:
        s.destroy()
    assert not (tmp_path / kind).exists()


def test_fuseki_spatial_index_misses_updates(eo, tmp_path):
    why = servers.available()["fuseki"]
    if why:
        pytest.skip(why)
    g, nq, _ = eo
    s = servers.Server("fuseki", tmp_path / "f")
    try:
        s.bulk_load(nq)
        s.start()
        ring = geo.window_ring(window_around(11.5, 48.1, 1.0, "EPSG:4326"), "EPSG:4326")
        sq = geo.window_ring(window_around(11.5, 48.1, 0.2, "EPSG:4326"), "EPSG:4326")
        gi = f"<{servers.view_graph_iri('L0')}>"
        new = 99_999_999
        s.client.update(servers.insert_quads([
            f"<{servers.EX}n{new}> <{servers.P_HASGEOM}> <{servers.EX}n{new}/geom> {gi} .",
            f'<{servers.EX}n{new}/geom> <{servers.P_ASWKT}> "{servers.wkt_polygon(sq)}"^^<{servers.WKT}> {gi} .']))
        assert new in servers.ids_of(s.client.select(servers.q_window_filter("L0", ring)))
        assert new not in servers.ids_of(s.client.select(servers.q_window_index("L0", ring)))
    finally:
        s.destroy()


def test_principals_distinct():
    assert len({(p.clearance, p.comps) for p in P.values()}) == len(P)
    assert P["root"] == Principal.root()

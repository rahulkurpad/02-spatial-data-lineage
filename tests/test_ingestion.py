import random

from conftest import small_cfg

from spatial_lineage.generator import generate_workflow, make_stream
from spatial_lineage.graph_store import GraphStore
from spatial_lineage.model import Principal
from spatial_lineage.sql_store import SqlStore

ROOT = Principal.root()


def ingest(events, **kw):
    g, s = GraphStore(**kw), SqlStore(**kw)
    g.ingest_many(events)
    s.ingest_many(events, 100)
    return g, s


def test_out_of_order_delivery_converges_to_same_graph():
    wf = generate_workflow(small_cfg(n_versions=800))
    ref_g, ref_s = ingest(wf.events)
    ev = list(wf.events)
    random.Random(0).shuffle(ev)
    g, s = ingest(ev)
    assert g.dump() == ref_g.dump() == s.dump() == ref_s.dump()
    assert g.stats()["unresolved"] == 0


def test_duplicate_delivery_is_idempotent_when_dedup_on():
    wf = generate_workflow(small_cfg(n_versions=800, p_dup=0.5, p_delay=0.5, seed=4))
    clean_g, _ = ingest(wf.events)
    g, s = ingest([e for _, e in make_stream(wf)])
    assert g.dump() == clean_g.dump() == s.dump()
    assert g.stats() == clean_g.stats() == s.stats()


def test_duplicates_inflate_edges_when_dedup_off_but_not_answers():
    wf = generate_workflow(small_cfg(n_versions=600, p_dup=0.5, seed=4))
    stream = [e for _, e in make_stream(wf)]
    on_g, on_s = ingest(stream)
    off_g, off_s = ingest(stream, dedup=False)
    assert off_g.stats()["edges"] > on_g.stats()["edges"]
    assert off_s.stats()["edges"] == off_g.stats()["edges"]
    assert off_g.dump() == on_g.dump()
    for v in random.Random(0).sample(sorted(on_g.version_ids()), 20):
        assert off_g.upstream(v, ROOT) == on_g.upstream(v, ROOT) == off_s.upstream(v, ROOT)


def test_missing_event_marks_dependents_incomplete():
    wf = generate_workflow(small_cfg(n_versions=800, seed=8))
    full, _ = ingest(wf.events)
    victim = next(e for e in wf.events if e["out"]["seq"] == 0 and e["in"]
                  and full.downstream(e["out"]["id"], ROOT))
    kept = [e for e in wf.events if e is not victim]
    g, s = ingest(kept)
    assert g.stats()["unresolved"] >= 1
    down = full.downstream(victim["out"]["id"], ROOT)
    flagged = {v for v in down if v in set(g.version_ids()) and g.upstream(v, ROOT)[1]}
    assert flagged
    for v in flagged:
        assert s.upstream(v, ROOT)[1] is True
    unaffected = [v for v in g.version_ids() if v not in down and v != victim["out"]["id"]]
    assert all(not g.upstream(v, ROOT)[1] for v in unaffected)


def test_late_event_repairs_lineage():
    wf = generate_workflow(small_cfg(n_versions=500, seed=9))
    g = GraphStore()
    used = {v[0] for e in wf.events for v in e["in"]}
    late = next(e for e in wf.events if e["out"]["id"] in used and not e["in"])
    g.ingest_many(e for e in wf.events if e is not late)
    before = {v: g.upstream(v, ROOT) for v in g.version_ids()}
    g.ingest(late)
    full, _ = ingest(wf.events)
    assert g.dump() == full.dump()
    assert any(before[v] != g.upstream(v, ROOT) for v in before)


def test_partial_events_are_silent_gaps():
    wf = generate_workflow(small_cfg(n_versions=800, p_partial=0.3, seed=2))
    g, _ = ingest([e for _, e in make_stream(wf)])
    full, _ = ingest(wf.events)
    silent = 0
    for v in g.version_ids():
        a, flag = g.upstream(v, ROOT)
        if a != full.upstream(v, ROOT)[0] and not flag:
            silent += 1
    assert silent > 0

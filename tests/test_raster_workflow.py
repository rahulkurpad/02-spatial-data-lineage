"""The executed raster workflow: reprocessing, determinism, provenance capture and evidence separation."""

import copy
from pathlib import Path

import pytest

from spatial_lineage import prov_export
from spatial_lineage import raster_workflow as rw
from spatial_lineage.graph_store import GraphStore
from spatial_lineage.model import NodeNotFound, Principal
from spatial_lineage.oracle import Oracle
from spatial_lineage.sql_store import SqlStore


@pytest.fixture(scope="module")
def scenario(tmp_path_factory):
    st = rw.run_scenario(tmp_path_factory.mktemp("wf"))
    yield st


def _digests(st, rid):
    return {p: st.entities[e].digest for p, e in rw.final_entities(st, rid).items()}


def test_inputs_match_manifest():
    import hashlib

    man = rw.load_manifest()
    assert len(man["files"]) == 12
    for name, info in man["files"].items():
        assert hashlib.sha256((rw.DATA / name).read_bytes()).hexdigest() == info["sha256"]


def test_reprocessing_executes_exactly_the_affected_steps(scenario):
    counts = {}
    for rid, _cfg, _ in rw.SCENARIO:
        xs = [e for e in scenario.executions if e.run == rid]
        counts[rid] = (sum(e.status == "executed" for e in xs), sum(e.status == "reused" for e in xs))
    assert counts["R1"] == (25, 0)
    assert counts["R2"] == (15, 10)
    assert counts["R3"] == (15, 10)
    assert counts["R4"] == (0, 25)  # negative control: no input change, nothing runs
    r2 = {e.step for e in scenario.executions if e.run == "R2" and e.status == "executed"}
    assert all("32UQU" not in s for s in r2)


def test_incremental_equals_scratch_and_is_deterministic(scenario, tmp_path):
    for rid, cfg, _ in rw.SCENARIO[:3]:
        a = rw.from_scratch(cfg, tmp_path / f"{rid}a")
        b = rw.from_scratch(cfg, tmp_path / f"{rid}b")
        assert _digests(a, "scratch") == _digests(b, "scratch") == _digests(scenario, rid)
        fa = {p: a.entities[e].file_sha256 for p, e in rw.final_entities(a, "scratch").items()}
        fb = {p: b.entities[e].file_sha256 for p, e in rw.final_entities(b, "scratch").items()}
        assert fa == fb


def test_tampered_input_is_refused(tmp_path):
    man = copy.deepcopy(rw.load_manifest())
    name = sorted(man["files"])[0]
    man["files"][name]["sha256"] = "0" * 64
    with pytest.raises(ValueError):
        rw.run(rw.Store(Path(tmp_path)), "x", rw.SCENARIO[0][1], man)


def test_observed_records_are_complete(scenario):
    ex = [e for e in scenario.executions if e.status == "executed"]
    assert len({e.exec_id for e in ex}) == len(ex)
    for e in ex:
        assert e.started <= e.ended and e.started.endswith("Z")
        assert set(e.software) >= {"python", "numpy", "rasterio", "gdal"}
        assert e.outputs and all(o in scenario.entities for o in e.outputs)
        assert all(i in scenario.entities for _r, i in e.inputs)


def test_evidence_classes_are_separate(scenario):
    ev = {r["evidence"] for r in scenario.relations}
    assert ev <= {rw.OBSERVED, rw.METADATA}
    for r in scenario.relations:
        if r["evidence"] == rw.METADATA:
            assert r["subject"].startswith(("file:", "item:")) and r["object"].startswith("item:")
    events, _ = rw.to_events(scenario)
    assert all(e["evidence"] == rw.OBSERVED for e in events)


def test_prov_document_validates_and_round_trips(scenario):
    doc = rw.prov_document(scenario)
    v = prov_export.validate_prov_json(doc)
    assert v["violations"] == []
    assert prov_export.prov_json_roundtrip(doc)["match"]
    meta = [r for r in doc["wasDerivedFrom"].values() if r["lin:evidence"] == rw.METADATA]
    assert meta and all("prov:activity" not in r for r in meta)


def test_naive_offset_changes_products(tmp_path, scenario):
    n = rw.from_scratch(rw.SCENARIO[2][1], tmp_path / "naive", naive_offset=True)
    stats = n.entities[rw.final_entities(n, "scratch")["stats"]].attrs["value"]
    assert stats["ndvi_mean"] > 1.0  # physically impossible, which is how the double offset shows
    good = scenario.entities[rw.final_entities(scenario, "R3")["stats"]].attrs["value"]
    assert 0.0 < good["ndvi_mean"] < 1.0


def test_observed_graph_queries_agree_with_oracle(scenario):
    events, _ = rw.to_events(scenario)
    g, s = GraphStore(), SqlStore()
    g.ingest_many(events)
    s.ingest_many(events)
    assert g.dump() == s.dump()
    assert g.a1_violations()[0] == 0
    for p in (Principal.root(), Principal(0, frozenset()), Principal(1, frozenset({0}))):
        orc = Oracle(g.dump(), p)
        for v in g.version_ids():
            try:
                a = g.upstream(v, p)
            except NodeNotFound:
                continue
            assert a == s.upstream(v, p) == orc.upstream(v)
            assert g.downstream(v, p) == s.downstream(v, p) == orc.downstream(v)

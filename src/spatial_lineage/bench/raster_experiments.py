"""The executed raster workflow (raster_workflow.py): observed provenance, reprocessing after input change,
determinism, PROV checks and lineage queries over the observed graph."""

from __future__ import annotations

import json
import sys
import tempfile
import time
from pathlib import Path

from .. import prov_export
from .. import raster_workflow as rw
from ..graph_store import GraphStore
from ..model import NodeNotFound, Principal
from ..oracle import Oracle, naive_upstream
from ..rdf_store import SparqlStore, view_triples
from ..sql_store import SqlStore
from .common import Rows

PRINCIPALS = {"root": Principal.root(), "L0": Principal(0, frozenset()), "L1": Principal(1, frozenset({0})),
              "L2": Principal(2, frozenset({0, 1}))}


def _log(msg: str) -> None:
    print(f"[{time.strftime('%H:%M:%S')}] {msg}", file=sys.stderr, flush=True)


def _digests(store: rw.Store, run_id: str) -> dict[str, str]:
    return {p: store.entities[e].digest for p, e in rw.final_entities(store, run_id).items()}


def exp_raster(P, out: Path) -> None:
    ex_rows = Rows(["run", "exec_id", "step", "op", "status", "started", "ended", "duration_ms", "cache_key",
                    "inputs", "outputs", "output_sha256", "file_sha256", "product", "version", "new_version",
                    "python", "numpy", "rasterio", "gdal"])
    rel_rows = Rows(["run", "relation", "subject", "object", "evidence", "note"])
    imp = Rows(["change", "description", "changed_inputs", "predicted_steps", "executed_steps", "reused_steps",
                "new_version_steps", "executed_unchanged", "predicted_not_executed", "executed_not_predicted",
                "engines_agree", "seconds"])
    chk = Rows(["group", "key", "value"])
    q_rows = Rows(["principal", "kind", "start", "size", "graph_sql", "graph_oracle", "graph_rdf", "none_hidden",
                   "out_diverges"])
    with tempfile.TemporaryDirectory(prefix="raster-") as td:
        t0 = time.perf_counter()
        store = rw.run_scenario(Path(td) / "wf")
        total = time.perf_counter() - t0
        man = rw.load_manifest()
        steps = {s["id"]: s for s in rw.plan(rw.SCENARIO[0][1])}
        vers = {v.entity: v for vs in store.versions.values() for v in vs}
        for ex in store.executions:
            st = steps[ex.step]
            o = ex.outputs[0]
            ent = store.entities[o]
            v = vers.get(o)
            ex_rows.add(run=ex.run, exec_id=ex.exec_id, step=ex.step, op=st["op"], status=ex.status,
                        started=ex.started, ended=ex.ended, duration_ms=ex.duration_ms, cache_key=ex.cache_key[:16],
                        inputs=";".join(e for _r, e in ex.inputs), outputs=";".join(ex.outputs),
                        output_sha256=ent.digest, file_sha256=ent.file_sha256 or "", product=st["product"],
                        version=v.n if v else "", new_version=int(bool(v and v.run == ex.run and ex.status == "executed")),
                        python=ex.software["python"], numpy=ex.software["numpy"], rasterio=ex.software["rasterio"],
                        gdal=ex.software["gdal"])
        for r in store.relations:
            rel_rows.add(**r)
        chk.add(group="run", key="scenario_seconds", value=round(total, 3))
        for rid, cfg, note in rw.SCENARIO:
            xs = [e for e in store.executions if e.run == rid]
            chk.add(group=f"run:{rid}", key="config", value=json.dumps(cfg, sort_keys=True))
            chk.add(group=f"run:{rid}", key="executed", value=sum(e.status == "executed" for e in xs))
            chk.add(group=f"run:{rid}", key="reused", value=sum(e.status == "reused" for e in xs))
            chk.add(group=f"run:{rid}", key="exec_ms", value=round(sum(e.duration_ms for e in xs if e.status == "executed"), 1))
            stats = store.entities[rw.final_entities(store, rid)["stats"]].attrs["value"]
            for k, v in stats.items():
                chk.add(group=f"run:{rid}", key=f"stats_{k}", value=v)
        chk.add(group="inputs", key="files", value=len(man["files"]))
        chk.add(group="inputs", key="bytes", value=sum(f["bytes"] for f in man["files"].values()))
        chk.add(group="inputs", key="items", value=len(man["items"]))
        chk.add(group="inputs", key="retrieved", value=man["retrieved"])
        chk.add(group="inputs", key="gdal_at_fetch", value=man["gdal"])
        chk.add(group="evidence", key="observed_relations", value=sum(r["evidence"] == rw.OBSERVED for r in store.relations))
        chk.add(group="evidence", key="metadata_relations", value=sum(r["evidence"] == rw.METADATA for r in store.relations))
        chk.add(group="evidence", key="synthetic_relations", value=sum(r["evidence"] == rw.SYNTHETIC for r in store.relations))
        chk.add(group="evidence", key="executions_observed", value=sum(e.status == "executed" for e in store.executions))
        chk.add(group="evidence", key="distinct_execution_ids",
                value=len({e.exec_id for e in store.executions if e.status == "executed"}))
        chk.add(group="versions", key="products", value=len(store.versions))
        chk.add(group="versions", key="product_versions", value=sum(len(v) for v in store.versions.values()))
        chk.add(group="versions", key="products_multi", value=sum(len(v) > 1 for v in store.versions.values()))

        # ---------------------------------------------------- determinism and incremental-equals-scratch
        for rid, cfg, _ in rw.SCENARIO[:3]:
            a = rw.from_scratch(cfg, Path(td) / f"scratch-{rid}-a")
            b = rw.from_scratch(cfg, Path(td) / f"scratch-{rid}-b")
            da, db = _digests(a, "scratch"), _digests(b, "scratch")
            fa = {p: a.entities[e].file_sha256 for p, e in rw.final_entities(a, "scratch").items()}
            fb = {p: b.entities[e].file_sha256 for p, e in rw.final_entities(b, "scratch").items()}
            chk.add(group=f"determinism:{rid}", key="products", value=len(da))
            chk.add(group=f"determinism:{rid}", key="pixel_digests_equal", value=int(da == db))
            chk.add(group=f"determinism:{rid}", key="file_digests_equal", value=int(fa == fb))
            chk.add(group=f"determinism:{rid}", key="incremental_equals_scratch", value=int(_digests(store, rid) == da))
        naive = rw.from_scratch(rw.SCENARIO[2][1], Path(td) / "naive", naive_offset=True)
        nst = naive.entities[rw.final_entities(naive, "scratch")["stats"]].attrs["value"]
        chk.add(group="offset", key="naive_ndvi_mean", value=nst["ndvi_mean"])
        chk.add(group="offset", key="naive_veg_fraction", value=nst["veg_fraction"])
        chk.add(group="offset", key="naive_products_differing",
                value=sum(1 for p, d in _digests(naive, "scratch").items() if _digests(store, "R3")[p] != d))

        # ---------------------------------------------------- PROV-JSON of the observed runs
        doc = rw.prov_document(store)
        (out / "raster_prov.json").write_text(json.dumps(doc, indent=1, sort_keys=True) + "\n")
        val = prov_export.validate_prov_json(doc)
        rt = prov_export.prov_json_roundtrip(doc)
        chk.add(group="prov", key="checks", value=len(val["checked"]))
        chk.add(group="prov", key="instances", value=sum(val["checked"].values()))
        chk.add(group="prov", key="violations", value=len(val["violations"]))
        chk.add(group="prov", key="roundtrip_match", value=int(rt["match"]))
        for k in ("entity", "activity", "used", "wasGeneratedBy", "wasDerivedFrom"):
            chk.add(group="prov", key=f"n_{k}", value=len(doc.get(k, {})))

        # ---------------------------------------------------- impact prediction against observed reprocessing
        for i in range(1, len(rw.SCENARIO)):
            prev, (rid, cfg, note) = rw.SCENARIO[i - 1][0], rw.SCENARIO[i]
            ev, ids = rw.to_events(store, runs=[r for r, _, _ in rw.SCENARIO[:i]])
            g = GraphStore()
            g.ingest_many(ev)
            s = SqlStore()
            s.ingest_many(ev)
            used_prev = {e for x in store.executions if x.run == prev for r_, e in x.inputs if r_ == "file"}
            used_now = {e for x in store.executions if x.run == rid for r_, e in x.inputs if r_ == "file"}
            changed = sorted(used_prev - used_now)
            # an output of the previous run is affected when it lies downstream of a changed input file
            inv = {v: k for k, v in ids.items()}
            prev_out = {x.outputs[0]: x.step for x in store.executions if x.run == prev}
            t = time.perf_counter()
            pred_g, pred_s, pred_o = set(), set(), set()
            orc = Oracle(g.dump(), PRINCIPALS["root"])
            for f in changed:
                pred_g |= g.downstream(ids[f], PRINCIPALS["root"])
                pred_s |= s.downstream(ids[f], PRINCIPALS["root"])
                pred_o |= orc.downstream(ids[f])
            secs = time.perf_counter() - t
            steps_pred = {prev_out[inv[n]] for n in pred_g if inv.get(n) in prev_out}
            xs = [x for x in store.executions if x.run == rid]
            executed = {x.step for x in xs if x.status == "executed"}
            newv = {x.step for x in xs if x.status == "executed" and vers.get(x.outputs[0])
                    and vers[x.outputs[0]].run == rid}
            imp.add(change=rid, description=note, changed_inputs=len(changed), predicted_steps=len(steps_pred),
                    executed_steps=len(executed), reused_steps=len(xs) - len(executed), new_version_steps=len(newv),
                    executed_unchanged=len(executed - newv), predicted_not_executed=len(steps_pred - executed),
                    executed_not_predicted=len(executed - steps_pred), engines_agree=int(pred_g == pred_s == pred_o),
                    seconds=round(secs, 5))
            s.db.close()

        # ---------------------------------------------------- lineage queries and leakage on the observed graph
        ev, ids = rw.to_events(store)
        g = GraphStore()
        g.ingest_many(ev)
        s = SqlStore()
        s.ingest_many(ev)
        dump = g.dump()
        rdf = SparqlStore("oxigraph-mem")
        for pn, p in PRINCIPALS.items():
            rdf.load_view(pn, view_triples(g.visible_view(p)))
        chk.add(group="graph", key="nodes", value=g.stats()["nodes"])
        chk.add(group="graph", key="edges", value=g.stats()["edges"])
        chk.add(group="graph", key="versions", value=len(g.version_ids()))
        chk.add(group="graph", key="a1_violations", value=g.a1_violations()[0])
        agree_all = True
        for pn, p in PRINCIPALS.items():
            orc = Oracle(dump, p)
            for v in sorted(g.version_ids()):
                for kind in ("upstream", "downstream"):
                    try:
                        if kind == "upstream":
                            a, b, c = g.upstream(v, p), s.upstream(v, p), orc.upstream(v)
                            d = rdf.upstream(pn, v)
                            size = len(a[0])
                            nh = len(naive_upstream(g, v, p, "none") - orc.vis)
                            od = int(naive_upstream(g, v, p, "output") != a[0])
                        else:
                            a, b, c = g.downstream(v, p), s.downstream(v, p), orc.downstream(v)
                            d = rdf.downstream(pn, v)
                            size, nh, od = len(a), "", ""
                    except NodeNotFound:
                        continue
                    ok = (a == b, a == c, a == d)
                    agree_all &= all(ok)
                    q_rows.add(principal=pn, kind=kind, start=v, size=size, graph_sql=int(ok[0]),
                               graph_oracle=int(ok[1]), graph_rdf=int(ok[2]), none_hidden=nh, out_diverges=od)
        chk.add(group="graph", key="queries_all_agree", value=int(agree_all))
        rdf.close()
        s.db.close()
        for x in (store,):
            rw.cleanup(x)
    ex_rows.write(out / "raster_executions.csv")
    rel_rows.write(out / "raster_relations.csv")
    imp.write(out / "raster_impact.csv")
    chk.write(out / "raster_checks.csv")
    q_rows.write(out / "raster_queries.csv")
    _log("raster: observed workflow done")

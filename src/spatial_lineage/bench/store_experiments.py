"""Comparison of the graph store and SQLite with embedded RDF stores queried by SPARQL property paths.

Seven engines answer the same upstream (result set and incomplete flag) and downstream queries for two principals:

graph          Python BFS with a label check at every step (memory only)
graph_view     the same BFS over a materialized per-principal view, no label check (memory only)
sql_memory     SQLite recursive CTE with the label predicate in the recursion (memory only)
sql_file       the same on a file-backed SQLite database (durable; reads from the page cache)
rdflib         SPARQL property path over a per-principal named graph, rdflib (Python, memory only)
oxigraph_mem   the same query, Oxigraph in memory (Rust)
oxigraph_disk  the same query, Oxigraph on RocksDB in a local directory (durable; flushed before querying)

The SPARQL engines use the tuned formulation (rdf_store). The naive formulation, with the class test inside the path
pattern, is measured on Oxigraph in memory for the first NAIVE_QUERIES queries of each principal and kind, one
repetition each, as engine ``oxigraph_mem_naive``; its answers are compared like the others.

Load costs (ingest, view materialization, RDF loading, flush) are recorded separately from query latency. No engine
listens on a network port.
"""

from __future__ import annotations

import random
import tempfile
import time
from pathlib import Path

from ..eo import build_eo_workload
from ..graph_store import GraphStore
from ..model import Principal
from ..rdf_store import BACKENDS, SparqlStore, view_triples
from ..sql_store import SqlStore
from .common import Rows, measure

PRINCIPALS = {"root": Principal.root(), "L1": Principal(1, frozenset())}
UNLABELLED = Principal.unlabelled()
NAIVE_QUERIES = 3


def _log(msg: str) -> None:
    import sys

    print(f"[{time.strftime('%H:%M:%S')}] {msg}", file=sys.stderr, flush=True)


def _sec(t0: float) -> float:
    return round(time.perf_counter() - t0, 4)


def compare_stores(dataset: str, seed: int, events: list[dict], n_q: int, reps: int, rng: random.Random,
                   lat: Rows, load: Rows, td: str) -> None:
    t = time.perf_counter()
    g = GraphStore()
    g.ingest_many(events)
    load.add(dataset=dataset, seed=seed, engine="graph", stage="ingest", seconds=_sec(t), bytes="")
    t = time.perf_counter()
    sm = SqlStore()
    sm.ingest_many(events, 1000)
    load.add(dataset=dataset, seed=seed, engine="sql_memory", stage="ingest", seconds=_sec(t), bytes=sm.size_bytes())
    t = time.perf_counter()
    sf = SqlStore(str(Path(td) / f"{dataset}-{seed}.db"))
    sf.ingest_many(events, 1000)
    sf.db.commit()
    load.add(dataset=dataset, seed=seed, engine="sql_file", stage="ingest+commit", seconds=_sec(t), bytes=sf.size_bytes())

    views, triples = {}, {}
    for name, p in PRINCIPALS.items():
        t = time.perf_counter()
        views[name] = g.visible_view(p)
        load.add(dataset=dataset, seed=seed, engine="graph_view", stage=f"materialize:{name}", seconds=_sec(t), bytes="")
        t = time.perf_counter()
        triples[name] = view_triples(views[name])
        load.add(dataset=dataset, seed=seed, engine="rdf", stage=f"triples:{name}", seconds=_sec(t),
                 bytes=len(triples[name]))
    rdf: dict[str, SparqlStore] = {}
    for b in BACKENDS:
        t = time.perf_counter()
        st = SparqlStore(b)
        for name in PRINCIPALS:
            st.load_view(name, triples[name])
        st.flush()
        key = b.replace("-", "_")
        load.add(dataset=dataset, seed=seed, engine=key, stage="load" + ("+flush" if b == "oxigraph-disk" else ""),
                 seconds=_sec(t), bytes=st.size_bytes() if st.size_bytes() is not None else "")
        rdf[key] = st
    naive = SparqlStore("oxigraph-mem", "naive")
    for name in PRINCIPALS:
        naive.load_view(name, triples[name])

    for pname, p in PRINCIPALS.items():
        cand = [v for v in g.version_ids() if g._visible(v, p)]
        derived = [v for v in cand if g.out.get(v)]
        consumed = [v for v in cand if g.inc.get(v)]
        view = views[pname]
        for kind, pool in (("upstream", derived), ("downstream", consumed)):
            for qi, v in enumerate(rng.sample(pool, min(n_q, len(pool)))):
                if kind == "upstream":
                    fns = {"graph": lambda v=v: g.upstream(v, p), "graph_view": lambda v=v: view.upstream(v, UNLABELLED),
                           "sql_memory": lambda v=v: sm.upstream(v, p), "sql_file": lambda v=v: sf.upstream(v, p)}
                    fns.update({k: (lambda v=v, st=st: st.upstream(pname, v)) for k, st in rdf.items()})
                    size = lambda r: len(r[0])  # noqa: E731
                else:
                    fns = {"graph": lambda v=v: g.downstream(v, p),
                           "graph_view": lambda v=v: view.downstream(v, UNLABELLED),
                           "sql_memory": lambda v=v: sm.downstream(v, p), "sql_file": lambda v=v: sf.downstream(v, p)}
                    fns.update({k: (lambda v=v, st=st: st.downstream(pname, v)) for k, st in rdf.items()})
                    size = len
                lats, mins, res = measure(fns, rng, reps)
                if qi < NAIVE_QUERIES:
                    nf = naive.upstream if kind == "upstream" else naive.downstream
                    nl, nm_, nr = measure({"oxigraph_mem_naive": lambda v=v, nf=nf: nf(pname, v)}, rng, 1)
                    fns["oxigraph_mem_naive"] = None
                    lats.update(nl)
                    mins.update(nm_)
                    res.update(nr)
                ref = res["graph"]
                for name in fns:
                    lat.add(dataset=dataset, seed=seed, principal=pname, kind=kind, qi=qi, engine=name,
                            lat_us=round(lats[name], 3), lat_min_us=round(mins[name], 3), size=size(res[name]),
                            agree=int(res[name] == ref))
    for st in rdf.values():
        st.close()
    sf.db.close()
    sm.db.close()


def exp_stores(P, out: Path) -> None:
    from ..generator import generate_workflow
    from .experiments import base_for, cfg_with

    lat = Rows(["dataset", "seed", "principal", "kind", "qi", "engine", "lat_us", "lat_min_us", "size", "agree"])
    load = Rows(["dataset", "seed", "engine", "stage", "seconds", "bytes"])
    with tempfile.TemporaryDirectory() as td:
        for seed in range(P["ingest_seeds"]):
            wf = generate_workflow(cfg_with(base_for(P), seed=seed))
            compare_stores("synthetic", seed, wf.events, P["store_queries"], P["reps"], random.Random(500 + seed),
                           lat, load, td)
            _log(f"stores: synthetic seed {seed} done")
        compare_stores("eo_bavaria_2024", 0, build_eo_workload().events, P["store_queries"], P["reps"],
                       random.Random(900), lat, load, td)
        _log("stores: catalogue workload done")
    lat.write(out / "stores.csv")
    load.write(out / "stores_load.csv")

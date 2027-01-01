"""Embedded stores against local SPARQL servers on equivalent data, queries and cache protocol.

Engines
  graph         in-process graph store, label check at every step (memory)
  sql_file      SQLite on a file, label predicate in the recursive CTE, R*Tree for windows; one connection per thread
  ox_embedded   Oxigraph 0.5.14 embedded through pyoxigraph, on disk, loaded from the shared N-Quads file
  ox_server     Oxigraph 0.5.14 server process, loaded from the same file with its bulk loader
  fuseki        Apache Jena GeoSPARQL Fuseki 5.6.0 (TDB2), loaded from the same file with tdb2.tdbloader
  fuseki_index  the same server, spatial window answered by the GeoSPARQL property function (spatial index)

The three SPARQL engines receive the same query text over per-principal named graphs. graph and sql_file enforce
labels per step; per-principal views were shown equal to that in the stores experiment, and every answer here is
compared with the graph store and, for upstream and downstream, with the independent oracle.

Cache protocol (the same for every durable engine)
  first   the first query of each kind after (re)opening: a server process is restarted on its existing data
          directory, an embedded store is reopened from its directory, SQLite gets a new connection. The operating
          system page cache is NOT controlled (no privileges to drop it), so this is not a cold-cache measurement.
          The in-memory graph store has no open step and has no first-phase rows.
  warm    after three warm-up queries of every kind, median of the timed repetitions, engines in shuffled order.

Spatial semantics. Windows are longitude/latitude rectangles densified to polygons. graph and sql_file test footprint
polygons exactly (geo.footprint_hit); Fuseki evaluates geof:sfIntersects (JTS) in the server; Oxigraph has no
GeoSPARQL functions, so its spatial answers are refined in the client from the WKT it returns. Disagreements are
adjudicated with shapely.
"""

from __future__ import annotations

import random
import shutil
import statistics
import sys
import tempfile
import threading
import time
import tracemalloc
from pathlib import Path

from .. import geo, servers
from ..eo import build_eo_workload, window_around
from ..graph_store import GraphStore
from ..model import NodeNotFound, Principal
from ..oracle import Oracle
from ..rdf_store import C_VERSION, EX, P_USED, P_WGB, RDF_TYPE, view_graph_iri
from ..sql_store import SqlStore
from .common import Rows, measure

PRINCIPALS = {"root": Principal.root(), "L0": Principal(0, frozenset()), "L1": Principal(1, frozenset({0})),
              "L2": Principal(2, frozenset({0, 1}))}
KINDS = ("upstream", "downstream", "versions", "stale", "spatial", "window")
SPATIAL_KINDS = ("spatial", "window")


def _log(msg: str) -> None:
    print(f"[{time.strftime('%H:%M:%S')}] {msg}", file=sys.stderr, flush=True)


# ------------------------------------------------------------------------------------------------ engines
class EmbeddedSparql:
    """pyoxigraph on disk with the SparqlHttp interface."""

    def __init__(self, path: Path):
        import pyoxigraph as ox

        self.ox = ox
        self.path = path
        self.store = ox.Store(str(path))

    def bulk_load(self, nq: Path) -> None:
        self.store.bulk_load(path=str(nq), format=self.ox.RdfFormat.N_QUADS)
        self.store.flush()

    def reopen(self) -> None:
        del self.store
        self.store = self.ox.Store(str(self.path))

    def select(self, q: str) -> list[dict]:
        res = self.store.query(q)
        names = [v.value for v in res.variables]
        out = []
        for sol in res:
            out.append({n: {"value": sol[n].value} for n in names if sol[n] is not None})
        return out

    def ask(self, q: str) -> bool:
        return bool(self.store.query(q))

    def update(self, u: str) -> None:
        self.store.update(u)

    def close(self) -> None:
        del self.store


class SparqlEngine:
    def __init__(self, client, geosparql: bool, index: bool = False):
        self.c, self.geosparql, self.index = client, geosparql, index

    def upstream(self, pn, v):
        return servers.ids_of(self.c.select(servers.q_up_set(pn, v))), self.c.ask(servers.q_up_flag(pn, v))

    def downstream(self, pn, v):
        return servers.ids_of(self.c.select(servers.q_down(pn, v)))

    def versions(self, pn, v):
        return servers.ids_of(self.c.select(servers.q_versions(pn, v)))

    def stale(self, pn, old, new):
        return servers.ids_of(self.c.select(servers.q_stale(pn, old, new)))

    def spatial(self, pn, v, ring):
        if self.geosparql:
            return servers.ids_of(self.c.select(servers.q_spatial_geosparql(pn, v, ring)))
        return _refine(self.c.select(servers.q_up_geoms(pn, v)), ring)

    def window(self, pn, ring):
        if self.geosparql:
            q = servers.q_window_index(pn, ring) if self.index else servers.q_window_filter(pn, ring)
            return servers.ids_of(self.c.select(q))
        return _refine(self.c.select(servers.q_all_geoms(pn)), ring)


def _refine(rows, ring) -> set[int]:
    wbox = geo.ring_bbox(ring)
    out = set()
    for r in rows:
        fp = servers.parse_wkt(r["w"]["value"])
        xs, ys = [p[0] for p in fp], [p[1] for p in fp]
        if geo.footprint_hit((min(xs), min(ys), max(xs), max(ys)), tuple(fp), ring, wbox):
            out.update(servers.ids_of([r]))
    return out


class NativeEngine:
    """graph store or SQLite with per-step labels; pn is resolved to the principal."""

    def __init__(self, store, kind: str):
        self.s, self.kind = store, kind

    def upstream(self, pn, v):
        return self.s.upstream(v, PRINCIPALS[pn])

    def downstream(self, pn, v):
        return self.s.downstream(v, PRINCIPALS[pn])

    def versions(self, pn, v):
        return self.s.versions(v, PRINCIPALS[pn])

    def stale(self, pn, old, new):
        p = PRINCIPALS[pn]
        return self.s.downstream(old, p) - self.s.downstream(new, p)

    def spatial(self, pn, v, ring):
        return self.s.spatial_upstream(v, geo.ring_bbox(ring), PRINCIPALS[pn], crs="EPSG:4326")

    def window(self, pn, ring):
        p = PRINCIPALS[pn]
        wbox = geo.ring_bbox(ring)
        if self.kind == "graph":
            return {n.id for n in self.s.nodes.values() if n.type == 0 and self.s._visible(n.id, p)
                    and servers.footprint(n) and geo.footprint_hit(n.bbox, n.geom, ring, wbox)}
        import json

        cc = SqlStore._comp_clause(p)
        rows = self.s.db.execute(
            "SELECT n.id, n.minx, n.miny, n.maxx, n.maxy, n.geom, n.level, n.comp FROM nodes_rt r "
            "JOIN nodes n ON n.id=r.id WHERE r.maxx>=? AND r.minx<=? AND r.maxy>=? AND r.miny<=? AND n.type=0 "
            f"AND n.resolved=1 AND n.level<=?{cc}", (wbox[0], wbox[2], wbox[1], wbox[3], p.clearance))
        out = set()
        for i, a, b, c, d, gj, _l, _c in rows:
            gm = tuple(tuple(q) for q in json.loads(gj)) if gj else None
            if (c > a and d > b) or gm:
                if geo.footprint_hit((a, b, c, d), gm, ring, wbox):
                    out.add(i)
        return out


def call(engine, kind: str, pn: str, args: tuple):
    return getattr(engine, kind)(pn, *args)


def norm(kind: str, res):
    if kind == "upstream":
        return (frozenset(res[0]), bool(res[1]))
    return frozenset(res)


def size_of(kind, res) -> int:
    return len(res[0]) if kind == "upstream" else len(res)


def ids_in(kind, res) -> set[int]:
    return set(res[0]) if kind == "upstream" else set(res)


# ------------------------------------------------------------------------------------------------ workload
def _windows_for(g: GraphStore, rng: random.Random, v: int, p: Principal, half_km: float):
    """A window centred inside the footprint of a random visible ancestor of v (so that answers are not empty)."""
    anc = [a for a in g.upstream(v, p)[0] if servers.footprint(g.nodes[a])]
    if not anc:
        return None
    fp = servers.footprint(g.nodes[rng.choice(anc)])
    lon = sum(x for x, _ in fp[:-1]) / (len(fp) - 1)
    lat = sum(y for _, y in fp[:-1]) / (len(fp) - 1)
    return geo.window_ring(window_around(lon, lat, half_km, "EPSG:4326"), "EPSG:4326")


def _nonempty(rng: random.Random, pool: list[int], ok, n: int) -> list[int]:
    """Up to n members of pool (in random order) for which ok holds."""
    pool = list(pool)
    rng.shuffle(pool)
    out = []
    for v in pool:
        if ok(v):
            out.append(v)
            if len(out) >= n:
                break
    return out


def sample_queries(g: GraphStore, name: str, p: Principal, rng: random.Random, n: int, spatial: bool,
                   half_km: float) -> dict[str, list[tuple]]:
    vis = sorted(v for v in g.version_ids() if g._visible(v, p))
    derived = _nonempty(rng, [v for v in vis if g.out.get(v)], lambda v: bool(g.upstream(v, p)[0]), 3 * n)
    consumed = _nonempty(rng, [v for v in vis if g.inc.get(v)], lambda v: bool(g.downstream(v, p)), 3 * n)
    multi = _nonempty(rng, [v for v in vis if any(e.etype == 6 for e in g.out.get(v, ()))
                            or any(e.etype == 6 for e in g.inc.get(v, ()))], lambda v: len(g.versions(v, p)) > 1, 3 * n)
    pairs = []
    for a in vis:
        for e in g.out.get(a, ()):
            if e.etype == 6 and g._visible(e.dst, p) and e.dst in g.versions(a, p) and g.downstream(e.dst, p):
                pairs.append((e.dst, a))  # (old, new)
    q: dict[str, list[tuple]] = {k: [] for k in KINDS}
    pick = lambda pool: rng.sample(pool, min(n, len(pool)))  # noqa: E731
    q["upstream"] = [(v,) for v in pick(derived)]
    q["downstream"] = [(v,) for v in pick(consumed)]
    q["versions"] = [(v,) for v in pick(multi or vis)]
    q["stale"] = [pr for pr in pick(pairs)]
    if spatial:
        for v in pick(derived):
            ring = _windows_for(g, rng, v, p, half_km)
            if ring:
                ring = tuple(ring)
                q["spatial"].append((v, ring))
                q["window"].append((ring,))
    return q


def reference(g: GraphStore, kind: str, pn: str, args: tuple):
    return norm(kind, call(NativeEngine(g, "graph"), kind, pn, args))


def shapely_ids(g: GraphStore, cand: set[int], ring) -> set[int]:
    from shapely.geometry import Polygon

    w = Polygon(ring)
    return {i for i in cand if Polygon(servers.footprint(g.nodes[i])).intersects(w)}


# ------------------------------------------------------------------------------------------------ one dataset
class Bench:
    def __init__(self, P, out_rows: dict[str, Rows], td: Path):
        self.P, self.rows, self.td = P, out_rows, td
        self.avail = servers.available()

    def run_dataset(self, dataset: str, seed: int, events: list[dict], spatial: bool, half_km: float = 10.0,
                    concurrency: bool = False, readwrite: bool = False, ingest: bool = False):
        P, R = self.P, self.rows
        g = GraphStore()
        g.ingest_many(events)
        dump = g.dump()
        oracles = {pn: Oracle(dump, p) for pn, p in PRINCIPALS.items()}
        ddir = self.td / f"{dataset}-{seed}"
        ddir.mkdir()
        nq = ddir / "data.nq"
        t = time.perf_counter()
        counts = servers.write_nquads(g, PRINCIPALS, nq, geometry=spatial)
        R["load"].add(dataset=dataset, seed=seed, engine="nquads", stage="write", seconds=round(time.perf_counter() - t, 4),
                      peak_rss_kb="", rss_kb="", bytes_apparent=nq.stat().st_size, bytes_allocated="",
                      quads=sum(counts.values()))
        # graph store memory (Python heap) for the same events
        tracemalloc.start()
        gm = GraphStore()
        gm.ingest_many(events)
        cur, _peak = tracemalloc.get_traced_memory()
        tracemalloc.stop()
        del gm
        R["load"].add(dataset=dataset, seed=seed, engine="graph", stage="python_heap", seconds="", peak_rss_kb="",
                      rss_kb="", bytes_apparent=cur, bytes_allocated="", quads="")
        t = time.perf_counter()
        sqlp = ddir / "lineage.db"
        sf = SqlStore(str(sqlp))
        sf.ingest_many(events, 1000)
        sf.db.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        R["load"].add(dataset=dataset, seed=seed, engine="sql_file", stage="ingest+commit",
                      seconds=round(time.perf_counter() - t, 4), peak_rss_kb="", rss_kb="",
                      bytes_apparent=servers.dir_bytes(ddir)[0] - nq.stat().st_size, bytes_allocated="", quads="")
        t = time.perf_counter()
        emb = EmbeddedSparql(ddir / "oxemb")
        emb.bulk_load(nq)
        R["load"].add(dataset=dataset, seed=seed, engine="ox_embedded", stage="bulk_load",
                      seconds=round(time.perf_counter() - t, 4), peak_rss_kb="", rss_kb="",
                      bytes_apparent=servers.dir_bytes(ddir / "oxemb")[0],
                      bytes_allocated=servers.dir_bytes(ddir / "oxemb")[1], quads=sum(counts.values()))
        srv: dict[str, servers.Server] = {}
        for kind in ("oxigraph", "fuseki"):
            if self.avail[kind]:
                continue
            s = servers.Server(kind, ddir / kind)
            secs, peak = s.bulk_load(nq)
            ready = s.start()
            app, alloc = s.disk()
            name = "ox_server" if kind == "oxigraph" else "fuseki"
            R["load"].add(dataset=dataset, seed=seed, engine=name, stage="bulk_load", seconds=round(secs, 4),
                          peak_rss_kb=peak, rss_kb="", bytes_apparent=app, bytes_allocated=alloc,
                          quads=sum(counts.values()))
            R["load"].add(dataset=dataset, seed=seed, engine=name, stage="start", seconds=round(ready, 4),
                          peak_rss_kb="", rss_kb=s.rss_kb(), bytes_apparent="", bytes_allocated="", quads="")
            R["env"].add(dataset=dataset, seed=seed, engine=name, key="listen", value=" ".join(s.listen))
            srv[kind] = s

        def engines() -> dict:
            e = {"graph": NativeEngine(g, "graph"), "sql_file": NativeEngine(sf, "sql"),
                 "ox_embedded": SparqlEngine(emb, False)}
            if "oxigraph" in srv:
                e["ox_server"] = SparqlEngine(srv["oxigraph"].client, False)
            if "fuseki" in srv:
                e["fuseki"] = SparqlEngine(srv["fuseki"].client, True)
                if spatial:
                    e["fuseki_index"] = SparqlEngine(srv["fuseki"].client, True, index=True)
            return e

        rng = random.Random(7000 + seed)
        queries = {pn: sample_queries(g, dataset, p, rng, P["server_queries"], spatial, half_km)
                   for pn, p in PRINCIPALS.items()}
        refs = {(pn, k, a): reference(g, k, pn, a) for pn, qs in queries.items() for k, lst in qs.items() for a in lst}

        # --------------------------------------------------- first query after (re)open, rotating the first kind
        kinds_present = [k for k in KINDS if any(queries[pn][k] for pn in PRINCIPALS)]
        for r in range(P["server_restarts"]):
            for s in srv.values():
                s.stop()
                s.start()
            emb.reopen()
            sf.db.close()
            sf = SqlStore.open_existing(str(sqlp))
            order = kinds_present[r % len(kinds_present):] + kinds_present[:r % len(kinds_present)]
            for name, eng in engines().items():
                if name == "graph":
                    continue
                for pos, kind in enumerate(order):
                    if name == "fuseki_index" and kind != "window":
                        continue
                    pn = "L1"
                    lst = queries[pn][kind] or queries["root"][kind]
                    pn = pn if queries[pn][kind] else "root"
                    if not lst:
                        continue
                    a = lst[r % len(lst)]
                    t0 = time.perf_counter_ns()
                    res = norm(kind, call(eng, kind, pn, a))
                    dt = (time.perf_counter_ns() - t0) / 1000.0
                    R["lat"].add(dataset=dataset, seed=seed, principal=pn, kind=kind, qi=r % len(lst), engine=name,
                                 phase="first", order=pos, restart=r, lat_us=round(dt, 1), lat_min_us=round(dt, 1),
                                 size=size_of(kind, res), agree=int(res == refs[(pn, kind, a)]), oracle_ok="",
                                 leak=0, shapely_sides="")
            for s in srv.values():
                R["load"].add(dataset=dataset, seed=seed, engine="ox_server" if s.kind == "oxigraph" else "fuseki",
                              stage=f"after_first:{r}", seconds="", peak_rss_kb="", rss_kb=s.rss_kb(),
                              bytes_apparent="", bytes_allocated="", quads="")

        # --------------------------------------------------- warm latency and correctness
        E = engines()
        for pn in PRINCIPALS:
            for kind in KINDS:
                for a in queries[pn][kind][:3]:
                    for name, eng in E.items():
                        if name != "fuseki_index" or kind == "window":
                            call(eng, kind, pn, a)
        for pn, p in PRINCIPALS.items():
            orc = oracles[pn]
            for kind in KINDS:
                for qi, a in enumerate(queries[pn][kind]):
                    fns = {name: (lambda eng=eng, kind=kind, a=a: call(eng, kind, pn, a)) for name, eng in E.items()
                           if name != "fuseki_index" or kind == "window"}
                    lats, mins, res = measure(fns, rng, P["server_reps"])
                    ref = refs[(pn, kind, a)]
                    oref = None
                    if kind == "upstream":
                        oref = (frozenset(orc.upstream(a[0])[0]), bool(orc.upstream(a[0])[1]))
                    elif kind == "downstream":
                        oref = frozenset(orc.downstream(a[0]))
                    for name in fns:
                        rr = norm(kind, res[name])
                        leak = len(ids_in(kind, res[name]) - orc.vis)
                        sides = ""
                        if kind in SPATIAL_KINDS and rr != ref:
                            cand = ids_in(kind, res[name]) | set(ref)
                            truth = shapely_ids(g, cand, a[-1])
                            if kind == "spatial":
                                truth &= set(g.upstream(a[0], p)[0])
                            sides = "engine" if set(rr) == truth else ("reference" if set(ref) == truth else "neither")
                        R["lat"].add(dataset=dataset, seed=seed, principal=pn, kind=kind, qi=qi, engine=name,
                                     phase="warm", order="", restart="", lat_us=round(lats[name], 1),
                                     lat_min_us=round(mins[name], 1), size=size_of(kind, res[name]),
                                     agree=int(rr == ref), oracle_ok="" if oref is None else int(rr == oref),
                                     leak=leak, shapely_sides=sides)
        for s in srv.values():
            app, alloc = s.disk()
            R["load"].add(dataset=dataset, seed=seed, engine="ox_server" if s.kind == "oxigraph" else "fuseki",
                          stage="after_queries", seconds="", peak_rss_kb="", rss_kb=s.rss_kb(), bytes_apparent=app,
                          bytes_allocated=alloc, quads="")

        # --------------------------------------------------- endpoint exposure and index isolation
        self.leakage(dataset, seed, g, oracles, queries, srv, emb, spatial)

        if concurrency:
            self.spacing(dataset, seed, E, queries)
            self.concurrency(dataset, seed, g, oracles, queries, sqlp, emb, srv)
        if readwrite:
            self.readwrite(dataset, seed, g, events, sqlp, emb, srv)
        if spatial and "fuseki" in srv:
            self.index_staleness(dataset, seed, g, srv["fuseki"], emb, srv.get("oxigraph"))
        if ingest:
            self.ingest(dataset, seed, events, srv, ddir)
        R["env"].add(dataset=dataset, seed=seed, engine="servers", key="transient_retries",
                     value=servers.SparqlHttp.transient_retries)
        for s in srv.values():
            s.destroy()
        emb.close()
        sf.db.close()
        shutil.rmtree(ddir, ignore_errors=True)

    # ---------------------------------------------------------------------------------------------- leakage
    def leakage(self, dataset, seed, g, oracles, queries, srv, emb, spatial):
        R = self.rows["leak"]
        clients = {"ox_embedded": emb, **{("ox_server" if k == "oxigraph" else "fuseki"): s.client
                                          for k, s in srv.items()}}
        for name, c in clients.items():
            graphs = {r["g"]["value"] for r in c.select(servers.Q_LIST_GRAPHS)}
            R.add(dataset=dataset, seed=seed, engine=name, principal="any", probe="named_graphs_listed",
                  queries="", exposing="", hidden_ids=len(graphs))
            for pn in PRINCIPALS:
                if pn == "root":
                    continue
                vis = oracles[pn].vis
                starts = self.exposure_starts(g, pn, vis, queries)
                exp_q = hidden = 0
                for v in starts:
                    got = servers.ids_of(c.select(servers.q_up_set(pn, v, any_graph=True)))
                    h = len(got - vis)
                    hidden += h
                    exp_q += h > 0
                R.add(dataset=dataset, seed=seed, engine=name, principal=pn, probe="upstream_any_graph",
                      queries=len(starts), exposing=exp_q, hidden_ids=hidden)
                own = 0
                for v in starts:
                    own += len(servers.ids_of(c.select(servers.q_up_set(pn, v))) - vis)
                R.add(dataset=dataset, seed=seed, engine=name, principal=pn, probe="upstream_own_graph",
                      queries=len(starts), exposing=int(own > 0), hidden_ids=own)
                if spatial and name == "fuseki":
                    leak = n = 0
                    for (ring,) in queries[pn]["window"]:
                        got = servers.ids_of(c.select(servers.q_window_index(pn, ring)))
                        leak += len(got - vis)
                        n += 1
                    R.add(dataset=dataset, seed=seed, engine="fuseki_index", principal=pn,
                          probe="spatial_index_own_graph", queries=n, exposing=int(leak > 0), hidden_ids=leak)

    def exposure_starts(self, g, pn, vis, queries, n: int = 40) -> list[int]:
        """The sampled upstream starts plus visible versions whose unrestricted upstream closure is non-empty."""
        root = PRINCIPALS["root"]
        starts = [v for (v,) in queries[pn]["upstream"]]
        pool = sorted(v for v in vis if g.nodes[v].type == 0 and g.out.get(v) and v not in starts)
        random.Random(len(pool)).shuffle(pool)
        for v in pool:
            if len(starts) >= n:
                break
            if g.upstream(v, root)[0]:
                starts.append(v)
        return starts

    # ---------------------------------------------------------------------------------------------- request spacing
    def spacing(self, dataset, seed, E, queries):
        """The same query repeated back to back, and after 10 ms and 200 ms of client idle time. A server process that
        sits idle between requests can answer more slowly (scheduling and frequency scaling are not controlled)."""
        R = self.rows["spacing"]
        pn = "L1" if queries["L1"]["upstream"] else "root"
        for qi, a in enumerate(queries[pn]["upstream"][:3]):
            for name, eng in E.items():
                if name == "fuseki_index":
                    continue
                for gap in (0.0, 0.01, 0.2):
                    xs = []
                    for _ in range(self.P["spacing_reps"]):
                        if gap:
                            time.sleep(gap)
                        t0 = time.perf_counter_ns()
                        call(eng, "upstream", pn, a)
                        xs.append((time.perf_counter_ns() - t0) / 1000.0)
                    R.add(dataset=dataset, seed=seed, engine=name, principal=pn, qi=qi, gap_ms=int(gap * 1000),
                          reps=len(xs), median_us=round(statistics.median(xs), 1), min_us=round(min(xs), 1))

    # ---------------------------------------------------------------------------------------------- concurrency
    def concurrency(self, dataset, seed, g, oracles, queries, sqlp, emb, srv):
        P, R = self.P, self.rows["conc"]
        mix = []
        for pn in PRINCIPALS:
            for kind in ("upstream", "downstream", "versions"):
                mix += [(pn, kind, a) for a in queries[pn][kind]]
        refs = {(pn, k, a): reference(g, k, pn, a) for pn, k, a in mix}
        random.Random(seed).shuffle(mix)

        def factory(name):
            if name == "graph":
                return lambda: NativeEngine(g, "graph")
            if name == "sql_file":
                return lambda: NativeEngine(SqlStore.open_existing(str(sqlp)), "sql")
            if name == "ox_embedded":
                return lambda: SparqlEngine(emb, False)
            s = srv["oxigraph" if name == "ox_server" else "fuseki"]
            return lambda: SparqlEngine(s.client, name == "fuseki")

        names = ["graph", "sql_file", "ox_embedded"] + [("ox_server" if k == "oxigraph" else "fuseki") for k in srv]
        for name in names:
            for th in P["conc_threads"]:
                # Threads are assigned principals round-robin; every thread runs its slice of the same mix.
                total = P["conc_queries"]
                plan = [mix[i % len(mix)] for i in range(total)]
                slices = [plan[i::th] for i in range(th)]
                lats: list[float] = []
                bad = leaks = errors = 0
                lock = threading.Lock()
                mk = factory(name)

                def worker(sl):
                    nonlocal bad, leaks, errors
                    eng = mk()
                    loc = []
                    b = lk = er = 0
                    for pn, kind, a in sl:
                        t0 = time.perf_counter_ns()
                        try:
                            res = call(eng, kind, pn, a)
                        except NodeNotFound:
                            er += 1
                            continue
                        except Exception:
                            er += 1
                            continue
                        loc.append((time.perf_counter_ns() - t0) / 1000.0)
                        b += norm(kind, res) != refs[(pn, kind, a)]
                        lk += len(ids_in(kind, res) - oracles[pn].vis)
                    with lock:
                        lats.extend(loc)
                        bad += b
                        leaks += lk
                        errors += er

                ts = [threading.Thread(target=worker, args=(sl,)) for sl in slices]
                t0 = time.perf_counter()
                for t in ts:
                    t.start()
                for t in ts:
                    t.join()
                secs = time.perf_counter() - t0
                lats.sort()
                R.add(dataset=dataset, seed=seed, engine=name, threads=th, mode="read", queries=total,
                      seconds=round(secs, 4), qps=round(total / secs, 2),
                      p50_us=round(statistics.median(lats), 1) if lats else "",
                      p95_us=round(lats[int(0.95 * (len(lats) - 1))], 1) if lats else "",
                      mismatches=bad, leaks=leaks, errors=errors, torn=0, writes=0, states_seen="")

    # ---------------------------------------------------------------------------------------------- read/write
    def readwrite(self, dataset, seed, g, events, sqlp, emb, srv):
        """A writer appends batches that each add FANOUT new versions derived from one public target; readers keep
        asking for the target's downstream closure. Every answer must equal the closure after some whole number of
        batches; anything else is a torn read."""
        P, R = self.P, self.rows["conc"]
        p = PRINCIPALS["L0"]
        target = next(v for v in sorted(g.version_ids()) if g._visible(v, p) and g.nodes[v].level == 0
                      and g.downstream(v, p))
        base = frozenset(g.downstream(target, p))
        nxt = max(g.nodes) + 1
        FAN = 5
        batches, states = [], [base]
        cur = set(base)
        for k in range(P["rw_batches"]):
            evs, quads = [], []
            for j in range(FAN):
                act, ver, asset = nxt, nxt + 1, nxt + 2
                nxt += 3
                evs.append({"eid": 10_000_000 + k * FAN + j, "ts": 1e6 + k, "act": {"id": act, "kind": "rw", "sw": "",
                                                                                   "lvl": 0, "cmp": -1},
                            "agent": {"id": nxt}, "loc": {"id": nxt + 1}, "in": [[target, 0, 1.0, 0, 0]],
                            "out": {"id": ver, "asset": asset, "seq": 0, "bbox": [0, 0, 0, 0], "crs": "", "sum": "",
                                    "lvl": 0, "cmp": -1, "prev": None, "slv": 0, "plevel": "rw", "geom": None}})
                nxt += 2
                cur.add(ver)
                for pn in PRINCIPALS:
                    gi = f"<{view_graph_iri(pn)}>"
                    ex = EX
                    quads += [f"<{ex}n{ver}> <{P_WGB}> <{ex}n{act}> {gi} .",
                              f"<{ex}n{act}> <{P_USED}> <{ex}n{target}> {gi} .",
                              f"<{ex}n{ver}> <{RDF_TYPE}> <{C_VERSION}> {gi} ."]
            batches.append((evs, servers.insert_quads(quads)))
            states.append(frozenset(cur))
        valid = set(states)

        def run(name, write_fn, read_factory):
            stop = threading.Event()
            counts = {"reads": 0, "torn": 0, "errors": 0}
            seen: set = set()
            lock = threading.Lock()

            def reader():
                eng = read_factory()
                n = t = e = 0
                mine = set()
                while not stop.is_set():
                    try:
                        res = frozenset(eng.downstream("L0", target))
                        n += 1
                        if res in valid:
                            mine.add(res)
                        else:
                            t += 1
                    except Exception:
                        e += 1
                with lock:
                    counts["reads"] += n
                    counts["torn"] += t
                    counts["errors"] += e
                    seen.update(mine)

            ts = [threading.Thread(target=reader) for _ in range(4)]
            for t in ts:
                t.start()
            t0 = time.perf_counter()
            for evs, upd in batches:
                write_fn(evs, upd)
                time.sleep(0.002)  # let readers observe every intermediate state
            secs = time.perf_counter() - t0
            time.sleep(0.05)
            stop.set()
            for t in ts:
                t.join()
            final = frozenset(read_factory().downstream("L0", target))
            R.add(dataset=dataset, seed=seed, engine=name, threads=4, mode="read+write", queries=counts["reads"],
                  seconds=round(secs, 4), qps="", p50_us="", p95_us="", mismatches=int(final != states[-1]),
                  leaks=0, errors=counts["errors"], torn=counts["torn"], writes=len(batches), states_seen=len(seen))

        gw = GraphStore()
        gw.ingest_many(events)
        run("graph", lambda evs, u: gw.ingest_many(evs), lambda: NativeEngine(gw, "graph"))
        shutil.copy(sqlp, sqlp.with_suffix(".rw.db"))
        sw = SqlStore.open_existing(str(sqlp.with_suffix(".rw.db")))
        sw.db.execute("PRAGMA journal_mode=WAL")
        run("sql_file", lambda evs, u: sw.ingest_many(evs, len(evs)),
            lambda: NativeEngine(SqlStore.open_existing(str(sqlp.with_suffix(".rw.db"))), "sql"))
        run("ox_embedded", lambda evs, u: emb.update(u), lambda: SparqlEngine(emb, False))
        for k, s in srv.items():
            run("ox_server" if k == "oxigraph" else "fuseki", lambda evs, u, s=s: s.client.update(u),
                lambda s=s: SparqlEngine(s.client, False))

    # ---------------------------------------------------------------------------------------------- spatial index
    def index_staleness(self, dataset, seed, g, fuseki, emb, ox):
        """Insert a new public version with a footprint, then ask the window query in filter and index form."""
        R = self.rows["leak"]
        x = [n for n in g.nodes.values() if n.type == 0 and servers.footprint(n)]
        fp = servers.footprint(x[0])
        lon = sum(a for a, _ in fp[:-1]) / (len(fp) - 1)
        lat = sum(b for _, b in fp[:-1]) / (len(fp) - 1)
        ring = geo.window_ring(window_around(lon, lat, 1.0, "EPSG:4326"), "EPSG:4326")
        new = max(g.nodes) + 10_000_001
        sq = geo.window_ring(window_around(lon, lat, 0.2, "EPSG:4326"), "EPSG:4326")
        gi = f"<{view_graph_iri('L0')}>"
        ex = EX
        upd = servers.insert_quads([f"<{ex}n{new}> <{servers.P_HASGEOM}> <{ex}n{new}/geom> {gi} .",
                                    f'<{ex}n{new}/geom> <{servers.P_ASWKT}> "{servers.wkt_polygon(sq)}"^^<{servers.WKT}> {gi} .'])
        fuseki.client.update(upd)
        filt = new in servers.ids_of(fuseki.client.select(servers.q_window_filter("L0", ring)))
        idx = new in servers.ids_of(fuseki.client.select(servers.q_window_index("L0", ring)))
        fuseki.stop()
        fuseki.start()
        idx_restart = new in servers.ids_of(fuseki.client.select(servers.q_window_index("L0", ring)))
        filt_restart = new in servers.ids_of(fuseki.client.select(servers.q_window_filter("L0", ring)))
        # the index is persisted as spatial.index in the TDB2 directory and reloaded; remove it to force a rebuild
        fuseki.stop()
        idx_file = fuseki.db / "spatial.index"
        had_file = idx_file.exists()
        if had_file:
            idx_file.unlink()
        fuseki.start()
        idx_rebuilt = new in servers.ids_of(fuseki.client.select(servers.q_window_index("L0", ring)))
        for probe, val in (("inserted_found_filter", filt), ("inserted_found_index", idx),
                           ("inserted_found_index_after_restart", idx_restart),
                           ("inserted_found_filter_after_restart", filt_restart),
                           ("index_file_persisted", had_file),
                           ("inserted_found_index_after_rebuild", idx_rebuilt)):
            R.add(dataset=dataset, seed=seed, engine="fuseki", principal="L0", probe=probe, queries=1,
                  exposing="", hidden_ids=int(val))

    # ---------------------------------------------------------------------------------------------- ingest
    def ingest(self, dataset, seed, events, srv, ddir):
        """Incremental ingest of the first N events into an empty store, root view only, batch sizes B."""
        P, R = self.P, self.rows["ingest"]
        evs = events[: P["ingest_events"]]
        ref = GraphStore()
        ref.ingest_many(evs)
        root = PRINCIPALS["root"]
        sample = [v for v in ref.version_ids() if ref.upstream(v, root)[0]][:10]
        want = {v: (frozenset(ref.upstream(v, root)[0]), ref.upstream(v, root)[1]) for v in sample}

        def quads_of(ev):
            gi = f"<{view_graph_iri('root')}>"
            ex = EX
            o, a = ev["out"]["id"], ev["act"]["id"]
            lines = [f"<{ex}n{o}> <{P_WGB}> <{ex}n{a}> {gi} .",
                     f"<{ex}n{o}> <{RDF_TYPE}> <{C_VERSION}> {gi} ."]
            for i in ev["in"]:
                lines.append(f"<{ex}n{a}> <{P_USED}> <{ex}n{i[0]}> {gi} .")
            return lines

        for b in P["ingest_batches"]:
            chunks = [evs[i:i + b] for i in range(0, len(evs), b)]
            targets = {"graph": None, "sql_file": None, "ox_embedded": None}
            for k in srv:
                targets["ox_server" if k == "oxigraph" else "fuseki"] = k
            for name, k in targets.items():
                d = ddir / f"ingest-{name}-{b}"
                if name == "graph":
                    st = GraphStore()
                    t0 = time.perf_counter()
                    for c in chunks:
                        st.ingest_many(c)
                    secs = time.perf_counter() - t0
                    eng = NativeEngine(st, "graph")
                elif name == "sql_file":
                    d.mkdir()
                    st = SqlStore(str(d / "x.db"))
                    t0 = time.perf_counter()
                    for c in chunks:
                        st.ingest_many(c, len(c))
                    secs = time.perf_counter() - t0
                    eng = NativeEngine(st, "sql")
                elif name == "ox_embedded":
                    st = EmbeddedSparql(d)
                    t0 = time.perf_counter()
                    for c in chunks:
                        st.update(servers.insert_quads([q for ev in c for q in quads_of(ev)]))
                    secs = time.perf_counter() - t0
                    eng = SparqlEngine(st, False)
                else:
                    st = servers.Server(k, d)
                    st.db.mkdir(parents=True)
                    st.start()
                    t0 = time.perf_counter()
                    for c in chunks:
                        st.client.update(servers.insert_quads([q for ev in c for q in quads_of(ev)]))
                    secs = time.perf_counter() - t0
                    eng = SparqlEngine(st.client, False)
                ok = sum(norm("upstream", eng.upstream("root", v)) == want[v] for v in sample)
                R.add(dataset=dataset, seed=seed, engine=name, batch=b, events=len(evs), seconds=round(secs, 4),
                      per_event_us=round(secs / len(evs) * 1e6, 1), checked=len(sample), agree=ok)
                if isinstance(st, servers.Server):
                    st.destroy()
                elif isinstance(st, EmbeddedSparql):
                    st.close()
                elif isinstance(st, SqlStore):
                    st.db.close()
                shutil.rmtree(d, ignore_errors=True)


def exp_servers(P, out: Path) -> None:
    from ..generator import generate_workflow
    from .experiments import base_for, cfg_with

    rows = {
        "env": Rows(["dataset", "seed", "engine", "key", "value"]),
        "load": Rows(["dataset", "seed", "engine", "stage", "seconds", "peak_rss_kb", "rss_kb", "bytes_apparent",
                      "bytes_allocated", "quads"]),
        "lat": Rows(["dataset", "seed", "principal", "kind", "qi", "engine", "phase", "order", "restart", "lat_us",
                     "lat_min_us", "size", "agree", "oracle_ok", "leak", "shapely_sides"]),
        "conc": Rows(["dataset", "seed", "engine", "threads", "mode", "queries", "seconds", "qps", "p50_us", "p95_us",
                      "mismatches", "leaks", "errors", "torn", "writes", "states_seen"]),
        "leak": Rows(["dataset", "seed", "engine", "principal", "probe", "queries", "exposing", "hidden_ids"]),
        "ingest": Rows(["dataset", "seed", "engine", "batch", "events", "seconds", "per_event_us", "checked", "agree"]),
        "spacing": Rows(["dataset", "seed", "engine", "principal", "qi", "gap_ms", "reps", "median_us", "min_us"]),
    }
    avail = servers.available()
    for k, why in avail.items():
        name = "ox_server" if k == "oxigraph" else "fuseki"
        rows["env"].add(dataset="", seed="", engine=name, key="available", value="yes" if why is None else why)
        if why is None:
            path = servers.OXIGRAPH_BIN if k == "oxigraph" else servers.FUSEKI_JAR
            sha = servers.sha256_file(path)
            rows["env"].add(dataset="", seed="", engine=name, key="sha256", value=sha)
            rows["env"].add(dataset="", seed="", engine=name, key="pinned", value=int(sha == servers.PINNED_SHA256[k]))
    rows["env"].add(dataset="", seed="", engine="fuseki", key="java", value=servers.java_version() or "")
    rows["env"].add(dataset="", seed="", engine="fuseki", key="heap", value=servers.JAVA_HEAP)
    import pyoxigraph

    rows["env"].add(dataset="", seed="", engine="ox_embedded", key="pyoxigraph", value=pyoxigraph.__version__)
    with tempfile.TemporaryDirectory(prefix="servers-") as td:
        b = Bench(P, rows, Path(td))
        from .. import raster_workflow as rw

        store = rw.run_scenario(Path(td) / "raster")
        ev, _ids = rw.to_events(store)
        rw.cleanup(store)
        b.run_dataset("raster_observed", 0, ev, spatial=True, half_km=0.5, concurrency=True, readwrite=True)
        _log("servers: observed raster workflow done")
        b.run_dataset("eo_bavaria_2024", 0, build_eo_workload().events, spatial=True, half_km=10.0,
                      concurrency=True, readwrite=True)
        _log("servers: catalogue workload done")
        for seed in range(P["server_seeds"]):
            wf = generate_workflow(cfg_with(base_for(P), seed=seed))
            b.run_dataset("synthetic", seed, wf.events, spatial=False, concurrency=seed == 0, readwrite=seed == 0,
                          ingest=seed == 0)
            _log(f"servers: synthetic seed {seed} done")
    rows["env"].write(out / "servers_env.csv")
    rows["load"].write(out / "servers_load.csv")
    rows["lat"].write(out / "servers_lat.csv")
    rows["conc"].write(out / "servers_conc.csv")
    rows["leak"].write(out / "servers_leak.csv")
    rows["ingest"].write(out / "servers_ingest.csv")
    rows["spacing"].write(out / "servers_spacing.csv")

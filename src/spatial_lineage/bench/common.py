"""Dataset construction, query sampling and timing shared by all experiments."""

from __future__ import annotations

import csv
import gc
import random
import statistics
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from ..generator import EXTENT, Workflow, WorkflowConfig, generate_workflow, make_stream
from ..graph_store import GraphStore
from ..model import Principal
from ..sql_store import SqlStore

ROOT = Principal.root()
KINDS = ("upstream", "downstream", "path", "compare", "spatial")


@dataclass
class Dataset:
    cfg: WorkflowConfig
    wf: Workflow
    g: GraphStore
    s: SqlStore
    derived: list[int]
    consumed: list[int]
    multi: list[tuple[int, int]]  # consecutive version pairs of the same derived asset
    _anc: dict = field(default_factory=dict)


def build_dataset(cfg: WorkflowConfig, sql: bool = True) -> Dataset:
    wf = generate_workflow(cfg)
    g = GraphStore()
    g.ingest_many(wf.events)
    s = SqlStore()
    if sql:
        s.ingest_many(wf.events, 1000)
    used = {v[0] for e in wf.events for v in e["in"]}
    derived = [e["out"]["id"] for e in wf.events if e["in"]]
    by_asset: dict[int, list] = {}
    for e in wf.events:
        if e["in"]:
            by_asset.setdefault(e["out"]["asset"], []).append((e["out"]["seq"], e["out"]["id"]))
    multi = []
    for lst in by_asset.values():
        lst.sort()
        multi.extend((a[1], b[1]) for a, b in zip(lst, lst[1:]))
    return Dataset(cfg, wf, g, s, derived, sorted(used), multi)


def make_queries(ds: Dataset, rng: random.Random, n: int, window_frac: float = 0.05, principal=ROOT) -> dict:
    """Sample n queries of each kind. Targets of path queries are drawn from the node's ancestors."""
    q: dict[str, list] = {k: [] for k in KINDS}
    side = (window_frac ** 0.5) * EXTENT
    vis = lambda v: ds.g._visible(v, principal)  # noqa: E731
    der = [v for v in ds.derived if vis(v)]
    con = [v for v in ds.consumed if vis(v)]
    mul = [m for m in ds.multi if vis(m[0]) and vis(m[1])]
    for _ in range(n):
        q["upstream"].append((rng.choice(der),))
        q["downstream"].append((rng.choice(con),))
        for _try in range(20):
            v = rng.choice(der)
            anc = sorted(ds.g.upstream(v, principal)[0])
            if anc:
                q["path"].append((v, rng.choice(anc)))
                break
        if mul:
            q["compare"].append(rng.choice(mul))
        x, y = rng.uniform(0, EXTENT - side), rng.uniform(0, EXTENT - side)
        q["spatial"].append((rng.choice(der), (x, y, x + side, y + side)))
    return q


def run(store, kind: str, args: tuple, p: Principal, max_hops=None, **kw):
    if kind == "upstream":
        return store.upstream(args[0], p, max_hops)
    if kind == "downstream":
        return store.downstream(args[0], p, max_hops)
    if kind == "path":
        return store.path(args[0], args[1], p)
    if kind == "compare":
        return store.compare(args[0], args[1], p)
    if kind == "spatial":
        return store.spatial_upstream(args[0], args[1], p, **kw)
    raise ValueError(kind)


def size_of(kind: str, res) -> int:
    if kind == "upstream":
        return len(res[0])
    if kind == "path":
        return 0 if res is None else len(res)
    if kind == "compare":
        return len(res[0]) + len(res[1]) + res[2]
    return len(res)


def normalise(kind: str, res):
    if kind == "path":
        return None if res is None else len(res)
    return res


def timed(store, kind, args, p, max_hops=None, **kw):
    t0 = time.perf_counter_ns()
    res = run(store, kind, args, p, max_hops, **kw)
    return (time.perf_counter_ns() - t0) / 1000.0, res


def measure(fns: dict[str, Callable], rng: random.Random, reps: int):
    """Time every callable `reps` times. The order of the callables is shuffled in each repeat, the cyclic garbage
    collector is off inside the timed region, and the result per callable is its median and minimum (microseconds)."""
    names = list(fns)
    lat: dict[str, list[float]] = {n: [] for n in names}
    res: dict = {}
    gc.collect()
    for _ in range(reps):
        rng.shuffle(names)
        for n in names:
            gc.disable()
            t0 = time.perf_counter_ns()
            r = fns[n]()
            dt = (time.perf_counter_ns() - t0) / 1000.0
            gc.enable()
            lat[n].append(dt)
            res[n] = r
    return ({n: statistics.median(v) for n, v in lat.items()}, {n: min(v) for n, v in lat.items()}, res)


def measure_kind(engines: dict, kind: str, args: tuple, p: Principal, rng: random.Random, reps: int,
                 max_hops=None, **kw):
    fns = {name: (lambda st=st: run(st, kind, args, p, max_hops, **kw)) for name, st in engines.items()}
    return measure(fns, rng, reps)


def warmup(ds: Dataset, queries: dict, engines: dict) -> None:
    for kind, lst in queries.items():
        for a in lst[:3]:
            for st in engines.values():
                run(st, kind, a, ROOT)
    gc.collect()


class Rows:
    """Accumulates rows and writes a CSV with a fixed header."""

    def __init__(self, fields: list[str]):
        self.fields = fields
        self.rows: list[dict] = []

    def add(self, **kw):
        self.rows.append(kw)

    def write(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        with open(path, "w", newline="") as f:
            w = csv.DictWriter(f, fieldnames=self.fields, extrasaction="raise")
            w.writeheader()
            for r in self.rows:
                w.writerow(r)


def cfg_with(base: WorkflowConfig, **kw) -> WorkflowConfig:
    d = base.to_dict()
    d.update(kw)
    return WorkflowConfig(**d)


__all__ = [n for n in dir() if not n.startswith("_")]
_ = make_stream

"""Experiment definitions. Each experiment writes raw per-observation CSV rows under results/raw/."""

from __future__ import annotations

import gc
import json
import os
import random
import sys
import tempfile
import time
import tracemalloc
from pathlib import Path

from ..generator import EXTENT, WorkflowConfig, generate_workflow, make_stream, workflow_characteristics
from ..graph_store import GraphStore
from ..model import LINEAGE_EDGES, T_VERSION, Principal
from ..oracle import Oracle, naive_upstream
from ..sql_store import SqlStore
from .common import (
    KINDS,
    ROOT,
    Rows,
    build_dataset,
    cfg_with,
    make_queries,
    measure,
    measure_kind,
    normalise,
    run,
    size_of,
    warmup,
)
from .eo_experiments import exp_eo, exp_eo_reprocessing
from .raster_experiments import exp_raster
from .region_experiments import exp_eo_regions
from .server_experiments import exp_servers
from .store_experiments import exp_stores

BASE = WorkflowConfig(n_versions=8000, depth=12, fan_in=3, versions_per_asset=3, overlap=0.25,
                      p_restricted=0.03, p_declass=0.3)

PROFILES = {
    "full": dict(
        seeds=10, queries=20, base_n=8000,
        scale=[1000, 4000, 16000, 64000], depth=[4, 8, 16, 32], fan_in=[1, 2, 4, 8], versions=[1, 2, 4, 8],
        hops=[1, 2, 4, 8, None], windows=[0.001, 0.01, 0.05, 0.2, 0.5],
        restricted=[0.0, 0.03, 0.1, 0.3], policy_queries=15, overlap=[0.0, 0.25, 0.5],
        miss=[0.0, 0.01, 0.02, 0.05, 0.1, 0.2], partial=[0.0, 0.05, 0.1, 0.2], dup=[0.0, 0.1, 0.3, 0.5],
        delay=[0.0, 0.25, 0.5, 0.75], fault_sample=300, ckpt_sample=100, ingest_sizes=[4000, 16000, 64000],
        ingest_seeds=5, batches=[1, 100, 1000],
        reps=5, declass=[0.0, 0.15, 0.3, 0.6, 0.9], declass_restricted=[0.03, 0.1], a1=[0.0, 0.01, 0.05, 0.2],
        a1_seeds=5, a1_queries=40, eo_queries=24, eo_windows_km=[5, 25, 100], spatial_deep=dict(depth=32, fan_in=8),
        fairness_cfgs=["base", "deep", "wide"], store_queries=12,
        server_seeds=3, server_queries=10, server_reps=5, server_restarts=3, conc_threads=[1, 2, 4, 8],
        conc_queries=240, rw_batches=20, ingest_events=1000, ingest_batches=[1, 100, 1000], spacing_reps=10,
    ),
    "quick": dict(
        seeds=2, queries=4, base_n=1500,
        scale=[500, 1500], depth=[4, 8], fan_in=[1, 3], versions=[1, 3],
        hops=[2, None], windows=[0.05, 0.5],
        restricted=[0.0, 0.1], policy_queries=4, overlap=[0.0, 0.5],
        miss=[0.0, 0.1], partial=[0.0, 0.1], dup=[0.0, 0.3], delay=[0.0, 0.5], fault_sample=60, ckpt_sample=30,
        ingest_sizes=[500, 1500], ingest_seeds=2, batches=[1, 1000],
        reps=2, declass=[0.0, 0.6], declass_restricted=[0.1], a1=[0.0, 0.2], a1_seeds=2, a1_queries=10,
        eo_queries=6, eo_windows_km=[25], spatial_deep=dict(depth=16, fan_in=6), fairness_cfgs=["base"],
        store_queries=3,
        server_seeds=1, server_queries=3, server_reps=2, server_restarts=1, conc_threads=[1, 4],
        conc_queries=24, rw_batches=5, ingest_events=300, ingest_batches=[1, 100], spacing_reps=3,
    ),
}


def log(msg: str) -> None:
    print(f"[{time.strftime('%H:%M:%S')}] {msg}", file=sys.stderr, flush=True)


def base_for(P: dict) -> WorkflowConfig:
    return cfg_with(BASE, n_versions=P["base_n"])


# ----------------------------------------------------------------------------- latency sweeps
LAT_FIELDS = ["exp", "param", "value", "seed", "engine", "kind", "qi", "lat_us", "lat_min_us", "size", "agree"]


def _agree(kind, res, ref="graph"):
    return int(all(normalise(kind, res[n]) == normalise(kind, res[ref]) for n in res))


def latency_sweep(exp: str, param: str, values: list, mk_cfg, P: dict, out: Path, hops=None, windows=None) -> None:
    rows = Rows(LAT_FIELDS)
    for val in values:
        for seed in range(P["seeds"]):
            cfg = mk_cfg(val, seed)
            ds = build_dataset(cfg)
            rng = random.Random(seed * 31 + 7)
            qs = make_queries(ds, rng, P["queries"], 0.05)
            engines = {"graph": ds.g, "sql": ds.s}
            warmup(ds, qs, engines)
            for kind in KINDS:
                for qi, a in enumerate(qs[kind]):
                    lats, mins, res = measure_kind(engines, kind, a, ROOT, rng, P["reps"], hops)
                    agree = _agree(kind, res)
                    for name in engines:
                        rows.add(exp=exp, param=param, value=-1 if val is None else val, seed=seed, engine=name,
                                 kind=kind, qi=qi, lat_us=round(lats[name], 3), lat_min_us=round(mins[name], 3),
                                 size=size_of(kind, res[name]), agree=agree)
        log(f"{exp}: {param}={val} done")
    rows.write(out / f"{exp}.csv")


def exp_scale(P, out):
    latency_sweep("scale", "n_versions", P["scale"], lambda v, s: cfg_with(BASE, n_versions=v, seed=s), P, out)


def exp_depth(P, out):
    b = base_for(P)
    latency_sweep("depth", "depth", P["depth"], lambda v, s: cfg_with(b, depth=v, seed=s), P, out)


def exp_fanin(P, out):
    b = base_for(P)
    latency_sweep("fanin", "fan_in", P["fan_in"], lambda v, s: cfg_with(b, fan_in=v, seed=s), P, out)


def exp_versions(P, out):
    b = base_for(P)
    latency_sweep("versions", "versions_per_asset", P["versions"],
                  lambda v, s: cfg_with(b, versions_per_asset=v, seed=s), P, out)


def exp_overlap(P, out):
    b = base_for(P)
    latency_sweep("overlap", "overlap", P["overlap"], lambda v, s: cfg_with(b, overlap=v, seed=s), P, out)


def exp_hops(P, out):
    rows = Rows(LAT_FIELDS)
    b = base_for(P)
    for seed in range(P["seeds"]):
        ds = build_dataset(cfg_with(b, seed=seed))
        rng = random.Random(seed * 31 + 7)
        qs = make_queries(ds, rng, P["queries"])
        engines = {"graph": ds.g, "sql": ds.s}
        warmup(ds, qs, engines)
        for h in P["hops"]:
            for kind in ("upstream", "downstream"):
                for qi, a in enumerate(qs[kind]):
                    lats, mins, res = measure_kind(engines, kind, a, ROOT, rng, P["reps"], h)
                    agree = _agree(kind, res)
                    for name in engines:
                        rows.add(exp="hops", param="max_hops", value=-1 if h is None else h, seed=seed,
                                 engine=name, kind=kind, qi=qi, lat_us=round(lats[name], 3),
                                 lat_min_us=round(mins[name], 3), size=size_of(kind, res[name]), agree=agree)
        log(f"hops: seed {seed} done")
    rows.write(out / "hops.csv")


# ----------------------------------------------------------------------------- fairness of the SQL baseline
FAIR_FIELDS = ["cfg", "seed", "kind", "variant", "qi", "lat_us", "lat_min_us", "size", "agree"]


def _fair_cfg(name: str, b: WorkflowConfig, seed: int) -> WorkflowConfig:
    if name == "deep":
        return cfg_with(b, depth=32, seed=seed)
    if name == "wide":
        return cfg_with(b, fan_in=8, seed=seed)
    return cfg_with(b, seed=seed)


def exp_fairness(P, out):
    """SQL formulations: path with and without early stop; upstream with the flag in the same pass or a second pass."""
    rows = Rows(FAIR_FIELDS)
    b = base_for(P)
    for cname in P["fairness_cfgs"]:
        for seed in range(P["seeds"]):
            ds = build_dataset(_fair_cfg(cname, b, seed))
            rng = random.Random(seed * 31 + 13)
            qs = make_queries(ds, rng, P["queries"], 0.05)
            g, s = ds.g, ds.s
            plan = {
                "path": {"graph": lambda a: g.path(a[0], a[1], ROOT),
                         "sql_early_stop": lambda a: s.path(a[0], a[1], ROOT, early_stop=True),
                         "sql_materialize_all": lambda a: s.path(a[0], a[1], ROOT, early_stop=False)},
                "upstream": {"graph": lambda a: g.upstream(a[0], ROOT),
                             "sql_one_pass": lambda a: s.upstream(a[0], ROOT),
                             "sql_two_pass": lambda a: s.upstream(a[0], ROOT, two_pass=True)},
                "upstream_1hop": {"graph": lambda a: g.upstream(a[0], ROOT, 1),
                                  "sql_one_pass": lambda a: s.upstream(a[0], ROOT, 1),
                                  "sql_two_pass": lambda a: s.upstream(a[0], ROOT, 1, two_pass=True)},
            }
            for kind, variants in plan.items():
                base_kind = "upstream" if kind.startswith("upstream") else kind
                for qi, a in enumerate(qs["upstream" if base_kind == "upstream" else "path"]):
                    fns = {n: (lambda f=f, a=a: f(a)) for n, f in variants.items()}
                    lats, mins, res = measure(fns, rng, P["reps"])
                    ok = int(all(normalise(base_kind, res[n]) == normalise(base_kind, res["graph"]) for n in res))
                    for n in variants:
                        rows.add(cfg=cname, seed=seed, kind=kind, variant=n, qi=qi, lat_us=round(lats[n], 3),
                                 lat_min_us=round(mins[n], 3), size=size_of(base_kind, res[n]), agree=ok)
            log(f"fairness: {cname} seed {seed} done")
    rows.write(out / "fairness.csv")


# ----------------------------------------------------------------------------- spatial predicates
SPATIAL_FIELDS = ["cfg", "mode", "window_frac", "seed", "qi", "engine", "lat_us", "lat_min_us", "size", "closure",
                  "agree"]


def _spatial_queries(ds, rng, n, frac, mode):
    side = (frac ** 0.5) * EXTENT
    out = []
    ders = [v for v in ds.derived if ds.g._visible(v, ROOT)]
    while len(out) < n:
        v = rng.choice(ders)
        anc = sorted(ds.g.upstream(v, ROOT)[0])
        if not anc:
            continue
        if mode == "anchored":
            bb = ds.g.nodes[rng.choice(anc)].bbox
            cx, cy = (bb[0] + bb[2]) / 2, (bb[1] + bb[3]) / 2
            x = min(max(cx - side / 2, 0.0), EXTENT - side)
            y = min(max(cy - side / 2, 0.0), EXTENT - side)
        else:
            x, y = rng.uniform(0, EXTENT - side), rng.uniform(0, EXTENT - side)
        out.append((v, (x, y, x + side, y + side), len(anc)))
    return out


def exp_spatial(P, out):
    """Window-first R*Tree scan against closure-first filtering, on planar extents (no CRS is interpreted)."""
    rows = Rows(SPATIAL_FIELDS)
    base = base_for(P)
    cfgs = {"base": base, "deep": cfg_with(base, **P["spatial_deep"])}
    for cname, cfg0 in cfgs.items():
        for seed in range(P["seeds"]):
            ds = build_dataset(cfg_with(cfg0, seed=seed))
            for mode in ("uniform", "anchored"):
                for wf_ in P["windows"]:
                    rng = random.Random(seed * 31 + 11)
                    qs = _spatial_queries(ds, rng, P["queries"], wf_, mode)
                    for a in qs[:2]:
                        ds.g.spatial_upstream(a[0], a[1], ROOT)
                        ds.s.spatial_upstream(a[0], a[1], ROOT)
                    for qi, a in enumerate(qs):
                        fns = {
                            "graph": lambda a=a: ds.g.spatial_upstream(a[0], a[1], ROOT),
                            "sql_window_first": lambda a=a: ds.s.spatial_upstream(a[0], a[1], ROOT, use_rtree=True),
                            "sql_closure_first": lambda a=a: ds.s.spatial_upstream(a[0], a[1], ROOT, use_rtree=False),
                        }
                        lats, mins, res = measure(fns, rng, P["reps"])
                        agree = int(res["graph"] == res["sql_window_first"] == res["sql_closure_first"])
                        for name in fns:
                            rows.add(cfg=cname, mode=mode, window_frac=wf_, seed=seed, qi=qi, engine=name,
                                     lat_us=round(lats[name], 3), lat_min_us=round(mins[name], 3),
                                     size=len(res[name]), closure=a[2], agree=agree)
            log(f"spatial: {cname} seed {seed} done")
    rows.write(out / "spatial.csv")


# ----------------------------------------------------------------------------- policy
POLICY_FIELDS = ["p_restricted", "seed", "principal", "kind", "qi", "visible_frac", "lat_graph_us", "lat_sql_us",
                 "lat_view_us", "view_build_ms", "size", "oracle_ok", "view_ok", "none_extra", "out_extra",
                 "none_count_leak", "out_count_leak", "path_naive_leak", "n_hidden_ancestors"]
UNL = Principal.unlabelled()


def principals(n_comps: int = 3) -> dict[str, Principal]:
    return {
        "L0": Principal(0, frozenset()),
        "L1": Principal(1, frozenset({0})),
        "L2": Principal(2, frozenset({0, 1})),
        "L3": Principal(3, frozenset(range(n_comps))),
    }


def leak_counts(g: GraphStore, v: int, p: Principal, enforced: set) -> dict:
    """Exposure and divergence of the two naive strategies for one upstream query.

    hidden: members of the unrestricted answer that p may not see (identifiers exposed by 'none').
    none_extra / out_extra: members of the naive answer that are not in the enforced answer.
    """
    nn = naive_upstream(g, v, p, "none")
    no = naive_upstream(g, v, p, "output")
    return dict(none_extra=len(nn - enforced), out_extra=len(no - enforced),
                none_count_leak=int(len(nn) != len(enforced)), out_count_leak=int(len(no) != len(enforced)),
                n_hidden_ancestors=len(nn) - len(no))


def exp_policy(P, out):
    rows = Rows(POLICY_FIELDS)
    b = base_for(P)
    for pr in P["restricted"]:
        for seed in range(P["seeds"]):
            ds = build_dataset(cfg_with(b, p_restricted=pr, seed=seed))
            dump = ds.g.dump()
            n_ver = len(ds.g.version_ids())
            for pname, p in principals().items():
                orc = Oracle(dump, p)
                vis_frac = sum(1 for v in ds.g.version_ids() if v in orc.vis) / n_ver
                t0 = time.perf_counter()
                view = ds.g.visible_view(p)
                build_ms = (time.perf_counter() - t0) * 1000.0
                rng = random.Random(seed * 17 + 5)
                try:
                    qs = make_queries(ds, rng, P["policy_queries"], 0.05, principal=p)
                except IndexError:
                    continue  # principal sees no derived versions in this dataset
                for kind in KINDS:
                    for qi, a in enumerate(qs[kind]):
                        fns = {"graph": lambda a=a: run(ds.g, kind, a, p), "sql": lambda a=a: run(ds.s, kind, a, p),
                               "view": lambda a=a: run(view, kind, a, UNL)}
                        lats, _mins, res = measure(fns, rng, P["reps"])
                        rg, rs, rv = res["graph"], res["sql"], res["view"]
                        ok = normalise(kind, rg) == normalise(kind, rs)
                        vok = normalise(kind, rg) == normalise(kind, rv)
                        if kind == "upstream":
                            ok &= (rg == orc.upstream(a[0]))
                        elif kind == "downstream":
                            ok &= (rg == orc.downstream(a[0]))
                        elif kind == "path":
                            n = orc.path_length(a[0], a[1])
                            ok &= (n == (None if rg is None else len(rg)))
                            ok &= (rg is None or orc.valid_path(rg))
                        elif kind == "compare":
                            ok &= (rg == orc.compare(a[0], a[1]))
                        else:
                            ok &= (rg == orc.spatial_upstream(a[0], a[1]))
                        row = dict(p_restricted=pr, seed=seed, principal=pname, kind=kind, qi=qi,
                                   visible_frac=round(vis_frac, 5), lat_graph_us=round(lats["graph"], 3),
                                   lat_sql_us=round(lats["sql"], 3), lat_view_us=round(lats["view"], 3),
                                   view_build_ms=round(build_ms, 3), size=size_of(kind, rg), oracle_ok=int(ok),
                                   view_ok=int(vok), none_extra="", out_extra="", none_count_leak="",
                                   out_count_leak="", path_naive_leak="", n_hidden_ancestors="")
                        if kind == "upstream":
                            row.update(leak_counts(ds.g, a[0], p, rg[0]))
                        elif kind == "path":
                            naive = ds.g.path(a[0], a[1], ROOT)
                            leak = naive is not None and (rg is None or len(naive) != len(rg)
                                                          or any(x not in orc.vis for x in naive))
                            row["path_naive_leak"] = int(leak)
                        rows.add(**row)
            log(f"policy: p_restricted={pr} seed {seed} done")
    rows.write(out / "policy.csv")

    # cost of enforcement against an unlabelled control: identical answers, no label read at all
    pred = Rows(["seed", "kind", "qi", "engine", "variant", "lat_us"])
    full = Principal(3, frozenset(range(3)))
    variants = {"unlabelled": UNL, "root": ROOT, "compartment_checked": full}
    for seed in range(P["seeds"]):
        ds = build_dataset(cfg_with(b, p_restricted=0.03, seed=seed))
        rng = random.Random(seed + 99)
        qs = make_queries(ds, rng, P["queries"])
        for kind in ("upstream", "downstream"):
            for qi, a in enumerate(qs[kind]):
                for engine, st in (("graph", ds.g), ("sql", ds.s)):
                    fns = {v: (lambda p=p: run(st, kind, a, p)) for v, p in variants.items()}
                    lats, _m, res = measure(fns, rng, P["reps"])
                    assert normalise(kind, res["unlabelled"]) == normalise(kind, res["root"]) == normalise(
                        kind, res["compartment_checked"])
                    for v in variants:
                        pred.add(seed=seed, kind=kind, qi=qi, engine=engine, variant=v, lat_us=round(lats[v], 3))
    pred.write(out / "policy_predicate_cost.csv")


DECLASS_FIELDS = ["p_restricted", "p_declass", "seed", "principal", "qi", "visible_frac", "realized_level2", "hidden",
                  "none_div", "out_div", "size"]


def exp_declass(P, out):
    rows = Rows(DECLASS_FIELDS)
    b = base_for(P)
    for pr in P["declass_restricted"]:
        for pd in P["declass"]:
            for seed in range(P["seeds"]):
                ds = build_dataset(cfg_with(b, p_restricted=pr, p_declass=pd, seed=seed), sql=False)
                dump = ds.g.dump()
                n_ver = len(ds.g.version_ids())
                realized = sum(1 for v in ds.g.version_ids() if ds.g.nodes[v].level >= 2) / n_ver
                for pname, p in principals().items():
                    if pname == "L3":
                        continue
                    orc = Oracle(dump, p)
                    vis_frac = sum(1 for v in ds.g.version_ids() if v in orc.vis) / n_ver
                    rng = random.Random(seed * 17 + 5)
                    try:
                        qs = make_queries(ds, rng, P["policy_queries"], 0.05, principal=p)["upstream"]
                    except IndexError:
                        continue
                    for qi, a in enumerate(qs):
                        enforced = ds.g.upstream(a[0], p)[0]
                        lk = leak_counts(ds.g, a[0], p, enforced)
                        rows.add(p_restricted=pr, p_declass=pd, seed=seed, principal=pname, qi=qi,
                                 visible_frac=round(vis_frac, 5), realized_level2=round(realized, 5),
                                 hidden=int(lk["n_hidden_ancestors"] > 0),
                                 none_div=int(lk["none_extra"] > 0), out_div=int(lk["out_extra"] > 0),
                                 size=len(enforced))
            log(f"declass: p_restricted={pr} p_declass={pd} done")
    rows.write(out / "declass.csv")


# ----------------------------------------------------------------------------- label dominance (A1) violations
A1_FIELDS = ["p_violate", "seed", "principal", "violating_edges", "lineage_edges", "queries", "changed",
             "changed_flag", "changed_set", "stores_agree"]


def _hidden_event(ev: dict, p: Principal) -> bool:
    o = ev["out"]
    return not p.sees(o["lvl"], o["cmp"])


def exp_a1(P, out):
    """Delete every event whose output a principal may not see and compare that principal's answers before and after."""
    rows = Rows(A1_FIELDS)
    b = cfg_with(base_for(P), p_restricted=0.1)
    for pv in P["a1"]:
        for seed in range(P["a1_seeds"]):
            wf = generate_workflow(cfg_with(b, p_a1_violate=pv, seed=seed))
            g0, s0 = GraphStore(), SqlStore()
            g0.ingest_many(wf.events)
            s0.ingest_many(wf.events)
            viol, total = g0.a1_violations()
            for pname, p in principals().items():
                if pname == "L3":
                    continue
                kept = [e for e in wf.events if not _hidden_event(e, p)]
                g1, s1 = GraphStore(), SqlStore()
                g1.ingest_many(kept)
                s1.ingest_many(kept)
                vids = [v for v in sorted(g1.version_ids()) if g0._visible(v, p) and g1._visible(v, p)]
                vids = random.Random(seed + 3).sample(vids, min(P["a1_queries"], len(vids)))
                n = chg = chg_flag = chg_set = agree = 0
                for v in vids:
                    a0, a1_ = g0.upstream(v, p), g1.upstream(v, p)
                    d0, d1 = g0.downstream(v, p), g1.downstream(v, p)
                    sa0, sa1 = s0.upstream(v, p), s1.upstream(v, p)
                    agree += int(sa0 == a0 and sa1 == a1_)
                    n += 1
                    flag_changed = a0[1] != a1_[1]
                    set_changed = a0[0] != a1_[0] or d0 != d1
                    chg += int(flag_changed or set_changed)
                    chg_flag += int(flag_changed)
                    chg_set += int(set_changed)
                rows.add(p_violate=pv, seed=seed, principal=pname, violating_edges=viol, lineage_edges=total,
                         queries=n, changed=chg, changed_flag=chg_flag, changed_set=chg_set, stores_agree=agree)
        log(f"a1: p_violate={pv} done")
    rows.write(out / "a1.csv")


# ----------------------------------------------------------------------------- faults and completeness
FAULT_FIELDS = ["sweep", "value", "seed", "events_truth", "events_delivered", "deliveries", "node_recall",
                "edge_recall", "recall_all", "recall_present", "absent_frac", "flag_tpr", "flag_fpr",
                "silent_frac", "precision_ok", "edges_dedup", "edges_nodedup", "edges_truth", "sql_parity",
                "lat_dedup_us", "lat_nodedup_us", "lat_sql_dedup_us", "lat_sql_nodedup_us", "unresolved"]


def lineage_edge_set(store) -> set:
    return {(e[0], e[1], e[2]) for e in store.dump()[1] if e[2] in LINEAGE_EDGES}


def ancestor_truth(truth: GraphStore, vids):
    return {v: truth.upstream(v, ROOT)[0] for v in vids}


def availability(g: GraphStore, vids, anc_truth):
    """Mean recall over truth versions (absent -> 0), recall over present, flags."""
    rec_all, rec_pres, present, flag_tp, flag_fn, flag_fp, flag_tn, silent = [], [], 0, 0, 0, 0, 0, 0
    incomplete = 0
    prec_ok = True
    for v in vids:
        A = anc_truth[v]
        n = g.nodes.get(v)
        if n is None or not n.resolved:
            rec_all.append(0.0)
            continue
        present += 1
        a, flag = g.upstream(v, ROOT)
        prec_ok &= a <= A
        r = len(a & A) / len(A) if A else 1.0
        rec_all.append(r)
        rec_pres.append(r)
        if r < 1.0:
            incomplete += 1
            flag_tp += int(flag)
            flag_fn += int(not flag)
            silent += int(not flag)
        else:
            flag_fp += int(flag)
            flag_tn += int(not flag)
    return dict(recall_all=sum(rec_all) / len(vids), recall_present=(sum(rec_pres) / len(rec_pres)) if rec_pres else float("nan"),
                present=present, incomplete_present=(incomplete / present) if present else float("nan"), tpr=(flag_tp / (flag_tp + flag_fn)) if (flag_tp + flag_fn) else float("nan"),
                fpr=(flag_fp / (flag_fp + flag_tn)) if (flag_fp + flag_tn) else float("nan"),
                silent=silent / len(vids), prec_ok=prec_ok)


def exp_faults(P, out):
    rows = Rows(FAULT_FIELDS)
    ckpt = Rows(["sweep", "value", "seed", "frac", "recall_all", "recall_present", "incomplete_present",
                 "flag_tpr", "unresolved", "flag_frac"])
    b = cfg_with(base_for(P), n_versions=min(8000, P["base_n"]))
    sweeps = [("miss", "p_miss", P["miss"]), ("partial", "p_partial", P["partial"]),
              ("dup", "p_dup", P["dup"]), ("delay", "p_delay", P["delay"])]
    mixed = dict(p_miss=0.05, p_partial=0.05, p_dup=0.3, p_delay=0.5)
    jobs = [(name, key, v) for name, key, vals in sweeps for v in vals]
    jobs.append(("mixed", "mixed", 1.0))
    for name, key, v in jobs:
        for seed in range(P["seeds"]):
            kw = mixed if name == "mixed" else {key: v}
            cfg = cfg_with(b, seed=seed, **kw)
            wf = generate_workflow(cfg)
            truth = GraphStore()
            truth.ingest_many(wf.events)
            stream = [e for _, e in make_stream(wf)]
            g = GraphStore()
            g.ingest_many(stream)
            nd = GraphStore(dedup=False)
            nd.ingest_many(stream)
            s = SqlStore()
            s.ingest_many(stream, 1000)
            parity = int(s.dump() == g.dump())
            rng = random.Random(seed + 4242)
            derived = [e["out"]["id"] for e in wf.events if e["in"]]
            sample = rng.sample(derived, min(P["fault_sample"], len(derived)))
            at = ancestor_truth(truth, sample)
            m = availability(g, sample, at)
            tv = set(truth.version_ids())
            gv = set(g.version_ids())
            te, ge = lineage_edge_set(truth), lineage_edge_set(g)
            lat = {}
            if key == "p_dup" or (name == "mixed"):
                s_nd = SqlStore(dedup=False)
                s_nd.ingest_many(stream, 1000)
                q = [x for x in sample if x in gv][:20]
                for lab, st in (("dedup", g), ("nodedup", nd), ("sql_dedup", s), ("sql_nodedup", s_nd)):
                    for x in q[:3]:
                        st.upstream(x, ROOT)
                    t0 = time.perf_counter_ns()
                    for x in q:
                        st.upstream(x, ROOT)
                    lat[lab] = (time.perf_counter_ns() - t0) / 1000.0 / max(1, len(q))
            rows.add(sweep=name, value=v, seed=seed, events_truth=len(wf.events),
                     events_delivered=len({e["eid"] for e in stream}), deliveries=len(stream),
                     node_recall=len(tv & gv) / len(tv), edge_recall=len(te & ge) / len(te),
                     recall_all=m["recall_all"], recall_present=m["recall_present"],
                     absent_frac=1 - m["present"] / len(sample), flag_tpr=m["tpr"], flag_fpr=m["fpr"],
                     silent_frac=m["silent"], precision_ok=int(m["prec_ok"]), edges_dedup=g.stats()["edges"],
                     edges_nodedup=nd.stats()["edges"], edges_truth=truth.stats()["edges"], sql_parity=parity,
                     lat_dedup_us=round(lat.get("dedup", float("nan")), 3),
                     lat_nodedup_us=round(lat.get("nodedup", float("nan")), 3),
                     lat_sql_dedup_us=round(lat.get("sql_dedup", float("nan")), 3),
                     lat_sql_nodedup_us=round(lat.get("sql_nodedup", float("nan")), 3),
                     unresolved=g.stats()["unresolved"])
            if name in ("delay", "miss"):
                cs = rng.sample(sample, min(P["ckpt_sample"], len(sample)))
                gi = GraphStore()
                n = len(stream)
                steps = 10
                pos = 0
                for k in range(1, steps + 1):
                    upto = round(n * k / steps)
                    for ev in stream[pos:upto]:
                        gi.ingest(ev)
                    pos = upto
                    mm = availability(gi, cs, {x: at[x] for x in cs})
                    flagged = sum(1 for x in cs if (gi.nodes.get(x) and gi.nodes[x].resolved
                                                    and gi.upstream(x, ROOT)[1])) / len(cs)
                    ckpt.add(sweep=name, value=v, seed=seed, frac=k / steps, recall_all=mm["recall_all"],
                             recall_present=mm["recall_present"], incomplete_present=mm["incomplete_present"],
                             flag_tpr=mm["tpr"], unresolved=gi.stats()["unresolved"], flag_frac=flagged)
        log(f"faults: {name}={v} done")
    rows.write(out / "faults.csv")
    ckpt.write(out / "faults_checkpoints.csv")


# ----------------------------------------------------------------------------- ingestion and storage
ING_FIELDS = ["n_versions", "seed", "engine", "batch", "mode", "events", "seconds", "events_per_s"]
STO_FIELDS = ["n_versions", "seed", "layout", "bytes", "events", "nodes", "edges", "event_log_bytes"]


def _time_ingest(make_store, events, batch, nogc=False):
    st = make_store()
    gc.collect()
    if nogc:
        gc.disable()
    t0 = time.perf_counter()
    st.ingest_many(events, batch)
    dt = time.perf_counter() - t0
    gc.enable()
    return st, dt


def exp_ingest(P, out):
    rows = Rows(ING_FIELDS)
    sto = Rows(STO_FIELDS)
    tmp = tempfile.mkdtemp(prefix="lineage-bench-")
    for n in P["ingest_sizes"]:
        for seed in range(P["ingest_seeds"]):
            cfg = cfg_with(BASE, n_versions=n, seed=seed)
            wf = generate_workflow(cfg)
            events = wf.events
            n_ev = len(events)
            log_bytes = sum(len(json.dumps(e, separators=(",", ":"))) + 1 for e in events)
            tail = min(1000, n_ev // 4)
            head, last = events[:-tail], events[-tail:]
            variants = [("graph", 0, lambda: GraphStore()), ("graph_nogc", 0, lambda: GraphStore())]
            for bsz in P["batches"]:
                variants.append(("sql_mem", bsz, lambda: SqlStore()))
                variants.append(("sql_file", bsz, lambda i=0: SqlStore(os.path.join(tmp, f"w{os.getpid()}.db"))))
            for eng, bsz, mk in variants:
                if eng == "sql_file":
                    for f in Path(tmp).glob("w*.db*"):
                        f.unlink()
                if bsz == 1 and n > 16000:
                    continue
                st, dt = _time_ingest(mk, events, bsz or 1000, nogc=(eng == "graph_nogc"))
                rows.add(n_versions=n, seed=seed, engine=eng, batch=bsz, mode="bulk", events=n_ev,
                         seconds=round(dt, 6), events_per_s=round(n_ev / dt, 2))
                if hasattr(st, "close"):
                    st.close()
                # incremental: last events appended to a populated store
                if eng == "sql_file":
                    for f in Path(tmp).glob("w*.db*"):
                        f.unlink()
                st = mk()
                st.ingest_many(head, 1000)
                if eng == "graph_nogc":
                    gc.collect()
                    gc.disable()
                t0 = time.perf_counter()
                st.ingest_many(last, bsz or 1000)
                dt = time.perf_counter() - t0
                gc.enable()
                rows.add(n_versions=n, seed=seed, engine=eng, batch=bsz, mode="incremental", events=len(last),
                         seconds=round(dt, 6), events_per_s=round(len(last) / dt, 2))
                if hasattr(st, "close"):
                    st.close()
            # storage
            stg = GraphStore()
            stg.ingest_many(events)
            st_all = stg.stats()
            tracemalloc.start()
            tmp_g = GraphStore()
            tmp_g.ingest_many(events)
            mem, _peak = tracemalloc.get_traced_memory()
            tracemalloc.stop()
            sto.add(n_versions=n, seed=seed, layout="graph_python_heap", bytes=mem, events=n_ev,
                    nodes=st_all["nodes"], edges=st_all["edges"], event_log_bytes=log_bytes)
            del tmp_g
            for lab, kw in (("sql_indexed", {}), ("sql_unindexed", {"indexes": False}),
                            ("sql_indexed_nodedup", {"dedup": False})):
                s2 = SqlStore(**kw)
                s2.ingest_many(events, 1000)
                sto.add(n_versions=n, seed=seed, layout=lab, bytes=s2.size_bytes(), events=n_ev,
                        nodes=s2.stats()["nodes"], edges=s2.stats()["edges"], event_log_bytes=log_bytes)
                s2.close()
            fpath = os.path.join(tmp, f"size{os.getpid()}.db")
            for f in Path(tmp).glob("size*.db*"):
                f.unlink()
            s3 = SqlStore(fpath)
            s3.ingest_many(events, 1000)
            s3.db.execute("PRAGMA wal_checkpoint(TRUNCATE)")
            sto.add(n_versions=n, seed=seed, layout="sql_file_on_disk", bytes=os.path.getsize(fpath),
                    events=n_ev, nodes=s3.stats()["nodes"], edges=s3.stats()["edges"], event_log_bytes=log_bytes)
            s3.close()
        log(f"ingest: n={n} done")
    rows.write(out / "ingest.csv")
    sto.write(out / "storage.csv")


# ----------------------------------------------------------------------------- generator characterisation
def exp_generator(P, out):
    rows = Rows(["sweep", "value", "seed", "versions", "mean_fan_in", "mean_fan_out", "max_fan_out",
                 "max_derivation_depth", "mean_derivation_depth", "frac_restricted_versions",
                 "source_overlap_neighbors"])
    b = base_for(P)
    sweeps = [("n_versions", P["scale"]), ("depth", P["depth"]), ("fan_in", P["fan_in"]),
              ("versions_per_asset", P["versions"]), ("overlap", P["overlap"]),
              ("p_restricted", P["restricted"])]
    for key, vals in sweeps:
        for v in vals:
            for seed in range(min(P["seeds"], 5)):
                ch = workflow_characteristics(generate_workflow(cfg_with(b, seed=seed, **{key: v})))
                rows.add(sweep=key, value=v, seed=seed, **{k: ch[k] for k in rows.fields[3:]})
    rows.write(out / "generator.csv")


# ----------------------------------------------------------------------------- per-call cost of the SQLite path
def exp_callcost(P, out):
    """Decompose the one-hop graph/SQLite ratio: in-memory SQLite, a file-backed durable SQLite store, and two
    trivial statements that bound the fixed cost of one sqlite3 call from Python."""
    import tempfile

    rows = Rows(["seed", "engine", "qi", "lat_us"])
    rng0 = random.Random(7)
    for seed in range(P["ingest_seeds"]):
        ds = build_dataset(cfg_with(base_for(P), seed=seed))
        with tempfile.TemporaryDirectory() as td:
            f = SqlStore(str(Path(td) / "lineage.db"))
            f.ingest_many(ds.wf.events, 1000)
            probe = ds.derived[:]
            rng0.shuffle(probe)
            pick = probe[: P["queries"]]
            one = ds.s.db.execute("SELECT src FROM edges LIMIT 1").fetchone()[0]
            for qi, v in enumerate(pick):
                fns = {"graph": lambda v=v: run(ds.g, "upstream", (v,), ROOT, 1),
                       "sql_memory": lambda v=v: run(ds.s, "upstream", (v,), ROOT, 1),
                       "sql_file": lambda v=v: run(f, "upstream", (v,), ROOT, 1),
                       "sqlite_select_1": lambda: ds.s.db.execute("SELECT 1").fetchall(),
                       "sqlite_indexed_lookup": lambda: ds.s.db.execute(
                           "SELECT dst FROM edges WHERE src=? LIMIT 1", (one,)).fetchall()}
                lats, _m, res = measure(fns, random.Random(seed * 1000 + qi), P["reps"])
                assert normalise("upstream", res["graph"]) == normalise("upstream", res["sql_file"])
                for name, lat in lats.items():
                    rows.add(seed=seed, engine=name, qi=qi, lat_us=round(lat, 3))
            f.db.close()
    rows.write(out / "callcost.csv")


EXPERIMENTS = {
    "generator": exp_generator, "scale": exp_scale, "depth": exp_depth, "fanin": exp_fanin,
    "versions": exp_versions, "overlap": exp_overlap, "hops": exp_hops, "fairness": exp_fairness,
    "spatial": exp_spatial, "policy": exp_policy, "declass": exp_declass, "a1": exp_a1, "eo": exp_eo,
    "faults": exp_faults, "ingest": exp_ingest, "callcost": exp_callcost,
    "eo_reprocessing": exp_eo_reprocessing, "eo_regions": exp_eo_regions, "stores": exp_stores,
    "raster": exp_raster, "servers": exp_servers,
}
_ = (T_VERSION,)

"""Summaries, figure, macros and tables for the observed raster workflow and the server comparison."""

from __future__ import annotations

import csv
import statistics
from collections import defaultdict
from pathlib import Path

import numpy as np

from .report import plt, save

ENGINES = ["graph", "sql_file", "ox_embedded", "ox_server", "fuseki", "fuseki_index"]
ENGINE_LABEL = {"graph": "Graph store", "sql_file": "SQLite file", "ox_embedded": "Oxigraph embedded",
                "ox_server": "Oxigraph server", "fuseki": "GeoSPARQL Fuseki", "fuseki_index": "Fuseki, index form"}
KINDS = ["upstream", "downstream", "versions", "stale", "spatial", "window"]
DATASETS = ["raster_observed", "eo_bavaria_2024", "synthetic"]


def _rd(path: Path) -> list[dict]:
    if not path.exists():
        return []
    with open(path, newline="") as f:
        return list(csv.DictReader(f))


def _f(x):
    try:
        return float(x)
    except (TypeError, ValueError):
        return float("nan")


def _med(v):
    v = [x for x in v if x == x]
    return statistics.median(v) if v else float("nan")


# ------------------------------------------------------------------------------------------------ raster
def summarize_raster(raw: Path) -> dict:
    chk = _rd(raw / "raster_checks.csv")
    if not chk:
        return {}
    kv = {(r["group"], r["key"]): r["value"] for r in chk}
    ex = _rd(raw / "raster_executions.csv")
    imp = _rd(raw / "raster_impact.csv")
    q = _rd(raw / "raster_queries.csv")
    rel = _rd(raw / "raster_relations.csv")
    runs = {}
    for rid in sorted({r["run"] for r in ex}):
        xs = [r for r in ex if r["run"] == rid]
        runs[rid] = {"executed": sum(r["status"] == "executed" for r in xs),
                     "reused": sum(r["status"] == "reused" for r in xs),
                     "new_versions": sum(r["new_version"] == "1" for r in xs),
                     "ms": sum(_f(r["duration_ms"]) for r in xs if r["status"] == "executed"),
                     "ndvi_mean": _f(kv.get((f"run:{rid}", "stats_ndvi_mean"))),
                     "veg": _f(kv.get((f"run:{rid}", "stats_veg_fraction")))}
    by_op = defaultdict(list)
    for r in ex:
        if r["status"] == "executed":
            by_op[r["op"]].append(_f(r["duration_ms"]))
    up = [r for r in q if r["kind"] == "upstream" and r["principal"] != "root"]
    leak_q = [r for r in up if r["none_hidden"] not in ("", "0")]
    div_q = [r for r in up if r["out_diverges"] == "1"]
    return {"kv": kv, "runs": runs, "impact": {r["change"]: r for r in imp}, "by_op": dict(by_op),
            "queries": len(q), "queries_agree": all(r["graph_sql"] == r["graph_oracle"] == r["graph_rdf"] == "1" for r in q),
            "up_restricted": len(up), "leak_none": len(leak_q), "diverge_out": len(div_q),
            "evidence": {e: sum(r["evidence"] == e for r in rel) for e in ("observed", "metadata", "synthetic")},
            "sw": {k: ex[0][k] for k in ("python", "numpy", "rasterio", "gdal")} if ex else {},
            "exec_ids": len({r["exec_id"] for r in ex if r["status"] == "executed"}),
            "first_start": min((r["started"] for r in ex), default=""), "last_end": max((r["ended"] for r in ex), default="")}


# ------------------------------------------------------------------------------------------------ servers
def summarize_servers(raw: Path) -> dict:
    lat = _rd(raw / "servers_lat.csv")
    if not lat:
        return {}
    env = _rd(raw / "servers_env.csv")
    out: dict = {"env": {(r["engine"], r["key"]): r["value"] for r in env if not r["dataset"]}}
    out["listen"] = sorted({r["value"] for r in env if r["key"] == "listen"})
    warm = [r for r in lat if r["phase"] == "warm"]
    g = defaultdict(list)
    for r in warm:
        g[(r["dataset"], r["engine"], r["kind"])].append(r)
    out["warm"] = {k: {"n": len(v), "median_us": _med([_f(x["lat_us"]) for x in v]),
                       "agree": sum(x["agree"] == "1" for x in v), "oracle_bad": sum(x["oracle_ok"] == "0" for x in v),
                       "leak": sum(int(x["leak"]) for x in v)} for k, v in g.items()}
    out["n_warm"] = len(warm)
    out["warm_agree"] = sum(r["agree"] == "1" for r in warm)
    out["oracle_checked"] = sum(r["oracle_ok"] != "" for r in warm)
    out["oracle_ok"] = sum(r["oracle_ok"] == "1" for r in warm)
    out["leaks"] = sum(int(r["leak"]) for r in lat)
    dis = [r for r in warm if r["agree"] != "1"]
    out["disagree"] = len(dis)
    out["disagree_sides"] = {s: sum(r["shapely_sides"] == s for r in dis) for s in ("engine", "reference", "neither", "")}
    out["disagree_engines"] = sorted({r["engine"] for r in dis})
    # first-after-open against warm, paired on the same query
    wkey = {(r["dataset"], r["seed"], r["principal"], r["kind"], r["qi"], r["engine"]): _f(r["lat_us"]) for r in warm}
    ratios = defaultdict(list)
    ratios0 = defaultdict(list)
    for r in lat:
        if r["phase"] != "first":
            continue
        w = wkey.get((r["dataset"], r["seed"], r["principal"], r["kind"], r["qi"], r["engine"]))
        if w and w > 0:
            ratios[r["engine"]].append(_f(r["lat_us"]) / w)
            if r["order"] == "0":
                ratios0[r["engine"]].append(_f(r["lat_us"]) / w)
    out["first_ratio"] = {e: (_med(v), len(v)) for e, v in ratios.items()}
    out["first_ratio0"] = {e: (_med(v), len(v)) for e, v in ratios0.items()}
    out["first_agree"] = all(r["agree"] == "1" for r in lat if r["phase"] == "first")
    out["n_first"] = sum(r["phase"] == "first" for r in lat)
    load = _rd(raw / "servers_load.csv")
    ld = defaultdict(dict)
    for r in load:
        ld[(r["dataset"], r["engine"])][r["stage"]] = r
    out["load"] = ld
    conc = _rd(raw / "servers_conc.csv")
    out["conc"] = {(r["dataset"], r["engine"], int(r["threads"]), r["mode"]): r for r in conc}
    out["conc_mismatch"] = sum(int(r["mismatches"]) for r in conc)
    out["conc_leaks"] = sum(int(r["leaks"]) for r in conc)
    out["conc_errors"] = {r["engine"]: 0 for r in conc}
    for r in conc:
        out["conc_errors"][r["engine"]] += int(r["errors"])
    rw = [r for r in conc if r["mode"] == "read+write"]
    out["rw_reads"] = sum(int(r["queries"]) for r in rw)
    out["rw_torn"] = sum(int(r["torn"]) for r in rw)
    out["rw_final_bad"] = sum(int(r["mismatches"]) for r in rw)
    out["rw_states_min"] = min((int(r["states_seen"]) for r in rw if r["states_seen"]), default=0)
    out["rw_writes"] = max((int(r["writes"]) for r in rw), default=0)
    out["rw_errors"] = defaultdict(int)
    for r in rw:
        out["rw_errors"][r["engine"]] += int(r["errors"])
    leak = _rd(raw / "servers_leak.csv")
    out["leak_rows"] = leak
    agg = defaultdict(lambda: [0, 0, 0])
    for r in leak:
        if r["probe"] in ("upstream_any_graph", "upstream_own_graph", "spatial_index_own_graph"):
            a = agg[(r["probe"], r["engine"])]
            a[0] += int(r["queries"] or 0)
            a[1] += int(r["exposing"] or 0) if r["probe"] == "upstream_any_graph" else int(r["hidden_ids"] or 0) > 0
            a[2] += int(r["hidden_ids"] or 0)
    out["leak_agg"] = dict(agg)
    out["graphs_listed"] = sorted({int(r["hidden_ids"]) for r in leak if r["probe"] == "named_graphs_listed"})
    out["index_probe"] = defaultdict(list)
    for r in leak:
        if r["probe"].startswith("inserted_found") or r["probe"] == "index_file_persisted":
            out["index_probe"][r["probe"]].append(int(r["hidden_ids"]))
    sp = _rd(raw / "servers_spacing.csv")
    spc = defaultdict(list)
    for r in sp:
        spc[(r["engine"], int(r["gap_ms"]))].append(_f(r["median_us"]))
    out["spacing"] = {k: _med(v) for k, v in spc.items()}
    ing = _rd(raw / "servers_ingest.csv")
    out["ingest"] = {(r["engine"], int(r["batch"])): r for r in ing}
    out["ingest_agree"] = all(r["agree"] == r["checked"] for r in ing)
    return out


def write_summaries(summ: Path, ras: dict, srv: dict, wcsv) -> None:
    if ras:
        wcsv(summ / "raster_runs_summary.csv", [dict(run=k, **v) for k, v in ras["runs"].items()])
    if srv:
        wcsv(summ / "servers_latency_summary.csv",
             [dict(dataset=d, engine=e, kind=k, **v) for (d, e, k), v in sorted(srv["warm"].items())])
        wcsv(summ / "servers_concurrency_summary.csv", [dict(r) for r in srv["conc"].values()])


def fig_servers(srv: dict, figdir: Path) -> None:
    if not srv:
        return
    fig, axes = plt.subplots(1, 2, figsize=(7.0, 2.4))
    ax = axes[0]
    ds = "eo_bavaria_2024"
    engs = [e for e in ENGINES if any((ds, e, k) in srv["warm"] for k in KINDS)]
    w = 0.8 / max(1, len(engs))
    for i, e in enumerate(engs):
        ys = [srv["warm"].get((ds, e, k), {}).get("median_us", np.nan) / 1000 for k in KINDS]
        ax.bar(np.arange(len(KINDS)) + i * w - 0.4 + w / 2, ys, w, label=ENGINE_LABEL[e])
    ax.set_yscale("log")
    ax.set_xticks(range(len(KINDS)))
    ax.set_xticklabels(KINDS, rotation=30, fontsize=6)
    ax.set_ylabel("warm median latency (ms)", fontsize=7)
    ax.set_title("(a) catalogue workload", fontsize=7)
    ax.tick_params(labelsize=6)
    ax.legend(fontsize=5, ncol=2, frameon=False)
    ax = axes[1]
    ds = "synthetic"
    for e in ["graph", "sql_file", "ox_embedded", "ox_server", "fuseki"]:
        pts = sorted((t, _f(r["qps"])) for (d, en, t, m), r in srv["conc"].items() if d == ds and en == e and m == "read")
        if pts:
            ax.plot([p[0] for p in pts], [p[1] for p in pts], marker="o", ms=3, label=ENGINE_LABEL[e])
    ax.set_xscale("log", base=2)
    ax.set_yscale("log")
    ax.set_xlabel("client threads", fontsize=7)
    ax.set_ylabel("queries per second", fontsize=7)
    ax.set_title("(b) mixed reads, synthetic seed 0", fontsize=7)
    ax.tick_params(labelsize=6)
    ax.legend(fontsize=5, frameon=False)
    fig.tight_layout()
    save(fig, figdir, "fig_servers")


# ------------------------------------------------------------------------------------------------ fragments
def _pc(x, d=1):
    return "n/a" if x != x else f"{100 * x:.{d}f}\\%"


def _n0(x):
    return f"{x:,.0f}".replace(",", "{,}")


def _ms(us):
    if us != us:
        return "n/a"
    if us >= 1000:
        return f"{us / 1000:,.1f}".replace(",", "{,}") + "\\,ms"
    return f"{us:,.0f}".replace(",", "{,}") + "\\,$\\mu$s"


def _mb(b):
    return f"{b / 2**20:,.1f}".replace(",", "{,}") + "\\,MiB"


def macros(M, ras: dict, srv: dict) -> None:
    if ras:
        kv, runs, imp = ras["kv"], ras["runs"], ras["impact"]
        M.set("rwFiles", kv[("inputs", "files")])
        M.set("rwInputKB", f"{int(kv[('inputs', 'bytes')]) / 1024:.0f}")
        M.set("rwItems", kv[("inputs", "items")])
        M.set("rwRetrieved", kv[("inputs", "retrieved")][:10])
        M.set("rwSteps", str(runs["R1"]["executed"]))
        M.set("rwExecs", _n0(int(kv[("evidence", "executions_observed")])))
        M.set("rwExecIds", _n0(ras["exec_ids"]))
        M.set("rwObservedRel", _n0(ras["evidence"]["observed"]))
        M.set("rwMetadataRel", _n0(ras["evidence"]["metadata"]))
        M.set("rwSyntheticRel", _n0(ras["evidence"]["synthetic"]))
        M.set("rwProducts", kv[("versions", "products")])
        M.set("rwProductVersions", kv[("versions", "product_versions")])
        for rid in ("R1", "R2", "R3", "R4"):
            r = runs[rid]
            n = rid[1]
            nm = {"1": "One", "2": "Two", "3": "Three", "4": "Four"}[n]
            M.set(f"rwRun{nm}Exec", str(r["executed"]))
            M.set(f"rwRun{nm}Reused", str(r["reused"]))
            M.set(f"rwRun{nm}New", str(r["new_versions"]))
            M.set(f"rwRun{nm}Ms", f"{r['ms']:.0f}")
            M.set(f"rwRun{nm}Ndvi", f"{r['ndvi_mean']:.4f}")
        two = imp["R2"]
        M.set("rwTwoPred", two["predicted_steps"])
        M.set("rwTwoUnchanged", two["executed_unchanged"])
        M.set("rwImpactExact", "all" if all(r["predicted_not_executed"] == r["executed_not_predicted"] == "0"
                                            for r in imp.values()) else "not all")
        M.set("rwImpactAgree", "all" if all(r["engines_agree"] == "1" for r in imp.values()) else "not all")
        M.set("rwDeterministic", "identical" if all(kv[(f"determinism:{r}", "pixel_digests_equal")] == "1"
                                                    and kv[(f"determinism:{r}", "file_digests_equal")] == "1"
                                                    for r in ("R1", "R2", "R3")) else "not identical")
        M.set("rwIncrementalEq", "equal" if all(kv[(f"determinism:{r}", "incremental_equals_scratch")] == "1"
                                                for r in ("R1", "R2", "R3")) else "not equal")
        M.set("rwNaiveNdvi", f"{float(kv[('offset', 'naive_ndvi_mean')]):.2f}")
        M.set("rwNaiveVeg", _pc(float(kv[("offset", "naive_veg_fraction")])))
        M.set("rwNaiveDiffer", kv[("offset", "naive_products_differing")])
        M.set("rwProvChecks", kv[("prov", "checks")])
        M.set("rwProvInstances", _n0(int(kv[("prov", "instances")])))
        M.set("rwProvViolations", kv[("prov", "violations")])
        M.set("rwProvRoundtrip", "matched" if kv[("prov", "roundtrip_match")] == "1" else "did not match")
        M.set("rwGraphNodes", kv[("graph", "nodes")])
        M.set("rwGraphEdges", kv[("graph", "edges")])
        M.set("rwQueries", _n0(ras["queries"]))
        M.set("rwQueriesAgree", "all" if ras["queries_agree"] else "not all")
        M.set("rwUpRestricted", _n0(ras["up_restricted"]))
        M.set("rwLeakNone", _n0(ras["leak_none"]))
        M.set("rwDivergeOut", _n0(ras["diverge_out"]))
        sw = ras["sw"]
        M.set("rwSoftware", f"rasterio {sw.get('rasterio')}, GDAL {sw.get('gdal')}, NumPy {sw.get('numpy')}")
    if srv:
        e = srv["env"]
        M.set("srvOxSha", e.get(("ox_server", "sha256"), "")[:12])
        M.set("srvFusekiSha", e.get(("fuseki", "sha256"), "")[:12])
        M.set("srvPinned", "match" if e.get(("ox_server", "pinned")) == "1" and e.get(("fuseki", "pinned")) == "1"
              else "do not match")
        M.set("srvJava", e.get(("fuseki", "java"), "").replace('"', "").replace("_", " "))
        M.set("srvHeap", e.get(("fuseki", "heap"), ""))
        M.set("srvListen", ", ".join(srv["listen"]))
        M.set("srvWarmRows", _n0(srv["n_warm"]))
        M.set("srvWarmAgree", _n0(srv["warm_agree"]))
        M.set("srvOracleChecked", _n0(srv["oracle_checked"]))
        M.set("srvOracleOk", _n0(srv["oracle_ok"]))
        M.set("srvLeaks", _n0(srv["leaks"]))
        M.set("srvFirstRows", _n0(srv["n_first"]))
        M.set("srvFirstAgree", "all" if srv["first_agree"] else "not all")
        for eng, nm in (("ox_server", "OxServer"), ("fuseki", "Fuseki"), ("ox_embedded", "OxEmb"), ("sql_file", "Sql")):
            r, n = srv["first_ratio0"].get(eng, (float("nan"), 0))
            M.set(f"srvFirst{nm}", f"{r:.1f}")
        for ds, dn in (("eo_bavaria_2024", "Eo"), ("synthetic", "Syn"), ("raster_observed", "Ras")):
            for eng, en in (("graph", "Graph"), ("sql_file", "Sql"), ("ox_embedded", "OxEmb"), ("ox_server", "OxServer"),
                            ("fuseki", "Fuseki"), ("fuseki_index", "FusekiIdx")):
                for k, kn in (("upstream", "Up"), ("downstream", "Down"), ("spatial", "Spat"), ("window", "Win"),
                              ("versions", "Ver"), ("stale", "Stale")):
                    v = srv["warm"].get((ds, eng, k))
                    if v:
                        M.set(f"srv{dn}{en}{kn}", _ms(v["median_us"]))
        ld = srv["load"]
        for ds, dn in (("eo_bavaria_2024", "Eo"), ("synthetic", "Syn")):
            seedkey = ds
            for eng, en in (("ox_server", "OxServer"), ("fuseki", "Fuseki"), ("ox_embedded", "OxEmb")):
                d = ld.get((seedkey, eng), {})
                if "bulk_load" in d:
                    M.set(f"srvLoad{dn}{en}", f"{_f(d['bulk_load']['seconds']):.1f}\\,s")
                    M.set(f"srvDisk{dn}{en}", _mb(_f(d["bulk_load"]["bytes_apparent"])))
                if "start" in d:
                    M.set(f"srvStart{dn}{en}", f"{_f(d['start']['seconds']):.1f}\\,s")
                if "after_queries" in d:
                    M.set(f"srvRss{dn}{en}", _mb(_f(d["after_queries"]["rss_kb"]) * 1024))
                if "bulk_load" in d and d["bulk_load"]["peak_rss_kb"]:
                    M.set(f"srvPeak{dn}{en}", _mb(_f(d["bulk_load"]["peak_rss_kb"]) * 1024))
            d = ld.get((seedkey, "sql_file"), {})
            if "ingest+commit" in d:
                M.set(f"srvDisk{dn}Sql", _mb(_f(d["ingest+commit"]["bytes_apparent"])))
            d = ld.get((seedkey, "graph"), {})
            if "python_heap" in d:
                M.set(f"srvHeap{dn}Graph", _mb(_f(d["python_heap"]["bytes_apparent"])))
            d = ld.get((seedkey, "nquads"), {})
            if "write" in d:
                M.set(f"srvQuads{dn}", _n0(_f(d["write"]["quads"])))
        conc = srv["conc"]
        for eng, en in (("graph", "Graph"), ("sql_file", "Sql"), ("ox_embedded", "OxEmb"), ("ox_server", "OxServer"),
                        ("fuseki", "Fuseki")):
            one, eight = conc.get(("synthetic", eng, 1, "read")), conc.get(("synthetic", eng, max(
                t for (d, e2, t, m) in conc if d == "synthetic" and e2 == eng and m == "read"), "read"))
            if one and eight:
                M.set(f"srvQps{en}One", _n0(_f(one["qps"])))
                M.set(f"srvQps{en}Max", _n0(_f(eight["qps"])))
                M.set(f"srvScale{en}", f"{_f(eight['qps']) / _f(one['qps']):.1f}")
        M.set("srvMaxThreads", str(max(t for (_d, _e, t, _m) in conc)))
        M.set("srvConcMismatch", _n0(srv["conc_mismatch"]))
        M.set("srvConcLeaks", _n0(srv["conc_leaks"]))
        M.set("srvConcGraphErrors", _n0(srv["conc_errors"].get("graph", 0)))
        M.set("srvRwReads", _n0(srv["rw_reads"]))
        M.set("srvRwTorn", _n0(srv["rw_torn"]))
        M.set("srvRwFinalBad", _n0(srv["rw_final_bad"]))
        M.set("srvRwStatesMin", _n0(srv["rw_states_min"]))
        M.set("srvRwWrites", _n0(srv["rw_writes"]))
        la = srv["leak_agg"]
        tot_q = sum(v[0] for (p, e2), v in la.items() if p == "upstream_any_graph")
        tot_x = sum(v[1] for (p, e2), v in la.items() if p == "upstream_any_graph")
        tot_h = sum(v[2] for (p, e2), v in la.items() if p == "upstream_any_graph")
        M.set("srvAnyQueries", _n0(tot_q))
        M.set("srvAnyExposing", _n0(tot_x))
        M.set("srvAnyHidden", _n0(tot_h))
        own = sum(v[2] for (p, e2), v in la.items() if p == "upstream_own_graph")
        M.set("srvOwnHidden", _n0(own))
        idx = sum(v[2] for (p, e2), v in la.items() if p == "spatial_index_own_graph")
        M.set("srvIndexOwnHidden", _n0(idx))
        M.set("srvGraphsListed", ", ".join(str(x) for x in srv["graphs_listed"]))
        ip = srv["index_probe"]

        def yesno(key):
            v = ip.get(key, [])
            return "always" if v and all(v) else ("never" if v and not any(v) else "sometimes")

        M.set("srvIdxFilter", yesno("inserted_found_filter"))
        M.set("srvIdxIndex", yesno("inserted_found_index"))
        M.set("srvIdxRestart", yesno("inserted_found_index_after_restart"))
        M.set("srvIdxRebuild", yesno("inserted_found_index_after_rebuild"))
        M.set("srvIdxProbes", str(len(ip.get("inserted_found_index", []))))
        ing = srv["ingest"]
        for eng, en in (("graph", "Graph"), ("sql_file", "Sql"), ("ox_embedded", "OxEmb"), ("ox_server", "OxServer"),
                        ("fuseki", "Fuseki")):
            for b, bn in ((1, "One"), (100, "Hundred"), (1000, "Thousand")):
                r = ing.get((eng, b))
                if r:
                    M.set(f"srvIng{en}{bn}", _ms(_f(r["per_event_us"])))
        M.set("srvIngAgree", "all" if srv["ingest_agree"] else "not all")
        M.set("srvIngEvents", _n0(_f(next(iter(ing.values()))["events"])) if ing else "0")
        for eng, en in (("ox_server", "OxServer"), ("fuseki", "Fuseki"), ("ox_embedded", "OxEmb"), ("sql_file", "Sql")):
            for gap, gn in ((0, "Burst"), (10, "Ten"), (200, "Idle")):
                v = srv["spacing"].get((eng, gap))
                if v is not None:
                    M.set(f"srvGap{en}{gn}", _ms(v))
        M.set("srvSpatialDisagree", _n0(srv["disagree"]))
        M.set("srvSpatialDisagreeEngines", ", ".join(srv["disagree_engines"]) or "none")


def tables(gd: Path, ras: dict, srv: dict) -> None:
    if ras:
        imp = ras["impact"]
        t = ["\\begin{table}[t]", "\\caption{Observed runs of the raster workflow. Executed and reused steps, steps "
             "whose output became a new product version, the steps predicted by a downstream query from the changed "
             "inputs over the provenance of the previous runs, wall time of the executed steps, and the mean NDVI of the "
             "area of interest.}", "\\label{tab:raster}", "\\centering\\footnotesize",
             "\\begin{tabular}{@{}lrrrrrr@{}}", "\\toprule",
             "Run & Executed & Reused & New ver. & Predicted & Time (ms) & NDVI \\\\", "\\midrule"]
        desc = {"R1": "R1 initial (03.01)", "R2": "R2 33UUP to 05.00", "R3": "R3 32UQU to 05.00", "R4": "R4 no change"}
        for rid, r in ras["runs"].items():
            pred = imp[rid]["predicted_steps"] if rid in imp else "--"
            t.append(f"{desc.get(rid, rid)} & {r['executed']} & {r['reused']} & {r['new_versions']} & {pred} & "
                     f"{r['ms']:.0f} & {r['ndvi_mean']:.4f} \\\\")
        t += ["\\bottomrule", "\\end{tabular}", "\\end{table}"]
        (gd / "tab_raster.tex").write_text("\n".join(t) + "\n")
    if srv:
        t = ["\\begin{table*}[t]", "\\caption{Warm median latency per query kind on the catalogue workload (Bavaria 2024), "
             "with upstream on the synthetic workload (three seeds pooled), and the paired ratio of the first query "
             "after (re)opening to the warm latency of the same query. All engines answer the same queries over the "
             "same data; the SPARQL engines receive identical query text. Spatial on Oxigraph: closure in SPARQL, "
             "footprint test in the client. Window on Oxigraph: all geometries of the view fetched and tested in the "
             "client. First/warm does not control the operating-system page cache.}", "\\label{tab:servers}",
             "\\centering\\footnotesize", "\\begin{tabular}{@{}lrrrrrrrr@{}}", "\\toprule",
             "Engine & Up & Down & Versions & Stale & Spatial & Window & Up (synth.) & First/warm \\\\", "\\midrule"]
        for e in ENGINES:
            cells = []
            for k in KINDS:
                v = srv["warm"].get(("eo_bavaria_2024", e, k))
                cells.append(_ms(v["median_us"]) if v else "--")
            v = srv["warm"].get(("synthetic", e, "upstream"))
            cells.append(_ms(v["median_us"]) if v else "--")
            fr = srv["first_ratio0"].get(e)
            cells.append(f"{fr[0]:.1f}" if fr and fr[0] == fr[0] else "--")
            t.append(f"{ENGINE_LABEL[e]} & " + " & ".join(cells) + " \\\\")
        t += ["\\bottomrule", "\\end{tabular}", "\\end{table*}"]
        (gd / "tab_servers.tex").write_text("\n".join(t) + "\n")
        cost = ["\\begin{table}[t]", "\\caption{Loading, disk and memory per engine. Load: bulk load of the shared "
                "N-Quads file (SQLite: ingest and commit of the events). Start: process start until the first query "
                "answers (Fuseki builds its spatial index here). Disk: apparent bytes of the data directory. RSS: resident "
                "set size of the server process after the query phase; for the graph store, Python heap of the loaded "
                "store (tracemalloc). Synthetic: seed 0.}", "\\label{tab:srvcost}", "\\centering\\footnotesize",
                "\\begin{tabular}{@{}llrrrr@{}}", "\\toprule", "Data & Engine & Load & Start & Disk & RSS \\\\",
                "\\midrule"]
        ld = srv["load"]
        for ds, dn in (("eo_bavaria_2024", "Catalogue"), ("synthetic", "Synthetic"), ("raster_observed", "Raster")):
            first = True
            for eng, stage in (("graph", "python_heap"), ("sql_file", "ingest+commit"), ("ox_embedded", "bulk_load"),
                               ("ox_server", "bulk_load"), ("fuseki", "bulk_load")):
                d = ld.get((ds, eng), {})
                if stage not in d:
                    continue
                b = d[stage]
                load_s = "--" if eng == "graph" else f"{_f(b['seconds']):.2f}\\,s"
                start = f"{_f(d['start']['seconds']):.1f}\\,s" if "start" in d else "--"
                disk = "--" if eng == "graph" else _mb(_f(b["bytes_apparent"]))
                if eng == "graph":
                    rss = _mb(_f(b["bytes_apparent"]))
                elif "after_queries" in d:
                    rss = _mb(_f(d["after_queries"]["rss_kb"]) * 1024)
                else:
                    rss = "--"
                cost.append(f"{dn if first else ''} & {ENGINE_LABEL[eng]} & {load_s} & {start} & {disk} & {rss} \\\\")
                first = False
        cost += ["\\bottomrule", "\\end{tabular}", "\\end{table}"]
        (gd / "tab_srvcost.tex").write_text("\n".join(cost) + "\n")
        conc = srv["conc"]
        threads = sorted({t for (_d, _e, t, m) in conc if m == "read"})
        c = ["\\begin{table}[t]", "\\caption{Mixed read throughput (queries per second) by client threads, and "
             "readers racing a writer (four readers, one writer committing batches of five new versions): reads, torn "
             "reads (an answer that is not the closure after a whole number of batches) and distinct states seen. "
             "Synthetic workload, seed 0. Every read returned the reference answer.}", "\\label{tab:conc}",
             "\\centering\\footnotesize", "\\begin{tabular}{@{}l" + "r" * len(threads) + "rrr@{}}", "\\toprule",
             "Engine & " + " & ".join(f"{t} thr." for t in threads) + " & Reads & Torn & States \\\\", "\\midrule"]
        for e in ["graph", "sql_file", "ox_embedded", "ox_server", "fuseki"]:
            cells = [_n0(_f(conc[("synthetic", e, t, "read")]["qps"])) if ("synthetic", e, t, "read") in conc else "--"
                     for t in threads]
            rwr = next((r for (d, en, t, m), r in conc.items() if d == "synthetic" and en == e and m == "read+write"), None)
            cells += [_n0(_f(rwr["queries"])), rwr["torn"], rwr["states_seen"]] if rwr else ["--"] * 3
            c.append(f"{ENGINE_LABEL[e]} & " + " & ".join(cells) + " \\\\")
        c += ["\\bottomrule", "\\end{tabular}", "\\end{table}"]
        (gd / "tab_conc.tex").write_text("\n".join(c) + "\n")


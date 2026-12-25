"""Summaries and figures for the fairness, spatial, A1, declassification and Earth-observation experiments."""

from __future__ import annotations

import math
from collections import defaultdict
from pathlib import Path

import numpy as np

from .report import KIND_COLOR, fl, plt, rd, save
from .stats import bootstrap_ci, cluster_ratio_ci, pct, zero_failure_upper


def _seed_means(rows, key_fn, val_fn):
    d = defaultdict(lambda: defaultdict(list))
    for r in rows:
        d[key_fn(r)][r["seed"]].append(val_fn(r))
    return d


# ------------------------------------------------------------------------------------ fairness
FAIR_RATIOS = [("path", "sql_materialize_all", "sql_early_stop"), ("path", "sql_early_stop", "graph"),
               ("path", "sql_materialize_all", "graph"), ("upstream", "sql_two_pass", "sql_one_pass"),
               ("upstream", "sql_one_pass", "graph"), ("upstream", "sql_two_pass", "graph"),
               ("upstream_1hop", "sql_two_pass", "sql_one_pass"), ("upstream_1hop", "sql_one_pass", "graph"),
               ("upstream_1hop", "sql_two_pass", "graph")]


def summarize_fairness(raw: Path) -> tuple[list[dict], list[dict]]:
    p = raw / "fairness.csv"
    if not p.exists():
        return [], []
    rows = rd(p)
    d = _seed_means(rows, lambda r: (r["cfg"], r["kind"], r["variant"]), lambda r: float(r["lat_us"]))
    lat = []
    for (cfg, kind, var), by_seed in sorted(d.items()):
        m, lo, hi = bootstrap_ci([float(np.mean(v)) for v in by_seed.values()])
        lat.append(dict(cfg=cfg, kind=kind, variant=var, mean_us=m, ci_lo_us=lo, ci_hi_us=hi, n_seeds=len(by_seed),
                        agree_rate=float(np.mean([int(r["agree"]) for r in rows if (r["cfg"], r["kind"], r["variant"])
                                                  == (cfg, kind, var)]))))
    ratios = []
    for cfg in sorted({k[0] for k in d}):
        for kind, a, b in FAIR_RATIOS:
            da, db = d.get((cfg, kind, a)), d.get((cfg, kind, b))
            if not da or not db:
                continue
            rr = [float(np.mean(da[s])) / float(np.mean(db[s])) for s in sorted(da) if s in db]
            m, lo, hi = bootstrap_ci(rr)
            ratios.append(dict(cfg=cfg, kind=kind, num=a, den=b, ratio=m, ci_lo=lo, ci_hi=hi))
    return lat, ratios


# ------------------------------------------------------------------------------------ spatial (planar)
def summarize_spatial(raw: Path) -> tuple[list[dict], list[dict]]:
    p = raw / "spatial.csv"
    if not p.exists():
        return [], []
    rows = rd(p)
    grp = defaultdict(list)
    for r in rows:
        grp[(r["cfg"], r["mode"], float(r["window_frac"]), r["engine"])].append(r)
    out = []
    for (cfg, mode, wf, eng), rs in sorted(grp.items()):
        by = defaultdict(list)
        for r in rs:
            by[r["seed"]].append(float(r["lat_us"]))
        m, lo, hi = bootstrap_ci([float(np.mean(v)) for v in by.values()])
        out.append(dict(cfg=cfg, mode=mode, window_frac=wf, engine=eng, mean_us=m, ci_lo_us=lo, ci_hi_us=hi,
                        p50_us=pct([float(r["lat_us"]) for r in rs], 50), mean_size=float(np.mean([float(r["size"]) for r in rs])),
                        mean_closure=float(np.mean([float(r["closure"]) for r in rs])),
                        empty_rate=float(np.mean([int(r["size"]) == 0 for r in rs])),
                        agree_rate=float(np.mean([int(r["agree"]) for r in rs])), n_seeds=len(by)))
    ratios = []
    byk = defaultdict(dict)
    for r in out:
        byk[(r["cfg"], r["mode"], r["window_frac"])][r["engine"]] = r
    seedd = _seed_means(rows, lambda r: (r["cfg"], r["mode"], float(r["window_frac"]), r["engine"]),
                        lambda r: float(r["lat_us"]))
    for (cfg, mode, wf), e in sorted(byk.items()):
        for num, den in (("sql_window_first", "sql_closure_first"), ("sql_closure_first", "graph"),
                         ("sql_window_first", "graph")):
            a, b = seedd[(cfg, mode, wf, num)], seedd[(cfg, mode, wf, den)]
            rr = [float(np.mean(a[s])) / float(np.mean(b[s])) for s in sorted(a)]
            m, lo, hi = bootstrap_ci(rr)
            ratios.append(dict(cfg=cfg, mode=mode, window_frac=wf, num=num, den=den, ratio=m, ci_lo=lo, ci_hi=hi))
    return out, ratios


# ------------------------------------------------------------------------------------ declassification, A1
def summarize_declass(raw: Path) -> list[dict]:
    p = raw / "declass.csv"
    if not p.exists():
        return []
    grp = defaultdict(list)
    for r in rd(p):
        grp[(float(r["p_restricted"]), float(r["p_declass"]), r["principal"])].append(r)
    out = []
    for (pr, pd, pn), rs in sorted(grp.items()):
        row = dict(p_restricted=pr, p_declass=pd, principal=pn, n_queries=len(rs),
                   visible_frac=float(np.mean([float(r["visible_frac"]) for r in rs])),
                   realized_level2=float(np.mean([float(r["realized_level2"]) for r in rs])))
        for key in ("hidden", "none_div", "out_div"):
            by = defaultdict(list)
            for r in rs:
                by[r["seed"]].append(int(r[key]))
            m, lo, hi = bootstrap_ci([float(np.mean(v)) for v in by.values()])
            row[key], row[key + "_lo"], row[key + "_hi"] = m, lo, hi
        out.append(row)
    return out


def summarize_a1(raw: Path) -> list[dict]:
    p = raw / "a1.csv"
    if not p.exists():
        return []
    grp = defaultdict(list)
    for r in rd(p):
        grp[(float(r["p_violate"]), r["principal"])].append(r)
    out = []
    for (pv, pn), rs in sorted(grp.items()):
        row = dict(p_violate=pv, principal=pn, n_queries=sum(int(r["queries"]) for r in rs),
                   violating_share=float(np.mean([int(r["violating_edges"]) / int(r["lineage_edges"]) for r in rs])),
                   stores_agree=float(np.mean([int(r["stores_agree"]) == int(r["queries"]) for r in rs])))
        for key in ("changed", "changed_flag", "changed_set"):
            vals = [int(r[key]) / int(r["queries"]) for r in rs if int(r["queries"])]
            m, lo, hi = bootstrap_ci(vals)
            row[key], row[key + "_lo"], row[key + "_hi"] = m, lo, hi
        out.append(row)
    return out


# ------------------------------------------------------------------------------------ Earth-observation
def summarize_callcost(raw: Path) -> dict:
    if not (raw / "callcost.csv").exists():
        return {}
    by = defaultdict(lambda: defaultdict(list))
    for r in rd(raw / "callcost.csv"):
        by[r["engine"]][int(r["seed"])].append(float(r["lat_us"]))
    seed_mean = {e: [float(np.mean(v)) for _, v in sorted(d.items())] for e, d in by.items()}
    out = {e: bootstrap_ci(v) for e, v in seed_mean.items()}
    ratio = {}
    for e in ("sql_memory", "sql_file", "sqlite_select_1", "sqlite_indexed_lookup"):
        ratio[e] = bootstrap_ci([a / b for a, b in zip(seed_mean[e], seed_mean["graph"])])
    return dict(lat=out, ratio_to_graph=ratio, n_seeds=len(seed_mean["graph"]))


def summarize_eo(raw: Path) -> dict:
    if not (raw / "eo_workload.csv").exists():
        return {}
    wl = {(r["group"], r["key"]): float(r["value"]) for r in rd(raw / "eo_workload.csv")}
    qrows = rd(raw / "eo_queries.csv")
    grp = defaultdict(list)
    for r in qrows:
        grp[(r["kind"], r["source_plevel"], r["engine"])].append(r)
    qs = {}
    for k, rs in sorted(grp.items()):
        lats = [float(r["lat_us"]) for r in rs]
        m, lo, hi = bootstrap_ci(lats)
        qs[k] = dict(mean_us=m, lo=lo, hi=hi, p50=pct(lats, 50), size=float(np.mean([float(r["size"]) for r in rs])),
                     agree=float(np.mean([int(r["agree"]) for r in rs])), n=len(rs))
    sp = defaultdict(list)
    sprows = rd(raw / "eo_spatial.csv")
    for r in sprows:
        sp[(r["crs"], float(r["half_km"]))].append(r)
    spat = {}
    for k, rs in sorted(sp.items()):
        def mean(key):
            return float(np.mean([float(r[key]) for r in rs]))

        ex, bb = mean("n_exact"), mean("n_bbox")
        spat[k] = dict(n=len(rs), closure=mean("closure"), exact=ex, bbox=bb, native=mean("n_native"),
                       bbox_fp=(bb - ex) / bb if bb else 0.0, bbox_over=(bb / ex - 1.0) if ex else 0.0,
                       other_crs=mean("exact_other_crs") / ex if ex else 0.0, native_fp=mean("native_fp"), native_fn=mean("native_fn"),
                       fp_rate=mean("native_fp") / max(mean("n_native"), 1e-9), fn_rate=mean("native_fn") / max(ex, 1e-9),
                       agree=mean("engines_agree"), oracle=mean("oracle_ok"), lat_graph=mean("lat_graph_us"),
                       lat_window=mean("lat_window_first_us"), lat_closure=mean("lat_closure_first_us"),
                       pair=[int(r["crs_pair_equal"]) for r in rs if r["crs_pair_equal"] != ""],
                       over_ci=cluster_ratio_ci([float(r["n_bbox"]) - float(r["n_exact"]) for r in rs],
                                                [float(r["n_exact"]) for r in rs], [(r["center"], r["qi"]) for r in rs]),
                       n_pairs=len({(r["center"], r["qi"]) for r in rs}),
                       n_distinct=len({(r["center"], r["exact_digest"]) for r in rs}))
    pol = defaultdict(list)
    for r in rd(raw / "eo_policy.csv"):
        pol[r["principal"]].append(r)
    polsum = {}
    for k, rs in sorted(pol.items()):
        polsum[k] = dict(n=len(rs), visible=float(rs[0]["visible_frac"]),
                         oracle=float(np.mean([int(r["oracle_ok"]) for r in rs])),
                         hidden=float(np.mean([int(r["hidden"]) for r in rs])),
                         none_div=float(np.mean([int(r["none_div"]) for r in rs])),
                         out_div=float(np.mean([int(r["out_div"]) for r in rs])),
                         enforced=float(np.mean([float(r["enforced"]) for r in rs])),
                         none_extra=float(np.mean([float(r["none_extra"]) for r in rs])),
                         out_extra=float(np.mean([float(r["out_extra"]) for r in rs])),
                         mut=int(sum(int(r["mut_changed"]) for r in rs)))
    prov = {(r["dataset"], r["metric"]): float(r["value"]) for r in rd(raw / "eo_prov.csv")}
    base = defaultdict(dict)
    for r in rd(raw / "eo_baseline.csv"):
        base[r["principal"]][r["plevel"]] = dict(impacted=int(r["impacted"]), total=int(r["total"]),
                                                 asset_level=int(r["asset_level"]), inputs=int(r["changed_inputs"]),
                                                 agree=int(r["stores_agree"]), oracle=int(r["oracle_ok"]),
                                                 lat_graph=float(r["lat_graph_us"]), lat_sql=float(r["lat_sql_us"]))
    pairs = {(r["center"], r["qi"]) for r in sprows}
    distinct = {(r["crs"], r["half_km"], r["center"], r["exact_digest"]) for r in sprows}
    sp_design = dict(rows=len(sprows), pairs=len(pairs), cells=len(sp),
                     distinct_answers=len(distinct),
                     disagree_pairs=len({(r["center"], r["qi"]) for r in sprows
                                         if int(r["engines_agree"]) == 0 or int(r["oracle_ok"]) == 0}),
                     upper=zero_failure_upper(len(pairs)))
    repro = {}
    if (raw / "eo_reprocessing.csv").exists():
        repro["rows"] = {(r["group"], r["key"]): r["value"] for r in rd(raw / "eo_reprocessing.csv")}
        repro["cases"] = rd(raw / "eo_reprocessing_cases.csv")
    return dict(workload=wl, queries=qs, spatial=spat, sp_design=sp_design, repro=repro, policy=polsum, prov=prov, baseline=dict(base))


# ------------------------------------------------------------------------------------ figures
def fig_spatial_new(sp, figdir):
    fig, axes = plt.subplots(1, 2, figsize=(7.1, 2.0), sharey=True)
    styles = {"graph": ("-", "o"), "sql_closure_first": ("--", "s"), "sql_window_first": (":", "^")}
    for ax, cfg in zip(axes, ("base", "deep")):
        for eng, (ls, mk) in styles.items():
            rs = sorted([r for r in sp if r["cfg"] == cfg and r["mode"] == "anchored" and r["engine"] == eng],
                        key=lambda r: r["window_frac"])
            if not rs:
                continue
            ax.errorbar([r["window_frac"] for r in rs], [r["mean_us"] for r in rs],
                        yerr=[[r["mean_us"] - r["ci_lo_us"] for r in rs], [r["ci_hi_us"] - r["mean_us"] for r in rs]],
                        ls=ls, marker=mk, capsize=1.5, label=eng.replace("_", " "))
        cl = [r["mean_closure"] for r in sp if r["cfg"] == cfg and r["mode"] == "anchored" and r["engine"] == "graph"]
        ax.set_title(f"{'base' if cfg == 'base' else 'deep, high fan-in'} workflow (mean closure {np.mean(cl):.0f})")
        ax.set_xscale("log")
        ax.set_yscale("log")
        ax.set_xlabel("window / plane area")
    axes[0].set_ylabel("mean latency (µs)")
    axes[0].legend(frameon=False, fontsize=5.5)
    fig.tight_layout()
    save(fig, figdir, "fig_spatial")


def fig_sweeps(declass, a1, pred, figdir):
    fig, axes = plt.subplots(1, 3, figsize=(7.1, 2.5))
    ax = axes[0]
    top = max(r["p_restricted"] for r in declass)
    for pn, ls in (("L1", "-"), ("L0", "--")):
        rs = sorted([r for r in declass if r["principal"] == pn and r["p_restricted"] == top],
                    key=lambda r: r["p_declass"])
        for key, col, lab in (("hidden", "#d62728", "hidden id returned"), ("none_div", "#1f77b4", "no filter differs"),
                              ("out_div", "#2ca02c", "output filter differs")):
            ax.errorbar([r["p_declass"] for r in rs], [r[key] for r in rs],
                        yerr=[[r[key] - r[key + "_lo"] for r in rs], [r[key + "_hi"] - r[key] for r in rs]], ls=ls,
                        marker="o", color=col, capsize=1.2, label=lab if pn == "L1" else None)
    ax.set_xlabel("declassification probability")
    ax.set_ylabel("share of upstream queries")
    ax.set_title("(a) declassification\n(solid L1, dashed L0)", fontsize=7)
    ax.legend(frameon=False, fontsize=5, loc="upper center", bbox_to_anchor=(0.5, -0.3), ncol=2)
    ax = axes[1]
    for pn, ls in (("L0", "-"), ("L1", "--"), ("L2", ":")):
        rs = sorted([r for r in a1 if r["principal"] == pn], key=lambda r: r["p_violate"])
        ax.errorbar([r["p_violate"] for r in rs], [r["changed"] for r in rs],
                    yerr=[[r["changed"] - r["changed_lo"] for r in rs], [r["changed_hi"] - r["changed"] for r in rs]],
                    ls=ls, marker="o", capsize=1.2, label=pn)
    ax.set_xlabel("share of used-edges\nlabelled below the input")
    ax.set_ylabel("answers changed by\ndeleting hidden events")
    ax.set_title("(b) A1 violations", fontsize=7)
    ax.legend(frameon=False, fontsize=5.5)
    ax = axes[2]
    labs = ["graph up", "graph down", "SQLite up", "SQLite down"]
    keys = [("graph", "upstream"), ("graph", "downstream"), ("sql", "upstream"), ("sql", "downstream")]
    w = 0.38
    for j, (var, lab) in enumerate((("root", "labels checked"), ("compartment_checked", "+ compartment clause"))):
        vals = [next(r for r in pred if (r["engine"], r["kind"], r["variant"]) == (e, k, var)) for e, k in keys]
        ax.bar(np.arange(4) + (j - 0.5) * w, [v["ratio"] for v in vals], w,
               yerr=[[v["ratio"] - v["ratio_lo"] for v in vals], [v["ratio_hi"] - v["ratio"] for v in vals]],
               capsize=1.5, label=lab)
    ax.axhline(1.0, color="k", lw=0.6)
    ax.set_xticks(range(4))
    ax.set_xticklabels(labs, rotation=20, ha="right")
    ax.set_ylabel("latency / unlabelled traversal")
    ax.set_title("(c) cost of enforcement", fontsize=7)
    ax.legend(frameon=False, fontsize=5.5, loc="upper center", bbox_to_anchor=(0.5, -0.38), ncol=2)
    fig.tight_layout()
    save(fig, figdir, "fig_sweeps")


def fig_eo(workload, eo_sum, figdir):
    from matplotlib.patches import Polygon as MplPoly

    from .. import geo
    from ..eo import RESTRICTED_ZONE, window_around

    fig, axs = plt.subplots(2, 2, figsize=(7.1, 6.2), gridspec_kw={"hspace": 0.8, "wspace": 0.32})
    axes = [axs[0, 0], axs[0, 1], axs[1, 0], axs[1, 1]]
    ax = axes[0]
    for e in workload.events:
        o = e["out"]
        if o["plevel"] == "L2A" and 150 <= e["ts"] < 180:
            ax.add_patch(MplPoly(o["geom"], closed=True, fc="#1f77b4" if o["crs"].endswith("32") else "#ff7f0e",
                                 ec="none", alpha=0.18))
        if o["plevel"] == "L2SP" and 150 <= e["ts"] < 190:
            ax.add_patch(MplPoly(o["geom"], closed=True, fc="none", ec="#555", lw=0.4))
    ax.add_patch(MplPoly(geo.rect_ring(*RESTRICTED_ZONE), closed=True, fc="#d62728", alpha=0.35, ec="#d62728", lw=0.6))
    for crs, col, ls in (("EPSG:4326", "k", "-"), ("EPSG:32632", "#2ca02c", "--"), ("EPSG:32633", "#9467bd", ":")):
        ring = geo.window_ring(window_around(11.576, 48.137, 25, crs), crs)
        ax.add_patch(MplPoly(ring, closed=True, fc="none", ec=col, lw=1.1, ls=ls))
    handles = [("#1f77b4", 4, 0.3, "-", "S2 L2A tile, UTM 32"), ("#ff7f0e", 4, 0.3, "-", "S2 L2A tile, UTM 33"),
               ("#555", 0.6, 1, "-", "Landsat L2 scene"), ("#d62728", 4, 0.4, "-", "restricted zone"),
               ("k", 1.1, 1, "-", "window, EPSG:4326"), ("#2ca02c", 1.1, 1, "--", "window, EPSG:32632"),
               ("#9467bd", 1.1, 1, ":", "window, EPSG:32633")]
    for col, lw, al, ls, lab in handles:
        ax.plot([], [], color=col, lw=lw, alpha=al, ls=ls, label=lab)
    ax.set_xlim(10.0, 13.6)
    ax.set_ylim(46.7, 49.0)
    ax.set_xlabel("longitude")
    ax.set_ylabel("latitude")
    ax.set_title("(a) footprints, days 150-180;\nthree 50 km windows in different CRSs", fontsize=7)
    ax.legend(frameon=False, fontsize=6, loc="upper center", bbox_to_anchor=(0.5, -0.2), ncol=2)
    ax = axes[1]
    order = ["L0", "L1C", "L2A", "L1TP", "L1GT", "L2SP", "L3", "L3-LC", "L4"]
    vals = [workload.stats["by_level"].get(k, 0) for k in order]
    observed = {"L0", "L1C", "L2A", "L1TP", "L1GT", "L2SP"}
    ax.barh(range(len(order)), vals, color=["#4c78a8" if k in observed else "#bbbbbb" for k in order],
            hatch=None)
    for i, k in enumerate(order):
        if k not in observed:
            ax.patches[i].set_hatch("///")
            ax.patches[i].set_edgecolor("#777")
    ax.set_yticks(range(len(order)))
    ax.set_yticklabels(order)
    ax.invert_yaxis()
    ax.set_xscale("log")
    ax.set_xticks([100, 300, 1000])
    ax.set_xticklabels(["100", "300", "1000"])
    ax.minorticks_off()
    ax.set_xlabel("versions")
    ax.set_title("(b) versions per level\n(blue: catalogue records; hatched: modeled)", fontsize=7)
    kms = sorted({k[1] for k in eo_sum["spatial"]})
    ax = axes[2]
    est = [eo_sum["spatial"][("EPSG:4326", k)]["over_ci"] for k in kms]
    xs = np.arange(len(kms))
    ax.bar(xs, [100 * e[0] for e in est], 0.55, color="#4c78a8",
           yerr=[[100 * (e[0] - e[1]) for e in est], [100 * (e[2] - e[0]) for e in est]], capsize=3, ecolor="#333")
    ax.set_xticks(xs)
    ax.set_xticklabels([f"{2 * k:g}" for k in kms])
    ax.set_xlabel("window side (km)")
    ax.set_ylabel("extra hits of reprojected box (%)")
    ax.set_title("(c) box against exact predicate\n(95% CI over centre/map pairs)", fontsize=7)
    ax = axes[3]
    groups = ["EPSG:4326", "EPSG:3857", "EPSG:32632", "EPSG:32633"]
    km = kms[1] if len(kms) > 1 else kms[0]
    oth = [100 * eo_sum["spatial"][(c, km)]["other_crs"] for c in groups]
    ax.bar(np.arange(4), oth, 0.55, color="#f58518")
    ax.set_xticks(range(4))
    ax.set_xticklabels([c.replace("EPSG:", "") for c in groups])
    ax.set_xlabel("window CRS (EPSG)")
    ax.set_ylabel("exact hits in another CRS (%)")
    ax.set_ylim(0, 105)
    ax.set_title(f"(d) {2 * km:g} km windows: products whose\nnative CRS differs from the window's", fontsize=7)
    save(fig, figdir, "fig_eo")


_ = (math, fl, KIND_COLOR)

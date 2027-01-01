"""Summaries (with bootstrap CIs), figures and LaTeX fragments, all derived from results/raw/*.csv."""

from __future__ import annotations

import csv
import json
import math
from collections import defaultdict
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402
from matplotlib.patches import FancyArrowPatch, FancyBboxPatch  # noqa: E402

from .stats import bootstrap_ci, pct  # noqa: E402

KIND_LABEL = {"upstream": "upstream provenance", "downstream": "downstream impact", "path": "dependency path",
              "compare": "version comparison", "spatial": "spatially constrained"}
KIND_COLOR = {"upstream": "#1f77b4", "downstream": "#d62728", "path": "#2ca02c", "compare": "#9467bd",
              "spatial": "#ff7f0e"}
plt.rcParams.update({"font.size": 7, "axes.titlesize": 7.5, "axes.labelsize": 7, "legend.fontsize": 6,
                     "xtick.labelsize": 6.5, "ytick.labelsize": 6.5, "lines.linewidth": 1.1,
                     "lines.markersize": 3.2, "axes.grid": True, "grid.alpha": 0.25, "figure.dpi": 150,
                     "pdf.fonttype": 42})


def rd(path: Path) -> list[dict]:
    with open(path) as f:
        return list(csv.DictReader(f))


def fl(x) -> float:
    return float("nan") if x in ("", None) else float(x)


def nanmean_ci(vals):
    v = [x for x in vals if not math.isnan(x)]
    return bootstrap_ci(v) if v else (float("nan"),) * 3


def wcsv(path: Path, rows: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    if not rows:
        return
    keys: list[str] = []
    for r in rows:
        keys.extend(k for k in r if k not in keys)
    with open(path, "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=keys, restval="")
        w.writeheader()
        w.writerows(rows)


# ------------------------------------------------------------------------------------ summaries
def summarize_latency(raw: Path, names: list[str]) -> list[dict]:
    out = []
    for name in names:
        p = raw / f"{name}.csv"
        if not p.exists():
            continue
        groups = defaultdict(list)
        for r in rd(p):
            groups[(r["exp"], r["param"], float(r["value"]), r["engine"], r["kind"])].append(r)
        for (exp, param, val, eng, kind), rows in sorted(groups.items()):
            by_seed = defaultdict(list)
            for r in rows:
                by_seed[r["seed"]].append(float(r["lat_us"]))
            means = [float(np.mean(v)) for v in by_seed.values()]
            m, lo, hi = bootstrap_ci(means)
            lats = [float(r["lat_us"]) for r in rows]
            sizes = [float(r["size"]) for r in rows]
            out.append(dict(exp=exp, param=param, value=val, engine=eng, kind=kind, n_seeds=len(by_seed),
                            n_queries=len(rows), mean_us=m, ci_lo_us=lo, ci_hi_us=hi, p50_us=pct(lats, 50),
                            p95_us=pct(lats, 95), p99_us=pct(lats, 99), mean_result_size=float(np.mean(sizes)),
                            agree_rate=float(np.mean([int(r["agree"]) for r in rows]))))
    return out


def summarize_speedup(raw: Path, names: list[str]) -> list[dict]:
    out = []
    for name in names:
        p = raw / f"{name}.csv"
        if not p.exists():
            continue
        acc = defaultdict(lambda: defaultdict(list))
        for r in rd(p):
            acc[(r["exp"], float(r["value"]), r["kind"])][(r["seed"], r["engine"])].append(float(r["lat_us"]))
        for (exp, val, kind), d in sorted(acc.items()):
            seeds = sorted({s for s, _ in d})
            engs = sorted({e for _, e in d})
            if "sql" in engs and "graph" in engs:
                ratios = [np.mean(d[(s, "sql")]) / np.mean(d[(s, "graph")]) for s in seeds]
                m, lo, hi = bootstrap_ci(ratios)
                out.append(dict(exp=exp, value=val, kind=kind, ratio_sql_over_graph=m, ci_lo=lo, ci_hi=hi))
    return out


def summarize_policy(raw: Path) -> tuple[list[dict], dict]:
    rows = rd(raw / "policy.csv")
    groups = defaultdict(list)
    for r in rows:
        groups[(float(r["p_restricted"]), r["principal"])].append(r)
    out = []
    for (pr, pn), rs in sorted(groups.items()):
        def per_seed(fn, kinds):
            d = defaultdict(list)
            for r in rs:
                if r["kind"] in kinds and r[fn] != "":
                    d[r["seed"]].append(float(r[fn]))
            return d

        def rate(fn, kinds, thresh=False):
            d = per_seed(fn, kinds)
            vals = [float(np.mean([(1.0 if x > 0 else 0.0) if thresh else x for x in v])) for v in d.values()]
            return bootstrap_ci(vals)

        vis = bootstrap_ci([float(np.mean([float(r["visible_frac"]) for r in rs if r["seed"] == s]))
                            for s in sorted({r["seed"] for r in rs})])
        up = [r for r in rs if r["kind"] == "upstream"]
        lat_g = bootstrap_ci([float(np.mean([float(r["lat_graph_us"]) for r in up if r["seed"] == s]))
                              for s in sorted({r["seed"] for r in up})])
        lat_s = bootstrap_ci([float(np.mean([float(r["lat_sql_us"]) for r in up if r["seed"] == s]))
                              for s in sorted({r["seed"] for r in up})])
        lat_v = bootstrap_ci([float(np.mean([float(r["lat_view_us"]) for r in up if r["seed"] == s]))
                              for s in sorted({r["seed"] for r in up})])
        build = bootstrap_ci([float(np.mean([float(r["view_build_ms"]) for r in rs if r["seed"] == s]))
                              for s in sorted({r["seed"] for r in rs})])
        row = dict(p_restricted=pr, principal=pn, n_queries=len(rs), visible_frac=vis[0], visible_lo=vis[1],
                   visible_hi=vis[2], upstream_view_us=lat_v[0], view_build_ms=build[0],
                   view_ok_rate=float(np.mean([int(r["view_ok"]) for r in rs])),
                   oracle_ok_rate=float(np.mean([int(r["oracle_ok"]) for r in rs])),
                   upstream_size=float(np.mean([float(r["size"]) for r in up])) if up else float("nan"),
                   upstream_graph_us=lat_g[0], upstream_sql_us=lat_s[0])
        for key, fn, kinds, th in (("naive_hidden_rate", "n_hidden_ancestors", ("upstream",), True),
                                   ("naive_none_leak_rate", "none_extra", ("upstream",), True),
                                   ("naive_output_leak_rate", "out_extra", ("upstream",), True),
                                   ("naive_none_extra_nodes", "none_extra", ("upstream",), False),
                                   ("naive_output_extra_nodes", "out_extra", ("upstream",), False),
                                   ("naive_none_count_leak_rate", "none_count_leak", ("upstream",), False),
                                   ("naive_output_count_leak_rate", "out_count_leak", ("upstream",), False),
                                   ("naive_path_leak_rate", "path_naive_leak", ("path",), False)):
            m, lo, hi = rate(fn, kinds, th)
            row[key] = m
            row[key + "_lo"] = lo
            row[key + "_hi"] = hi
        out.append(row)
    total = dict(queries=len(rows), oracle_ok=sum(int(r["oracle_ok"]) for r in rows),
                 upstream_queries=sum(1 for r in rows if r["kind"] == "upstream"),
                 hidden_nonempty=sum(1 for r in rows if r["kind"] == "upstream" and r["n_hidden_ancestors"] not in ("", "0")),
                 view_ok=sum(int(r["view_ok"]) for r in rows))
    nt = [r for r in rows if float(r["visible_frac"]) < 1.0]
    total.update(nontrivial=len(nt), nontrivial_ok=sum(int(r["oracle_ok"]) for r in nt),
                 upstream_nontrivial=sum(1 for r in nt if r["kind"] == "upstream"),
                 hidden_nonempty_nontrivial=sum(1 for r in nt if r["kind"] == "upstream"
                                                and r["n_hidden_ancestors"] not in ("", "0")))
    return out, total


def summarize_predicate(raw: Path) -> list[dict]:
    """Mean latency per variant and the mean of per-seed ratios to the unlabelled traversal."""
    p = raw / "policy_predicate_cost.csv"
    if not p.exists():
        return []
    acc = defaultdict(lambda: defaultdict(list))
    for r in rd(p):
        acc[(r["engine"], r["kind"], r["variant"])][r["seed"]].append(float(r["lat_us"]))
    out = []
    for engine in ("graph", "sql"):
        for kind in ("upstream", "downstream"):
            base = acc[(engine, kind, "unlabelled")]
            for variant in ("unlabelled", "root", "compartment_checked"):
                a = acc[(engine, kind, variant)]
                seeds = sorted(base)
                ratio = [np.mean(a[s]) / np.mean(base[s]) for s in seeds]
                m, lo, hi = bootstrap_ci(ratio)
                out.append(dict(engine=engine, kind=kind, variant=variant,
                                mean_us=float(np.mean([np.mean(a[s]) for s in seeds])), ratio=m, ratio_lo=lo,
                                ratio_hi=hi))
    return out


FAULT_METRICS = ["node_recall", "edge_recall", "recall_all", "recall_present", "absent_frac", "flag_tpr",
                 "flag_fpr", "silent_frac", "unresolved"]


def summarize_faults(raw: Path) -> list[dict]:
    rows = rd(raw / "faults.csv")
    groups = defaultdict(list)
    for r in rows:
        groups[(r["sweep"], float(r["value"]))].append(r)
    out = []
    for (sw, val), rs in sorted(groups.items()):
        row = dict(sweep=sw, value=val, n_seeds=len(rs), parity=float(np.mean([int(r["sql_parity"]) for r in rs])),
                   precision_ok=float(np.mean([int(r["precision_ok"]) for r in rs])))
        for k in FAULT_METRICS:
            m, lo, hi = nanmean_ci([fl(r[k]) for r in rs])
            row[k], row[k + "_lo"], row[k + "_hi"] = m, lo, hi
        infl = [float(r["edges_nodedup"]) / float(r["edges_dedup"]) for r in rs]
        m, lo, hi = bootstrap_ci(infl)
        row["edge_inflation"], row["edge_inflation_lo"], row["edge_inflation_hi"] = m, lo, hi
        ex = [float(r["edges_dedup"]) / float(r["edges_truth"]) for r in rs]
        row["edges_vs_truth"] = float(np.mean(ex))
        row["deliveries_per_event"] = float(np.mean([float(r["deliveries"]) / float(r["events_delivered"]) for r in rs]))
        lat = [(fl(r["lat_nodedup_us"]) / fl(r["lat_dedup_us"]), fl(r["lat_sql_nodedup_us"]) / fl(r["lat_sql_dedup_us"]))
               for r in rs if r["lat_dedup_us"] not in ("", "nan")]
        lat = [x for x in lat if not any(math.isnan(y) for y in x)]
        if lat:
            for i, nm in enumerate(("lat_ratio_graph", "lat_ratio_sql")):
                m, lo, hi = bootstrap_ci([x[i] for x in lat])
                row[nm], row[nm + "_lo"], row[nm + "_hi"] = m, lo, hi
        out.append(row)
    return out


def summarize_ckpt(raw: Path) -> list[dict]:
    groups = defaultdict(lambda: defaultdict(list))
    for r in rd(raw / "faults_checkpoints.csv"):
        groups[(r["sweep"], float(r["value"]), float(r["frac"]))][r["seed"]].append(r)
    out = []
    for (sw, val, fr), d in sorted(groups.items()):
        ra = bootstrap_ci([float(np.mean([float(x["recall_all"]) for x in v])) for v in d.values()])
        ip = nanmean_ci([float(np.mean([fl(x["incomplete_present"]) for x in v])) for v in d.values()])
        tp = nanmean_ci([float(np.nanmean([fl(x["flag_tpr"]) for x in v])) if not all(math.isnan(fl(x["flag_tpr"])) for x in v) else float("nan") for v in d.values()])
        un = bootstrap_ci([float(np.mean([float(x["unresolved"]) for x in v])) for v in d.values()])
        fg = bootstrap_ci([float(np.mean([float(x["flag_frac"]) for x in v])) for v in d.values()])
        out.append(dict(sweep=sw, value=val, frac=fr, recall_all=ra[0], recall_lo=ra[1], recall_hi=ra[2],
                        unresolved=un[0], flag_frac=fg[0], incomplete_present=ip[0], incomplete_lo=ip[1],
                        incomplete_hi=ip[2], flag_tpr=tp[0]))
    return out


def summarize_ingest(raw: Path) -> tuple[list[dict], list[dict]]:
    groups = defaultdict(lambda: defaultdict(list))
    for r in rd(raw / "ingest.csv"):
        groups[(int(r["n_versions"]), r["engine"], int(r["batch"]), r["mode"])][r["seed"]].append(float(r["events_per_s"]))
    ing = []
    for (n, eng, b, mode), d in sorted(groups.items()):
        m, lo, hi = bootstrap_ci([float(np.mean(v)) for v in d.values()])
        ing.append(dict(n_versions=n, engine=eng, batch=b, mode=mode, events_per_s=m, ci_lo=lo, ci_hi=hi,
                        n_seeds=len(d)))
    sg = defaultdict(lambda: defaultdict(list))
    for r in rd(raw / "storage.csv"):
        sg[(int(r["n_versions"]), r["layout"])][r["seed"]].append(r)
    sto = []
    for (n, lay), d in sorted(sg.items()):
        bpe = [float(v[0]["bytes"]) / float(v[0]["events"]) for v in d.values()]
        ratio = [float(v[0]["bytes"]) / float(v[0]["event_log_bytes"]) for v in d.values()]
        a, b2 = bootstrap_ci(bpe), bootstrap_ci(ratio)
        sto.append(dict(n_versions=n, layout=lay, bytes_per_event=a[0], bpe_lo=a[1], bpe_hi=a[2],
                        ratio_to_event_log=b2[0], ratio_lo=b2[1], ratio_hi=b2[2],
                        mean_bytes=float(np.mean([float(v[0]["bytes"]) for v in d.values()])), n_seeds=len(d)))
    return ing, sto


def summarize_generator(raw: Path) -> list[dict]:
    groups = defaultdict(list)
    for r in rd(raw / "generator.csv"):
        groups[(r["sweep"], float(r["value"]))].append(r)
    out = []
    keys = ["versions", "mean_fan_in", "mean_fan_out", "max_fan_out", "max_derivation_depth",
            "mean_derivation_depth", "frac_restricted_versions", "source_overlap_neighbors"]
    for (sw, val), rs in sorted(groups.items()):
        out.append(dict(sweep=sw, value=val, n=len(rs), **{k: float(np.mean([float(r[k]) for r in rs])) for k in keys}))
    return out


# ------------------------------------------------------------------------------------ figures
def save(fig, figdir: Path, name: str) -> None:
    figdir.mkdir(parents=True, exist_ok=True)
    fig.savefig(figdir / f"{name}.pdf", bbox_inches="tight")
    fig.savefig(figdir / f"{name}.png", bbox_inches="tight", dpi=200)
    plt.close(fig)


def sel(rows, **kw):
    return [r for r in rows if all(r[k] == v for k, v in kw.items())]


def fig_scale(lat, figdir):
    fig, axes = plt.subplots(2, 3, figsize=(7.1, 3.0))
    kinds = ["upstream", "downstream", "path", "compare", "spatial"]
    for ax, kind in zip(axes.flat, kinds):
        for eng, ls, mk in (("graph", "-", "o"), ("sql", "--", "s")):
            rs = sorted(sel(lat, exp="scale", engine=eng, kind=kind), key=lambda r: r["value"])
            x = [r["value"] for r in rs]
            ax.errorbar(x, [r["mean_us"] for r in rs],
                        yerr=[[r["mean_us"] - r["ci_lo_us"] for r in rs], [r["ci_hi_us"] - r["mean_us"] for r in rs]],
                        ls=ls, marker=mk, color=KIND_COLOR[kind], capsize=1.5, label=eng)
        ax.set_xscale("log")
        ax.set_yscale("log")
        ax.set_title(KIND_LABEL[kind])
        ax.set_xlabel("version nodes")
        ax.set_ylabel("mean latency (µs)")
    ax = axes.flat[5]
    ax.axis("off")
    ax.plot([], [], "k-o", label="in-process graph")
    ax.plot([], [], "k--s", label="SQLite recursive CTE")
    ax.legend(loc="center", frameon=False)
    ax.text(0.5, 0.15, "mean over seeds, 95% bootstrap CI", ha="center", transform=ax.transAxes, fontsize=6)
    fig.tight_layout()
    save(fig, figdir, "fig_scale")


def fig_params(lat, figdir):
    fig, axes = plt.subplots(1, 3, figsize=(7.1, 1.9))
    for ax, (exp, xl) in zip(axes, (("depth", "layers (depth)"), ("fanin", "max fan-in"),
                                    ("versions", "mean versions per asset"))):
        for kind in ("upstream", "downstream"):
            for eng, ls, mk in (("graph", "-", "o"), ("sql", "--", "s")):
                rs = sorted(sel(lat, exp=exp, engine=eng, kind=kind), key=lambda r: r["value"])
                ax.errorbar([r["value"] for r in rs], [r["mean_us"] for r in rs],
                            yerr=[[r["mean_us"] - r["ci_lo_us"] for r in rs], [r["ci_hi_us"] - r["mean_us"] for r in rs]],
                            ls=ls, marker=mk, color=KIND_COLOR[kind], capsize=1.5, label=f"{kind}/{eng}")
        ax.set_yscale("log")
        ax.set_xlabel(xl)
        ax.set_ylabel("mean latency (µs)")
        if exp == "depth":
            ax.set_xscale("log", base=2)
    axes[0].legend(ncol=1, frameon=False, fontsize=5.5)
    fig.tight_layout()
    save(fig, figdir, "fig_params")


def fig_hops(lat, figdir):
    fig, axes = plt.subplots(1, 2, figsize=(3.45, 2.1))
    for kind, col in (("upstream", KIND_COLOR["upstream"]), ("downstream", KIND_COLOR["downstream"])):
        for eng, ls, mk in (("graph", "-", "o"), ("sql", "--", "s")):
            rs = sorted(sel(lat, exp="hops", engine=eng, kind=kind), key=lambda r: (r["value"] < 0, r["value"]))
            xs = list(range(len(rs)))
            axes[0].errorbar(xs, [r["mean_us"] for r in rs],
                             yerr=[[r["mean_us"] - r["ci_lo_us"] for r in rs], [r["ci_hi_us"] - r["mean_us"] for r in rs]],
                             ls=ls, marker=mk, color=col, capsize=1.5, label=f"{kind}/{eng}")
            if eng == "graph":
                axes[1].plot(xs, [r["mean_result_size"] for r in rs], ls="-", marker="o", color=col, label=kind)
        labels = [("inf" if r["value"] < 0 else str(int(r["value"]))) for r in rs]
    for ax in axes:
        ax.set_xticks(xs)
        ax.set_xticklabels(labels)
        ax.set_xlabel("hop limit (versions)")
        ax.set_yscale("log")
    axes[0].set_ylabel("mean latency (µs)")
    axes[1].set_ylabel("mean result size (versions)")
    h, lb = axes[0].get_legend_handles_labels()
    fig.tight_layout()
    fig.legend(h, lb, loc="upper center", ncol=2, frameon=False, fontsize=5.5, bbox_to_anchor=(0.5, 0.0))
    save(fig, figdir, "fig_hops")


def fig_policy(pol, figdir):
    prs = sorted({r["p_restricted"] for r in pol})
    pick = 0.03 if any(abs(v - 0.03) < 1e-9 for v in prs) else prs[0]
    base = [r for r in pol if abs(r["p_restricted"] - pick) < 1e-9]
    fig, axes = plt.subplots(1, 3, figsize=(7.1, 2.0))
    names = ["L0", "L1", "L2", "L3"]
    x = np.arange(len(names))
    w = 0.27
    for i, (key, lab) in enumerate((("naive_none_leak_rate", "no filter"), ("naive_output_leak_rate", "output filter only"),
                                    ("naive_path_leak_rate", "path, no filter"))):
        vals = [sel(base, principal=n)[0][key] for n in names]
        lo = [vals[j] - sel(base, principal=n)[0][key + "_lo"] for j, n in enumerate(names)]
        hi = [sel(base, principal=n)[0][key + "_hi"] - vals[j] for j, n in enumerate(names)]
        axes[0].bar(x + (i - 1) * w, vals, w, yerr=[lo, hi], capsize=1.5, label=lab)
    axes[0].set_xticks(x)
    axes[0].set_xticklabels([f"{n}\n({sel(base, principal=n)[0]['visible_frac']:.2f} visible)" for n in names])
    axes[0].set_ylabel("fraction of queries leaking")
    axes[0].set_title("(a) naive strategies vs. enforced")
    axes[0].legend(frameon=False, fontsize=5.5)
    for i, (key, lab) in enumerate((("naive_none_extra_nodes", "no filter"), ("naive_output_extra_nodes", "output filter only"))):
        vals = [sel(base, principal=n)[0][key] for n in names]
        axes[1].bar(x + (i - 0.5) * 0.38, vals, 0.38, label=lab)
    axes[1].set_xticks(x)
    axes[1].set_xticklabels(names)
    axes[1].set_ylabel("extra ancestors exposed per query")
    axes[1].set_title("(b) magnitude of exposure")
    for j, (eng, key) in enumerate((("graph", "upstream_graph_us"), ("sql", "upstream_sql_us"),
                                    ("view", "upstream_view_us"))):
        axes[2].bar(x + (j - 1) * 0.27, [sel(base, principal=n)[0][key] for n in names], 0.27,
                    label={"view": "per-principal view"}.get(eng, eng))
    axes[2].set_xticks(x)
    axes[2].set_xticklabels(names)
    axes[2].set_yscale("log")
    axes[2].set_ylabel("enforced upstream latency (µs)")
    axes[2].set_title("(c) enforced query cost")
    axes[2].legend(frameon=False, fontsize=5.5)
    fig.tight_layout()
    save(fig, figdir, "fig_policy")


def fig_faults(fa, ck, figdir):
    fig, axes = plt.subplots(1, 4, figsize=(7.1, 1.8))

    def line(ax, rows, key, label, **kw):
        rs = sorted(rows, key=lambda r: r["value"])
        ax.errorbar([r["value"] for r in rs], [r[key] for r in rs],
                    yerr=[[r[key] - r[key + "_lo"] for r in rs], [r[key + "_hi"] - r[key] for r in rs]],
                    capsize=1.5, marker="o", label=label, **kw)

    a = sel(fa, sweep="miss")
    line(axes[0], a, "recall_all", "ancestor recall (all)")
    line(axes[0], a, "recall_present", "recall (present nodes)")
    line(axes[0], a, "flag_tpr", "flagged incomplete")
    axes[0].set_xlabel("event loss rate")
    axes[0].set_title("(a) lost events")
    axes[0].legend(frameon=False, fontsize=5)
    b = sel(fa, sweep="partial")
    line(axes[1], b, "recall_present", "recall (present nodes)")
    line(axes[1], b, "flag_tpr", "flagged incomplete")
    line(axes[1], b, "silent_frac", "silent gap share")
    axes[1].set_xlabel("partial-event rate")
    axes[1].set_title("(b) truncated inputs")
    axes[1].legend(frameon=False, fontsize=5)
    c = sel(fa, sweep="dup")
    line(axes[2], c, "edge_inflation", "edges, no dedup / dedup")
    axes[2].set_xlabel("duplicate-delivery rate")
    axes[2].set_title("(c) duplicates")
    axes[2].legend(frameon=False, fontsize=5)
    for v in sorted({r["value"] for r in ck if r["sweep"] == "delay"}):
        rs = sorted([r for r in ck if r["sweep"] == "delay" and r["value"] == v], key=lambda r: r["frac"])
        axes[3].errorbar([r["frac"] for r in rs], [r["incomplete_present"] for r in rs],
                         yerr=[[r["incomplete_present"] - r["incomplete_lo"] for r in rs],
                               [r["incomplete_hi"] - r["incomplete_present"] for r in rs]],
                         capsize=1.2, marker="o", label=f"delay rate {v:g}")
    axes[3].set_xlabel("fraction of stream ingested")
    axes[3].set_title("(d) delayed events")
    axes[3].legend(frameon=False, fontsize=5)
    axes[0].set_ylabel("value")
    axes[3].set_ylabel("present nodes with incomplete lineage")
    fig.tight_layout()
    save(fig, figdir, "fig_faults")


def fig_ingest(ing, sto, figdir):
    fig, axes = plt.subplots(1, 3, figsize=(7.1, 1.9))
    ns = sorted({r["n_versions"] for r in ing})
    big = ns[-1]
    ax = axes[0]
    series = [("graph", 0, "in-process graph"), ("graph_nogc", 0, "in-process graph, GC off"), ("sql_mem", 1000, "SQLite memory, batch 1000"),
              ("sql_file", 1000, "SQLite file, batch 1000"), ("sql_file", 100, "SQLite file, batch 100"),
              ("sql_file", 1, "SQLite file, batch 1")]
    for eng, b, lab in series:
        rs = sorted([r for r in ing if r["engine"] == eng and r["batch"] == b and r["mode"] == "bulk"],
                    key=lambda r: r["n_versions"])
        if rs:
            ax.errorbar([r["n_versions"] for r in rs], [r["events_per_s"] for r in rs],
                        yerr=[[r["events_per_s"] - r["ci_lo"] for r in rs], [r["ci_hi"] - r["events_per_s"] for r in rs]],
                        marker="o", capsize=1.5, label=lab)
    ax.set_xscale("log")
    ax.set_yscale("log")
    ax.set_xlabel("version nodes")
    ax.set_ylabel("bulk ingestion (events/s)")
    ax.set_title("(a) bulk load")
    ax = axes[1]
    for eng, b, lab in series:
        rs = sorted([r for r in ing if r["engine"] == eng and r["batch"] == b and r["mode"] == "incremental"],
                    key=lambda r: r["n_versions"])
        if rs:
            ax.errorbar([r["n_versions"] for r in rs], [r["events_per_s"] for r in rs],
                        yerr=[[r["events_per_s"] - r["ci_lo"] for r in rs], [r["ci_hi"] - r["events_per_s"] for r in rs]],
                        marker="o", capsize=1.5, label=lab)
    ax.set_xscale("log")
    ax.set_yscale("log")
    ax.set_xlabel("version nodes before the update")
    ax.set_ylabel("incremental update (events/s)")
    ax.set_title("(b) update into populated store")
    ax = axes[2]
    layouts = ["graph_python_heap", "sql_indexed", "sql_unindexed", "sql_indexed_nodedup", "sql_file_on_disk"]
    labs = ["graph heap", "SQLite idx", "SQLite no idx", "SQLite idx, dup", "SQLite file"]
    w = 0.16
    for i, n in enumerate(ns):
        vals = [next((r["ratio_to_event_log"] for r in sto if r["n_versions"] == n and r["layout"] == lay), np.nan)
                for lay in layouts]
        ax.bar(np.arange(len(layouts)) + (i - (len(ns) - 1) / 2) * w, vals, w, label=f"{n:,}")
    ax.set_xticks(range(len(layouts)))
    ax.set_xticklabels(labs, rotation=30, ha="right")
    ax.set_ylabel("size / raw event log")
    ax.set_title("(c) storage overhead")
    ax.legend(title="version nodes", frameon=False, fontsize=5, title_fontsize=5.5)
    for a_ in axes[:2]:
        a_.set_xticks(ns)
        a_.set_xticklabels([f"{n // 1000}k" for n in ns])
        a_.minorticks_off()
    h, lb = axes[0].get_legend_handles_labels()
    fig.tight_layout()
    fig.legend(h, lb, loc="upper center", ncol=3, frameon=False, fontsize=5.5, bbox_to_anchor=(0.36, 0.0))
    save(fig, figdir, "fig_ingest")
    _ = big


def _box(ax, xy, w, h, text, fc, fs=6.5):
    ax.add_patch(FancyBboxPatch(xy, w, h, boxstyle="round,pad=0.02,rounding_size=0.04", fc=fc, ec="#333", lw=0.8))
    ax.text(xy[0] + w / 2, xy[1] + h / 2, text, ha="center", va="center", fontsize=fs)


def _arrow(ax, a, b, label=None, off=(0, 0.06), rad=0.0, fs=5.5):
    ax.add_patch(FancyArrowPatch(a, b, arrowstyle="-|>", mutation_scale=7, lw=0.8, color="#333",
                                 connectionstyle=f"arc3,rad={rad}"))
    if label:
        ax.text((a[0] + b[0]) / 2 + off[0], (a[1] + b[1]) / 2 + off[1], label, ha="center", va="center", fontsize=fs,
                bbox=dict(fc="white", ec="none", pad=0.6))


def fig_model(figdir):
    fig, ax = plt.subplots(figsize=(7.1, 2.7))
    ax.set_xlim(0, 16.4)
    ax.set_ylim(0, 6.2)
    ax.axis("off")
    ax.grid(False)
    _box(ax, (0.2, 3.5), 3.2, 1.5, "Asset\n(logical identity)", "#e8f0fe", fs=7)
    _box(ax, (6.0, 3.5), 4.0, 1.5, "AssetVersion\n(immutable state, extent,\nCRS, checksum, labels)", "#d9ead3", fs=7)
    _box(ax, (12.6, 3.5), 3.2, 1.5, "Location\n(store / region)", "#fff2cc", fs=7)
    _box(ax, (6.0, 0.4), 4.0, 1.5, "Activity\n(tool, parameters,\nsoftware version)", "#fce5cd", fs=7)
    _box(ax, (13.2, 0.4), 2.8, 1.5, "Agent\n(person or service)", "#ead1dc", fs=7)
    _arrow(ax, (6.0, 4.25), (3.4, 4.25), "specializationOf", off=(0, 0.45), fs=6.5)
    _arrow(ax, (10.0, 4.25), (12.6, 4.25), "wasStoredAt", off=(0, 0.45), fs=6.5)
    _arrow(ax, (7.2, 3.5), (7.2, 1.9), "wasGeneratedBy", off=(-1.35, 0), fs=6.5)
    _arrow(ax, (8.8, 1.9), (8.8, 3.5), "used", off=(0.55, 0), fs=6.5)
    _arrow(ax, (10.0, 1.15), (13.2, 1.15), "wasAssociatedWith", off=(0, 0.45), fs=6.5)
    ax.add_patch(FancyArrowPatch((9.2, 5.0), (6.8, 5.0), arrowstyle="-|>", mutation_scale=7, lw=0.8, color="#333",
                                 connectionstyle="arc3,rad=0.7"))
    ax.text(8.0, 6.05, "supersedes (previous version)", ha="center", va="center", fontsize=6.5)
    save(fig, figdir, "fig_model")


def fig_arch(figdir):
    fig, ax = plt.subplots(figsize=(7.1, 2.3))
    ax.set_xlim(0, 19.6)
    ax.set_ylim(0, 6)
    ax.axis("off")
    ax.grid(False)
    labels = [("Workflow\nsources\n(synthetic)", "#e8f0fe"), ("Event stream\n+ fault\ninjection", "#fce5cd"),
              ("Normalize,\nidempotent\napply", "#d9ead3"), ("Typed lineage\nstore\n(graph | SQLite)", "#fff2cc"),
              ("Policy-aware\nquery layer\n(node + edge\nlabels)", "#ead1dc"),
              ("Queries:\nprovenance,\nimpact, path,\ncompare,\nspatial", "#e8f0fe")]
    w, gap = 2.6, 0.72
    xs = [0.1 + i * (w + gap) for i in range(len(labels))]
    for x, (t, c) in zip(xs, labels):
        _box(ax, (x, 3.0), w, 2.4, t, c, fs=6.2)
    for i in range(len(xs) - 1):
        _arrow(ax, (xs[i] + w, 4.2), (xs[i + 1], 4.2))
    _box(ax, (xs[1] - 0.1, 0.2), w + 0.2, 1.5, "Ground truth\n(complete events)", "#f3f3f3", fs=6.2)
    _box(ax, (xs[4] - 0.1, 0.2), w + 0.2, 1.5, "Oracle (separate\ncode, visible\nsubgraph)", "#f3f3f3", fs=6.2)
    _arrow(ax, (xs[1] + w / 2, 1.7), (xs[1] + w / 2, 3.0), "scores\ncompleteness", off=(1.25, 0), fs=5.8)
    _arrow(ax, (xs[4] + w / 2, 1.7), (xs[4] + w / 2, 3.0), "checks\nanswers", off=(1.0, 0), fs=5.8)
    save(fig, figdir, "fig_arch")


# ------------------------------------------------------------------------------------ entry point
def build_report(out: Path, paper_dir: Path) -> None:
    raw, summ, figdir = out / "raw", out / "summary", out / "figures"
    lat = summarize_latency(raw, ["scale", "depth", "fanin", "versions", "overlap", "hops"])
    wcsv(summ / "latency_summary.csv", lat)
    spd = summarize_speedup(raw, ["scale", "depth", "fanin", "versions", "overlap", "hops"])
    wcsv(summ / "engine_ratio_summary.csv", spd)
    from . import report_ext as rx

    sp, sp_ratio = rx.summarize_spatial(raw)
    wcsv(summ / "spatial_summary.csv", sp)
    wcsv(summ / "spatial_ratio_summary.csv", sp_ratio)
    fair, fair_ratio = rx.summarize_fairness(raw)
    wcsv(summ / "fairness_summary.csv", fair)
    wcsv(summ / "fairness_ratio_summary.csv", fair_ratio)
    declass = rx.summarize_declass(raw)
    wcsv(summ / "declass_summary.csv", declass)
    a1 = rx.summarize_a1(raw)
    wcsv(summ / "a1_summary.csv", a1)
    eo_sum = rx.summarize_eo(raw)
    cc = rx.summarize_callcost(raw)
    if cc:
        wcsv(summ / "callcost_summary.csv",
             [dict(engine=e, mean_us=m, ci_lo=lo, ci_hi=hi, ratio_to_graph=cc["ratio_to_graph"].get(e, (1.0,))[0])
              for e, (m, lo, hi) in cc["lat"].items()])
    from . import report_regions as rr

    regions = rr.summarize_regions(raw)
    stores = rr.summarize_stores(raw)
    rr.write_summaries(summ, regions, stores, wcsv)
    from . import report_servers as rs

    ras = rs.summarize_raster(raw)
    srv = rs.summarize_servers(raw)
    rs.write_summaries(summ, ras, srv, wcsv)
    pol, pol_total = summarize_policy(raw)
    wcsv(summ / "policy_summary.csv", pol)
    pred = summarize_predicate(raw)
    wcsv(summ / "policy_predicate_cost_summary.csv", pred)
    fa = summarize_faults(raw)
    wcsv(summ / "faults_summary.csv", fa)
    ck = summarize_ckpt(raw)
    wcsv(summ / "faults_checkpoints_summary.csv", ck)
    ing, sto = summarize_ingest(raw)
    wcsv(summ / "ingest_summary.csv", ing)
    wcsv(summ / "storage_summary.csv", sto)
    gen = summarize_generator(raw)
    wcsv(summ / "generator_summary.csv", gen)
    agree = {name: float(np.mean([int(r["agree"]) for r in rd(raw / f"{name}.csv")]))
             for name in ["scale", "depth", "fanin", "versions", "overlap", "hops", "spatial", "fairness"]
             if (raw / f"{name}.csv").exists()}
    if eo_sum:
        agree["eo_queries"] = float(np.mean([v["agree"] for v in eo_sum["queries"].values()]))
        agree["eo_spatial"] = float(np.mean([v["agree"] for v in eo_sum["spatial"].values()]))
    from ..sql_store import SqlStore

    plan = SqlStore().explain_spatial(True)
    checks = {"engine_agreement_rate": agree, "policy_oracle": pol_total,
              "rtree_window_first_plan": [ln for ln in plan if "VIRTUAL TABLE" in ln]}
    if eo_sum:
        checks["eo_oracle_ok_rate"] = float(np.mean([v["oracle"] for v in eo_sum["policy"].values()]))
        checks["eo_provenance_violations"] = eo_sum["prov"][("eo", "violations")]
    (summ / "checks.json").write_text(json.dumps(checks, indent=2) + "\n")

    fig_scale(lat, figdir)
    fig_params(lat, figdir)
    fig_hops(lat, figdir)
    rx.fig_spatial_new(sp, figdir)
    fig_policy(pol, figdir)
    if declass and a1:
        rx.fig_sweeps(declass, a1, pred, figdir)
    if eo_sum:
        from ..eo import build_eo_workload

        eo_wl = build_eo_workload()
        rx.fig_eo(eo_wl, eo_sum, figdir)
    rr.fig_regions(regions, figdir)
    rs.fig_servers(srv, figdir)
    fig_faults(fa, ck, figdir)
    fig_ingest(ing, sto, figdir)
    fig_model(figdir)
    fig_arch(figdir)

    from .paper_fragments import write_fragments

    write_fragments(out, paper_dir, dict(lat=lat, spd=spd, sp=sp, sp_ratio=sp_ratio, pol=pol, pol_total=pol_total,
                                         pred=pred, fa=fa, ck=ck, ing=ing, sto=sto, gen=gen, agree=agree, fair=fair, callcost=cc,
                                         fair_ratio=fair_ratio, declass=declass, a1=a1, eo=eo_sum, regions=regions,
                                         stores=stores, raster=ras, servers=srv))

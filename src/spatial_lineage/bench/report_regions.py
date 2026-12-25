"""Summaries, figure, macros and tables for the multi-region catalogue study and the RDF store comparison."""

from __future__ import annotations

from collections import defaultdict
from pathlib import Path

import matplotlib.pyplot as plt
import numpy as np

from .stats import bootstrap_ci, cluster_ratio_ci, hierarchical_ratio_ci, zero_failure_upper

REGION_LABEL = {"bavaria": "Bavaria (DE)", "central_valley": "Central Valley (US)", "kenya_equator": "Kenya, equator",
                "victoria": "Victoria (AU)"}
REGION_MACRO = {"bavaria": "Bav", "central_valley": "Cv", "kenya_equator": "Ke", "victoria": "Vic"}
ENGINE_LABEL = {"graph": "graph (label check per step)", "graph_view": "graph over view", "sql_memory": "SQLite, memory",
                "sql_file": "SQLite, file", "rdflib": "rdflib SPARQL", "oxigraph_mem": "Oxigraph, memory",
                "oxigraph_disk": "Oxigraph, disk"}
ENGINES = list(ENGINE_LABEL)


def _rd(path: Path) -> list[dict]:
    import csv

    with open(path, newline="") as f:
        return list(csv.DictReader(f))


def _num(v):
    try:
        return float(v)
    except (TypeError, ValueError):
        return v


def summarize_regions(raw: Path) -> dict:
    if not (raw / "eo_regions.csv").exists():
        return {}
    kv = defaultdict(dict)
    for r in _rd(raw / "eo_regions.csv"):
        kv[(r["region"], int(r["year"]))][(r["group"], r["key"])] = _num(r["value"])
    ry = sorted(kv)
    sp = _rd(raw / "eo_regions_spatial.csv")
    cases = _rd(raw / "eo_regions_cases.csv")
    trs = _rd(raw / "eo_regions_traces.csv") if (raw / "eo_regions_traces.csv").exists() else []
    kms = sorted({float(r["half_km"]) for r in sp})
    out: dict = {"ry": ry, "kv": dict(kv), "kms": kms, "regions": sorted({r for r, _ in ry}),
                 "years": sorted({y for _, y in ry})}

    def key3(r):
        return (r["region"], f"{r['region']}_{r['year']}", f"{r['center']}_{r['qi']}")

    pooled = {}
    for km in kms:
        rs = [r for r in sp if float(r["half_km"]) == km]
        num = [float(r["n_bbox"]) - float(r["n_exact"]) for r in rs]
        den = [float(r["n_exact"]) for r in rs]
        oth = [float(r["exact_other_crs"]) for r in rs if r["crs"].startswith("EPSG:32")]
        oth_den = [float(r["n_exact"]) for r in rs if r["crs"].startswith("EPSG:32")]
        oth_keys = [key3(r) for r in rs if r["crs"].startswith("EPSG:32")]
        pooled[km] = dict(excess=hierarchical_ratio_ci(num, den, [key3(r) for r in rs]),
                          excess_pairs_only=cluster_ratio_ci(num, den, [key3(r)[1:] for r in rs]),
                          other_utm=hierarchical_ratio_ci(oth, oth_den, oth_keys))
        per = {}
        for reg, yr in ry:
            sub = [r for r in rs if r["region"] == reg and int(r["year"]) == yr]
            if sub:
                per[(reg, yr)] = dict(
                    excess=cluster_ratio_ci([float(r["n_bbox"]) - float(r["n_exact"]) for r in sub],
                                            [float(r["n_exact"]) for r in sub], [key3(r)[2] for r in sub]),
                    closure=float(np.mean([float(r["closure"]) for r in sub])),
                    exact=float(np.mean([float(r["n_exact"]) for r in sub])))
        pooled[km]["per"] = per
        by_reg = {}
        for reg in out["regions"]:
            sub = [r for r in rs if r["region"] == reg]
            by_reg[reg] = hierarchical_ratio_ci([float(r["n_bbox"]) - float(r["n_exact"]) for r in sub],
                                                [float(r["n_exact"]) for r in sub], [key3(r)[1:] for r in sub])
        pooled[km]["by_region"] = by_reg
    out["spatial"] = pooled
    pairs = {key3(r) for r in sp}
    bad = {key3(r) for r in sp if r["engines_agree"] != "1" or r["oracle_ok"] != "1"}
    bad_rows = [r for r in sp if r["engines_agree"] != "1" or r["oracle_ok"] != "1"]
    out["sp_design"] = dict(rows=len(sp), pairs=len(pairs), bad_pairs=len(bad), bad_rows=len(bad_rows),
                            store_disagree=sum(1 for r in sp if r["engines_agree"] != "1"),
                            ref_extra=sum(int(r.get("ref_only") or 0) for r in bad_rows),
                            store_extra=sum(int(r.get("store_only") or 0) for r in bad_rows),
                            shapely_stores=sum(1 for r in bad_rows if r.get("shapely_sides_with_stores") == "1"),
                            bad_cells=sorted({(r["region"], r["year"], r["crs"], float(r["half_km"])) for r in bad_rows}),
                            upper=zero_failure_upper(len(pairs)), regions=len(out["regions"]), region_years=len(ry))
    c30 = [c for c in cases if float(c["cloud_max"]) == 30.0]
    c100 = [c for c in cases if float(c["cloud_max"]) == 100.0]
    out["cases"] = dict(
        n=len(c30), ok=all(c["stores_agree"] == "1" and c["supersedes_ok"] == "1" for c in cases),
        region_years=len({(c["region"], c["year"]) for c in c30}),
        stale=sum(int(c["only_old"]) for c in c30), asset=sum(int(c["asset_level"]) for c in c30),
        stale100=sum(int(c["only_old"]) for c in c100), asset100=sum(int(c["asset_level"]) for c in c100),
        stale100_l4=sum(int(c["only_old_L4"]) for c in c100), asset100_l4=sum(int(c["asset_L4"]) for c in c100),
        stale_l4=sum(int(c["only_old_L4"]) for c in c30), asset_l4=sum(int(c["asset_L4"]) for c in c30),
        per={k: sum(1 for c in c30 if (c["region"], int(c["year"])) == k) for k in ry})
    out["traces"] = trs
    return out


def summarize_stores(raw: Path) -> dict:
    if not (raw / "stores.csv").exists():
        return {}
    rows = _rd(raw / "stores.csv")
    load = _rd(raw / "stores_load.csv")
    res: dict = {"agree": all(r["agree"] == "1" for r in rows), "n": len(rows),
                 "n_queries": len({(r["dataset"], r["seed"], r["principal"], r["kind"], r["qi"]) for r in rows})}
    lat = {}
    for ds in sorted({r["dataset"] for r in rows}):
        for pr in ("root", "L1"):
            for kind in ("upstream", "downstream"):
                sub = [r for r in rows if r["dataset"] == ds and r["principal"] == pr and r["kind"] == kind]
                if not sub:
                    continue
                seeds = sorted({r["seed"] for r in sub})
                cell = {(r["seed"], r["qi"], r["engine"]): float(r["lat_us"]) for r in sub}
                for e in ENGINES + ["oxigraph_mem_naive"]:
                    if not any(r["engine"] == e for r in sub):
                        continue
                    means, ratios = [], []
                    for s_ in seeds:
                        qs = sorted({q for (sd, q, en) in cell if sd == s_ and en == e})
                        means.append(float(np.mean([cell[(s_, q, e)] for q in qs])))
                        ratios.append(float(np.mean([cell[(s_, q, e)] for q in qs]))
                                      / float(np.mean([cell[(s_, q, "graph")] for q in qs])))
                    lat[(ds, pr, kind, e)] = dict(mean=bootstrap_ci(means), ratio=bootstrap_ci(ratios),
                                                  size=float(np.mean([float(r["size"]) for r in sub if r["engine"] == e])),
                                                  seeds=len(seeds))
    res["lat"] = lat
    ld = defaultdict(list)
    for r in load:
        ld[(r["dataset"], r["engine"], r["stage"].split(":")[0])].append(r)
    res["load"] = {k: dict(seconds=float(np.mean([float(r["seconds"]) for r in v])),
                           bytes=float(np.mean([float(r["bytes"]) for r in v])) if all(r["bytes"] for r in v) else None)
                   for k, v in ld.items()}
    return res


def write_summaries(summ: Path, reg: dict, sto: dict, wcsv) -> None:
    if reg:
        rows = []
        for km, d in reg["spatial"].items():
            e, lo, hi = d["excess"]
            rows.append(dict(scope="pooled", region="", year="", half_km=km, excess=e, ci_lo=lo, ci_hi=hi))
            for reg_, (e, lo, hi) in d["by_region"].items():
                rows.append(dict(scope="region", region=reg_, year="", half_km=km, excess=e, ci_lo=lo, ci_hi=hi))
            for (reg_, yr), v in d["per"].items():
                e, lo, hi = v["excess"]
                rows.append(dict(scope="region_year", region=reg_, year=yr, half_km=km, excess=e, ci_lo=lo, ci_hi=hi))
        wcsv(summ / "regions_spatial_summary.csv", rows)
    if sto:
        rows = []
        for (ds, pr, kind, e), v in sorted(sto["lat"].items()):
            m, lo, hi = v["mean"]
            rm, rlo, rhi = v["ratio"]
            rows.append(dict(dataset=ds, principal=pr, kind=kind, engine=e, mean_us=m, ci_lo=lo, ci_hi=hi,
                             ratio_to_graph=rm, ratio_lo=rlo, ratio_hi=rhi, mean_size=v["size"], seeds=v["seeds"]))
        wcsv(summ / "stores_summary.csv", rows)


def fig_regions(reg: dict, figdir: Path) -> None:
    if not reg:
        return
    kms = reg["kms"]
    fig, ax = plt.subplots(1, 1, figsize=(3.4, 2.0))
    colors = {"bavaria": "#1f77b4", "central_valley": "#ff7f0e", "kenya_equator": "#2ca02c", "victoria": "#d62728"}
    marks = {2019: "o", 2022: "s", 2024: "^"}
    for i, km in enumerate(kms):
        d = reg["spatial"][km]
        for j, (reg_, yr) in enumerate(reg["ry"]):
            v = d["per"].get((reg_, yr))
            if not v:
                continue
            x = i + (j - len(reg["ry"]) / 2) * 0.045
            e, lo, hi = v["excess"]
            ax.errorbar([x], [100 * e], yerr=[[100 * (e - lo)], [100 * (hi - e)]], fmt=marks.get(yr, "o"),
                        color=colors.get(reg_, "k"), ms=2.6, lw=0.6, capsize=0)
        e, lo, hi = d["excess"]
        ax.hlines(100 * e, i - 0.32, i + 0.32, color="k", lw=1.0)
        ax.fill_between([i - 0.32, i + 0.32], 100 * lo, 100 * hi, color="k", alpha=0.12, lw=0)
    ax.set_xticks(range(len(kms)))
    ax.set_xticklabels([f"{2 * k:g} km" for k in kms])
    ax.set_ylabel("box excess over exact (%)")
    from matplotlib.lines import Line2D

    h = [Line2D([], [], color=c, marker="o", ls="", ms=3, label=REGION_LABEL[r]) for r, c in colors.items()
         if r in reg["regions"]]
    h += [Line2D([], [], color="0.4", marker=m, ls="", ms=3, label=str(y)) for y, m in marks.items() if y in reg["years"]]
    ax.legend(handles=h, fontsize=5, ncol=2, loc="upper right", frameon=False)
    fig.tight_layout()
    figdir.mkdir(parents=True, exist_ok=True)
    fig.savefig(figdir / "fig_regions.pdf")
    fig.savefig(figdir / "fig_regions.png", dpi=200)
    plt.close(fig)


def _pc(x, d=1):
    return "n/a" if x != x else f"{100 * x:.{d}f}\\%"


def _n0(x):
    return f"{x:,.0f}".replace(",", "{,}")


def _us(x):
    if x >= 10000:
        return f"{x / 1000:,.1f}".replace(",", "{,}") + "\\,ms"
    return f"{x:,.0f}".replace(",", "{,}") + "\\,$\\mu$s"


def macros(M, reg: dict, sto: dict) -> None:
    if reg:
        kv = reg["kv"]
        M.set("rgRegions", str(len(reg["regions"])))
        M.set("rgRegionYears", str(len(reg["ry"])))
        M.set("rgYears", ", ".join(str(y) for y in reg["years"][:-1]) + " and " + str(reg["years"][-1]))
        M.set("rgItems", _n0(sum(sum(v for (g, _k), v in kv[k].items() if g == "items") for k in reg["ry"])))
        M.set("rgPairs", _n0(reg["sp_design"]["pairs"]))
        M.set("rgRows", _n0(reg["sp_design"]["rows"]))
        d = reg["sp_design"]
        M.set("rgBadPairs", _n0(d["bad_pairs"]))
        M.set("rgBadRows", _n0(d["bad_rows"]))
        M.set("rgStoreDisagree", _n0(d["store_disagree"]))
        M.set("rgRefExtra", _n0(d["ref_extra"]))
        M.set("rgStoreExtra", _n0(d["store_extra"]))
        M.set("rgShapelyStores", _n0(d["shapely_stores"]))
        M.set("rgUpper", _pc(reg["sp_design"]["upper"], 2))
        for km, nm in zip(reg["kms"], ("Small", "Mid", "Large")):
            e, lo, hi = reg["spatial"][km]["excess"]
            M.set(f"rgOver{nm}", f"+{_pc(e)} ({_pc(lo)} to {_pc(hi)})")
            e2, lo2, hi2 = reg["spatial"][km]["excess_pairs_only"]
            M.set(f"rgOver{nm}PairsOnly", f"{_pc(lo2)} to {_pc(hi2)}")
            o, olo, ohi = reg["spatial"][km]["other_utm"]
            M.set(f"rgOtherUtm{nm}", f"{_pc(o, 0)} ({_pc(olo, 0)} to {_pc(ohi, 0)})")
            vals = [v["excess"][0] for v in reg["spatial"][km]["per"].values()]
            M.set(f"rgOver{nm}Range", f"{_pc(min(vals))} to {_pc(max(vals))}")
        tot = lambda g, k: sum(kv[x].get((g, k), 0) for x in reg["ry"])  # noqa: E731
        M.set("rgKeysSame", _n0(tot("audit", "keys_repeated_same_datastrip")))
        M.set("rgKeysAdj", _n0(tot("audit", "keys_repeated_adjacent_datastrips")))
        M.set("rgLinkUnique", _n0(tot("audit", "l2a_unique_identifier_match")))
        M.set("rgLinkAgree", _n0(tot("audit", "l2a_unique_time_rule_agrees")))
        M.set("rgLinkDisagree", _n0(tot("audit", "l2a_unique_identifier_match") - tot("audit", "l2a_unique_time_rule_agrees")))
        M.set("rgLinkAmbig", _n0(tot("audit", "l2a_ambiguous_identifier_match")))
        ry_dis = sum(1 for x in reg["ry"] if kv[x].get(("audit", "l2a_unique_identifier_match"), 0)
                     != kv[x].get(("audit", "l2a_unique_time_rule_agrees"), 0))
        M.set("rgLinkDisagreeRY", str(ry_dis))
        M.set("rgReproRY", str(sum(1 for x in reg["ry"] if kv[x].get(("cases", "reprocessed_assets"), 0) > 0)))
        c = reg["cases"]
        M.set("rgReproAssets", _n0(c["n"]))
        M.set("rgReproStale", _n0(c["stale"]))
        M.set("rgReproAsset", _n0(c["asset"]))
        M.set("rgReproStaleFull", _n0(c["stale100"]))
        M.set("rgReproAssetFull", _n0(c["asset100"]))
        M.set("rgReproStaleFullMap", _n0(c["stale100_l4"]))
        M.set("rgReproAssetFullMap", _n0(c["asset100_l4"]))
        M.set("rgReproDatatakes", _n0(tot("cases", "datatakes")))
        M.set("rgBaselines", ", ".join(sorted({k for x in reg["ry"] for (g, k) in kv[x] if g == "baseline_items"})))
        tr = lambda k: tot("traces", k)  # noqa: E731
        M.set("trRY", _n0(tr("available")))
        M.set("trLooked", _n0(tr("catalogue_products_looked_up")))
        M.set("trWith", _n0(tr("catalogue_products_with_trace")))
        M.set("trRandLooked", _n0(tr("random_products_looked_up")))
        M.set("trRandWith", _n0(tr("random_products_with_trace")))
        M.set("trDsChecked", _n0(tr("datastrip_checked")))
        M.set("trDsAgree", _n0(tr("datastrip_agree")))
        M.set("trObsQueries", _n0(tr("obsolete_queries")))
        M.set("trObsTrunc", _n0(tr("obsolete_truncated")))
        M.set("trObsProducts", _n0(tr("obsolete_products_in_region")))
        M.set("trObsRandom", _n0(tr("obsolete_from_random_datatakes")))
        M.set("trRandCat", _n0(tr("random_datatake_products_in_catalogue")))
        M.set("trObsInCat", _n0(tr("obsolete_in_catalogue")))
        M.set("trObsRepl", _n0(tr("obsolete_with_newer_catalogue_product")))
        M.set("trObsReplDs", _n0(tr("obsolete_with_newer_same_datastrip")))
        M.set("trSup", _n0(tr("catalogue_superseded_by_rule")))
        M.set("trSupObs", _n0(tr("catalogue_superseded_and_obsolete")))
        M.set("trSupLooked", _n0(tr("catalogue_superseded_looked_up")))
        M.set("trSupWith", _n0(tr("catalogue_superseded_with_trace")))
        M.set("trReasons", _n0(tr("obsolescence_reasons")))
        M.set("trLtwoWithInputs", _n0(tr("l2a_records_with_inputs")))
        M.set("trLtwoNamingLone", _n0(tr("l2a_inputs_naming_l1c")))
    if sto:
        lat = sto["lat"]
        M.set("stAgree", "all" if sto["agree"] else "not all")
        M.set("stQueries", _n0(sto["n_queries"]))
        for e, nm in (("graph", "Graph"), ("graph_view", "View"), ("sql_memory", "SqlMem"), ("sql_file", "SqlFile"),
                      ("rdflib", "Rdflib"), ("oxigraph_mem", "OxMem"), ("oxigraph_disk", "OxDisk"),
                      ("oxigraph_mem_naive", "OxNaive")):
            for pr, pn in (("root", "Root"), ("L1", "Lone")):
                v = lat.get(("synthetic", pr, "upstream", e))
                if v:
                    M.set(f"st{nm}Up{pn}", _us(v["mean"][0]))
                    r, lo, hi = v["ratio"]
                    M.set(f"st{nm}Ratio{pn}", f"{r:.1f}$\\times$ ({lo:.1f}--{hi:.1f})" if r >= 1 else
                          f"{r:.2f}$\\times$ ({lo:.2f}--{hi:.2f})")
        ld = sto["load"]
        for (ds, e, st), v in ld.items():
            if ds != "synthetic":
                continue
            key = {"graph": "Graph", "sql_memory": "SqlMem", "sql_file": "SqlFile", "graph_view": "View",
                   "rdf": "Triples", "rdflib": "Rdflib", "oxigraph_mem": "OxMem", "oxigraph_disk": "OxDisk"}[e]
            M.set(f"stLoad{key}", f"{v['seconds']:.2f}\\,s")
            if v["bytes"] and e in ("sql_file", "oxigraph_disk"):
                M.set(f"stBytes{key}", f"{v['bytes'] / 2**20:.1f}\\,MiB")


def tables(gd: Path, reg: dict, sto: dict) -> None:
    if reg:
        kv = reg["kv"]
        mid = reg["kms"][1] if len(reg["kms"]) > 1 else reg["kms"][0]
        t = ["\\begin{table*}[t]", "\\caption{Catalogue metadata by region and year. Items: Sentinel-2 L1C/L2A and "
             "Landsat L1/L2 records. Repeated tile keys split into copies of one datastrip (reprocessing) and copies "
             "from adjacent datastrips. Link: L2A items whose single same-datastrip L1C candidate the tile-and-time rule "
             "also picks. Reprocessed: tile products with two versions. Box excess: extra hits of the reprojected box "
             "for 50~km windows, with an interval that resamples (window centre, map) pairs inside the region-year. "
             "Traces: sampled catalogue products with at least one traceability record, and in-region obsolete "
             "products found in the queried datatakes.}", "\\label{tab:regions}", "\\centering\\footnotesize",
             "\\begin{tabular}{@{}llrrrrrrrrr@{}}", "\\toprule",
             "Region & Year & Items & Baselines & Same strip & Adjacent & Link agrees & Reprocessed & Box excess "
             "(50\\,km) & Traced & Obsolete \\\\", "\\midrule"]
        last = None
        for reg_, yr in reg["ry"]:
            d = kv[(reg_, yr)]
            items = sum(v for (g, _k), v in d.items() if g == "items")
            bases = ", ".join(k for (g, k) in sorted(d) if g == "baseline_items")
            e, lo, hi = reg["spatial"][mid]["per"][(reg_, yr)]["excess"]
            tr = (f"{_n0(d.get(('traces', 'catalogue_products_with_trace'), 0))}/"
                  f"{_n0(d.get(('traces', 'catalogue_products_looked_up'), 0))}"
                  if d.get(("traces", "available")) else "--")
            ob = _n0(d.get(("traces", "obsolete_products_in_region"), 0)) if d.get(("traces", "available")) else "--"
            t.append(f"{REGION_LABEL[reg_] if reg_ != last else ''} & {yr} & {_n0(items)} & {bases} & "
                     f"{_n0(d[('audit', 'keys_repeated_same_datastrip')])} & "
                     f"{_n0(d[('audit', 'keys_repeated_adjacent_datastrips')])} & "
                     f"{_n0(d[('audit', 'l2a_unique_time_rule_agrees')])}/{_n0(d[('audit', 'l2a_unique_identifier_match')])} & "
                     f"{_n0(d[('cases', 'reprocessed_assets')])} & +{_pc(e)} ({_pc(lo)}--{_pc(hi)}) & {tr} & {ob} \\\\")
            last = reg_
        t += ["\\bottomrule", "\\end{tabular}", "\\end{table*}"]
        (gd / "tab_regions.tex").write_text("\n".join(t) + "\n")
    if sto:
        lat = sto["lat"]
        t = ["\\begin{table}[t]", "\\caption{The same upstream query (result set and incomplete flag) on seven engines, "
             "synthetic base workflow, mean latency and ratio to the label-checking graph store, 95\\% BCa intervals "
             "over seeds. Every engine returned the same answers. Durable: data on a local file; reads come from the "
             "page or block cache. The SPARQL engines and the view run on a per-principal materialized view, whose "
             "build cost is not in these numbers (Section~\\ref{sec:stores}).}", "\\label{tab:stores}",
             "\\centering\\footnotesize", "\\begin{tabular}{@{}llrrr@{}}", "\\toprule",
             "Engine & Runtime, durability & Root & L1 & Ratio (L1) \\\\", "\\midrule"]
        rt = {"graph": "Python, memory", "graph_view": "Python, memory", "sql_memory": "C, memory",
              "sql_file": "C, durable", "rdflib": "Python, memory", "oxigraph_mem": "Rust, memory",
              "oxigraph_disk": "Rust, durable"}
        for e in ENGINES:
            a, b = lat.get(("synthetic", "root", "upstream", e)), lat.get(("synthetic", "L1", "upstream", e))
            if not a:
                continue
            r, lo, hi = b["ratio"]
            rr = f"{r:.1f} ({lo:.1f}--{hi:.1f})" if r >= 1 else f"{r:.2f} ({lo:.2f}--{hi:.2f})"
            t.append(f"{ENGINE_LABEL[e]} & {rt[e]} & {_us(a['mean'][0])} & {_us(b['mean'][0])} & {rr} \\\\")
        t += ["\\bottomrule", "\\end{tabular}", "\\end{table}"]
        txt = "\n".join(t) + "\n"
        (gd / "tab_stores.tex").write_text(txt.replace("\\begin{tabular}", "\\resizebox{\\columnwidth}{!}{\\begin{tabular}", 1)
                                           .replace("\\end{tabular}", "\\end{tabular}}", 1))

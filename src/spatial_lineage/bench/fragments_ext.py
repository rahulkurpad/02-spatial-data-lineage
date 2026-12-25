"""LaTeX macros and tables for the fairness, spatial, policy, A1, declassification and Earth-observation results."""

from __future__ import annotations

import json
import statistics
from pathlib import Path

from .. import prov_export
from ..sql_store import SqlStore

CFG = {"base": "Base", "deep": "Deep", "wide": "Wide"}
KINDN = {"path": "Path", "upstream": "Up", "upstream_1hop": "UpOne"}
WORD = ["Zero", "One", "Two", "Three", "Four", "Five", "Six"]


def _nan(x) -> bool:
    return x is None or (isinstance(x, float) and x != x)


def _f1(x):
    return "n/a" if _nan(x) else f"{x:.1f}"


def _pc(x, d=0):
    return "n/a" if _nan(x) else f"{100 * x:.{d}f}\\%"


def _us(x):
    if _nan(x):
        return "n/a"
    if x >= 10000:
        return f"{x / 1000:,.1f}".replace(",", "{,}") + "\\,ms"
    return f"{x:,.0f}".replace(",", "{,}") + "\\,$\\mu$s"


def _n0(x):
    return "n/a" if _nan(x) else f"{x:,.0f}".replace(",", "{,}")


def _ci(m, lo, hi, d=1):
    return f"{m:.{d}f} ({lo:.{d}f}--{hi:.{d}f})"


def ext_macros(M, data: dict, out: Path) -> None:
    new_macros(M, data)
    # ------------------------------------------------------------------ SQL baseline fairness
    fr = {(r["cfg"], r["kind"], r["num"], r["den"]): r for r in data.get("fair_ratio", [])}
    fl = {(r["cfg"], r["kind"], r["variant"]): r for r in data.get("fair", [])}
    for cfg, cn in CFG.items():
        for kind, kn in KINDN.items():
            fast = "sql_early_stop" if kind == "path" else "sql_one_pass"
            slow = "sql_materialize_all" if kind == "path" else "sql_two_pass"
            a, b, c = fr.get((cfg, kind, slow, "graph")), fr.get((cfg, kind, fast, "graph")), fr.get((cfg, kind, slow, fast))
            if a:
                M.set(f"fair{cn}{kn}Orig", _ci(a["ratio"], a["ci_lo"], a["ci_hi"]))
            if b:
                M.set(f"fair{cn}{kn}Fair", _ci(b["ratio"], b["ci_lo"], b["ci_hi"]))
            if c:
                M.set(f"fair{cn}{kn}Gain", _ci(c["ratio"], c["ci_lo"], c["ci_hi"]))
    for kind, kn in KINDN.items():
        fast = "sql_early_stop" if kind == "path" else "sql_one_pass"
        slow = "sql_materialize_all" if kind == "path" else "sql_two_pass"
        for tag, num in (("Orig", slow), ("Fair", fast)):
            vals = [r["ratio"] for (cfg, k, n, d), r in fr.items() if k == kind and n == num and d == "graph"]
            if vals:
                M.set(f"fair{kn}{tag}Lo", _f1(min(vals)))
                M.set(f"fair{kn}{tag}Hi", _f1(max(vals)))
    M.set("nFairCfgs", str(len({k[0] for k in fl})))

    # ------------------------------------------------------------------ planar spatial predicates
    spr = data.get("sp_ratio", [])
    sp = data.get("sp", [])
    for cfg, cn in CFG.items():
        if cfg == "wide":
            continue
        for mode in ("anchored", "uniform"):
            rs = [r for r in spr if r["cfg"] == cfg and r["mode"] == mode and r["num"] == "sql_window_first"
                  and r["den"] == "sql_closure_first"]
            if rs:
                md = mode.capitalize()
                M.set(f"spat{cn}{md}WfLo", f"{min(r['ratio'] for r in rs):.2f}")
                M.set(f"spat{cn}{md}WfHi", f"{max(r['ratio'] for r in rs):.2f}")
        cl = [r["mean_closure"] for r in sp if r["cfg"] == cfg and r["mode"] == "anchored" and r["engine"] == "graph"]
        if cl:
            M.set(f"spat{cn}Closure", _f1(sum(cl) / len(cl)))
        rs = [r for r in spr if r["cfg"] == cfg and r["den"] == "graph" and r["num"] == "sql_closure_first"]
        if rs:
            M.set(f"spat{cn}ClosureOverGraphLo", _f1(min(r["ratio"] for r in rs)))
            M.set(f"spat{cn}ClosureOverGraphHi", _f1(max(r["ratio"] for r in rs)))
    uni = [r for r in sp if r["mode"] == "uniform" and r["engine"] == "graph" and r["cfg"] == "base"]
    anc = [r for r in sp if r["mode"] == "anchored" and r["engine"] == "graph"]
    if uni:
        M.set("spatEmptyUniformMax", _pc(max(r["empty_rate"] for r in uni)))
        M.set("spatEmptyUniformMin", _pc(min(r["empty_rate"] for r in uni)))
    if anc:
        M.set("spatEmptyAnchored", _pc(max(r["empty_rate"] for r in anc)))
    wv = sorted({r["window_frac"] for r in sp})
    if wv:
        M.set("spatWinLoPc", f"{100 * wv[0]:g}\\%")
        M.set("spatWinHiPc", f"{100 * wv[-1]:g}\\%")
    plan = [ln for ln in SqlStore().explain_spatial(True) if "VIRTUAL TABLE" in ln]
    M.set("spatPlanWindow", plan[0].replace("SCAN t VIRTUAL TABLE ", "") if plan else "n/a")
    plan0 = [ln for ln in SqlStore().explain_spatial(False) if "VIRTUAL TABLE" in ln]
    M.set("spatPlanClosure", "no R*Tree scan" if not plan0 else plan0[0])

    # ------------------------------------------------------------------ policy
    pol = {(r["p_restricted"], r["principal"]): r for r in data["pol"]}
    prs = sorted({k[0] for k in pol})
    base_pr = 0.03 if 0.03 in prs else prs[0]
    for pn, q in (("L0", "LZero"), ("L1", "LOne"), ("L2", "LTwo")):
        r = pol.get((base_pr, pn))
        if r:
            M.set(f"pol{q}Hidden", _pc(r["naive_hidden_rate"]))
            M.set(f"pol{q}ViewUs", _us(r["upstream_view_us"]))
            M.set(f"pol{q}ViewBuild", f"{r['view_build_ms']:.0f}")
            M.set(f"pol{q}EnfUs", _us(r["upstream_graph_us"]))
    tot = data["pol_total"]
    M.set("nUpstreamQueries", _n0(tot["upstream_queries"]))
    M.set("nOracleNontrivial", _n0(tot["nontrivial"]))
    M.set("nOracleNontrivialOk", _n0(tot["nontrivial_ok"]))
    M.set("nOracleControls", _n0(tot["queries"] - tot["nontrivial"]))
    M.set("nUpstreamHidden", _n0(tot["hidden_nonempty_nontrivial"]))
    M.set("nUpstreamNontrivial", _n0(tot["upstream_nontrivial"]))
    M.set("viewOk", "all" if tot["view_ok"] == tot["queries"] else f"{tot['view_ok']} of {tot['queries']}")
    lo = [r for r in data["pol"] if r["principal"] in ("L0", "L1", "L2")]
    M.set("polMinHidden", _pc(min(r["naive_hidden_rate"] for r in lo)))
    M.set("polMaxHidden", _pc(max(r["naive_hidden_rate"] for r in lo)))
    M.set("polBasePr", f"{base_pr:g}")
    pred = {(r["engine"], r["kind"], r["variant"]): r for r in data["pred"]}
    for eng, en in (("graph", "Graph"), ("sql", "Sql")):
        for kind, kn in (("upstream", "Up"), ("downstream", "Down")):
            for var, vn in (("root", "Root"), ("compartment_checked", "Comp")):
                r = pred.get((eng, kind, var))
                if r:
                    M.set(f"pred{vn}{en}{kn}", _ci(r["ratio"], r["ratio_lo"], r["ratio_hi"], 2))
    for var, vn in (("root", "Root"), ("compartment_checked", "Comp")):
        vals = [r["ratio"] for r in data["pred"] if r["variant"] == var]
        M.set(f"pred{vn}Max", _pc(max(vals) - 1))
        M.set(f"pred{vn}Min", _pc(min(vals) - 1))

    # ------------------------------------------------------------------ declassification sweep
    dc = data.get("declass", [])
    if dc:
        top = max(r["p_restricted"] for r in dc)
        vals = sorted({r["p_declass"] for r in dc})
        M.set("declassPr", f"{top:g}")
        M.set("declassHiVal", f"{vals[-1]:g}")
        for v, vn in ((vals[0], "Lo"), (vals[-1], "Hi")):
            rr = [x["realized_level2"] for x in dc if x["p_restricted"] == top and x["p_declass"] == v]
            M.set(f"declassRealized{vn}", _pc(sum(rr) / len(rr), 0))
        M.set("declassVals", ", ".join(f"{v:g}" for v in vals))
        for pn, q in (("L0", "Zero"), ("L1", "One")):
            for v, vn in ((vals[0], "Lo"), (vals[-1], "Hi")):
                r = next((x for x in dc if x["principal"] == pn and x["p_restricted"] == top and x["p_declass"] == v), None)
                if r:
                    M.set(f"declass{q}{vn}Hidden", _pc(r["hidden"]))
                    M.set(f"declass{q}{vn}None", _pc(r["none_div"]))
                    M.set(f"declass{q}{vn}Out", _pc(r["out_div"]))
                    M.set(f"declass{q}{vn}Vis", _pc(r["visible_frac"]))

    # ------------------------------------------------------------------ A1 violations
    a1 = data.get("a1", [])
    if a1:
        pvs = sorted({r["p_violate"] for r in a1})
        M.set("aoneVals", ", ".join(f"{v:g}" for v in pvs))
        for i, pv in enumerate(pvs):
            rs = [r for r in a1 if r["p_violate"] == pv]
            n = sum(r["n_queries"] for r in rs)
            chg = sum(r["changed"] * r["n_queries"] for r in rs)
            flag = sum(r["changed_flag"] * r["n_queries"] for r in rs)
            sets = sum(r["changed_set"] * r["n_queries"] for r in rs)
            if i == 0:
                M.set("aoneNZero", _n0(n))
                M.set("aoneChangedZeroCount", _n0(chg))
            M.set(f"aoneChanged{WORD[i]}", _pc(chg / n, 1))
            M.set(f"aoneFlag{WORD[i]}", _pc(flag / n, 1))
            M.set(f"aoneSet{WORD[i]}", _pc(sets / n, 1))
            M.set(f"aoneViol{WORD[i]}", _pc(sum(r["violating_share"] for r in rs) / len(rs), 1))
            M.set(f"aoneVal{WORD[i]}", f"{pv:g}")
        M.set("aoneChangedLast", _pc(chg / n, 0))
        M.set("aoneViolLast", _pc(sum(r["violating_share"] for r in rs) / len(rs), 0))
        M.set("aoneStoresAgree", _pc(min(r["stores_agree"] for r in a1), 0))
        M.set("aoneQueries", _n0(sum(r["n_queries"] for r in a1)))

    # ------------------------------------------------------------------ Earth observation
    eo = data.get("eo")
    if eo:
        wl = eo["workload"]
        for k, nm in (("events", "Versions"), ("nodes", "Nodes"), ("edges", "Edges"), ("datatakes", "Datatakes"),
                      ("snapshot_items", "Items"), ("max_derivation_depth", "Depth"), ("composites", "Composites"),
                      ("classifications", "Classes"), ("maps", "Maps"), ("items_bbox_only", "BboxOnly"),
                      ("l1c_without_l2a", "NoLTwoA"), ("reprocessed_tile_keys", "ReprocessedKeys")):
            v = wl.get(("totals", k))
            if v is not None:
                M.set(f"eo{nm}", _n0(v))
        for pl, nm in (("L1C", "LOneC"), ("L2A", "LTwoA"), ("L2SP", "LTwoSP"), ("L1TP", "LOneTP"), ("L1GT", "LOneGT"),
                       ("L3", "LThree"), ("L3-LC", "LC"), ("L4", "Map"), ("L0", "LZero")):
            v = wl.get(("versions_by_plevel", pl))
            if v is not None:
                M.set(f"eoN{nm}", _n0(v))
        M.set("eoNLandsatOne", _n0(wl.get(("versions_by_plevel", "L1TP"), 0) + wl.get(("versions_by_plevel", "L1GT"), 0)))
        tot = sum(v for (g, k), v in wl.items() if g == "versions_by_level")
        for lv, nm in (("0", "Open"), ("1", "Generalised"), ("2", "Restricted")):
            v = wl.get(("versions_by_level", lv), 0)
            M.set(f"eoShare{nm}", _pc(v / tot, 0))
        M.set("eoCrsList", ", ".join(k.replace("EPSG:", "") for (g, k) in sorted(wl) if g == "versions_by_crs"))
        up = wl.get(("upstream_closure_mean", "L4"))
        if up is not None:
            M.set("eoMapClosure", _f1(up))
            M.set("eoLCClosure", _f1(wl[("upstream_closure_mean", "L3-LC")]))
        q = eo["queries"]
        for kind, pl, nm in (("upstream", "L4", "UpMap"), ("upstream", "L2A", "UpLTwoA"), ("downstream", "L0", "DownLZero")):
            for eng, en in (("graph", "Graph"), ("sql", "Sql"), ("rdf", "Rdf")):
                r = q.get((kind, pl, eng))
                if r:
                    M.set(f"eo{nm}{en}", _us(r["mean_us"]))
                    M.set(f"eo{nm}{en}Size", _f1(r["size"]))
        rdf = [r for (k, pl, e), r in q.items() if e == "rdf"]
        if rdf:
            M.set("eoRdfAgree", _pc(sum(r["agree"] * r["n"] for r in rdf) / sum(r["n"] for r in rdf), 0))
            gq = [q[(k, pl, "graph")]["mean_us"] for (k, pl, e) in q if e == "rdf"]
            rq = [r["mean_us"] for r in rdf]
            M.set("eoRdfOverGraphLo", f"{min(a / b for a, b in zip(rq, gq)):.0f}")
            M.set("eoRdfOverGraphHi", f"{max(a / b for a, b in zip(rq, gq)):.0f}")
        M.set("eoStoresAgree", _pc(min(r["agree"] for e, r in [(k[2], r) for k, r in q.items() if k[2] != "rdf"]), 0))
        sp = eo["spatial"]
        km_all = sorted({k[1] for k in sp})
        kmx = km_all[-1]
        M.set("eoWinKm", f"{2 * kmx:g}")
        M.set("eoWinKmSmall", f"{2 * km_all[0]:g}")
        kmid = km_all[1] if len(km_all) > 1 else km_all[0]
        M.set("eoWinKmMid", f"{2 * kmid:g}")
        for crs in ("EPSG:4326", "EPSG:3857", "EPSG:32632", "EPSG:32633"):
            tag = crs.replace("EPSG:", "").replace("4326", "Geo").replace("3857", "Merc").replace("32632", "UtmA").replace("32633", "UtmB")
            for km, kn in ((km_all[0], "Small"), (kmid, "Mid"), (kmx, "Large")):
                r = sp[(crs, km)]
                M.set(f"eoSp{tag}{kn}Exact", _f1(r["exact"]))
                M.set(f"eoSp{tag}{kn}Over", _pc(r["bbox_over"], 1))
                M.set(f"eoSp{tag}{kn}OtherCrs", _pc(r["other_crs"], 0))
                M.set(f"eoSp{tag}{kn}NativeFn", _pc(r["fn_rate"], 0))
            r = sp[(crs, kmx)]
            M.set(f"eoSp{tag}Closure", _f1(r["closure"]))
        small_over = [sp[(c, km_all[0])]["bbox_over"] for c in ("EPSG:4326", "EPSG:3857", "EPSG:32632", "EPSG:32633")]
        mid_over = [sp[(c, kmid)]["bbox_over"] for c in ("EPSG:4326", "EPSG:3857", "EPSG:32632", "EPSG:32633")]
        M.set("eoOverSmallLo", _pc(min(small_over), 0))
        M.set("eoOverSmallHi", _pc(max(small_over), 0))
        M.set("eoOverMidLo", _pc(min(mid_over), 0))
        M.set("eoOverMidHi", _pc(max(mid_over), 0))
        M.set("eoOverLargeMax", _pc(max(sp[(c, kmx)]["bbox_over"] for c in ("EPSG:4326", "EPSG:3857", "EPSG:32632", "EPSG:32633")), 0))
        M.set("eoSpCellQueries", _n0(sp[("EPSG:4326", kmx)]["n"]))
        allr = list(sp.values())
        M.set("eoSpAgree", _pc(min(r["agree"] for r in allr), 0))
        M.set("eoSpOracle", _pc(min(r["oracle"] for r in allr), 0))
        pairs = [p for r in allr for p in r["pair"]]
        M.set("eoSpPair", _pc(sum(pairs) / len(pairs), 0) if pairs else "n/a")
        M.set("eoSpQueries", _n0(sum(r["n"] for r in allr)))
        M.set("eoSpWindowFirstOverClosure", _f1(sum(r["lat_window"] for r in allr) / sum(r["lat_closure"] for r in allr)))
        pol = eo["policy"]
        for pn, nm in (("L0", "LZero"), ("L1", "LOne"), ("L2", "LTwo"), ("L3", "LThree")):
            r = pol.get(pn)
            if r:
                M.set(f"eoPol{nm}Visible", _pc(r["visible"], 0))
                M.set(f"eoPol{nm}Enforced", _f1(r["enforced"]))
                M.set(f"eoPol{nm}Hidden", _pc(r["hidden"], 0))
                M.set(f"eoPol{nm}OutDiv", _pc(r["out_div"], 0))
                M.set(f"eoPol{nm}OutExtra", _f1(r["out_extra"]))
                M.set(f"eoPol{nm}NoneExtra", _f1(r["none_extra"]))
        M.set("eoPolOracle", _pc(min(r["oracle"] for r in pol.values()), 0))
        M.set("eoPolMutChanged", _n0(sum(r["mut"] for r in pol.values())))
        M.set("eoPolQueries", _n0(sum(r["n"] for r in pol.values())))
        pv = eo["prov"]
        M.set("provViolations", _n0(pv[("eo", "violations")]))
        M.set("provInstances", _n0(sum(v for (d, k), v in pv.items() if k.startswith("checked:"))))
        M.set("provChecks", str(sum(1 for (d, k) in pv if k.startswith("checked:"))))
        M.set("provRoundtrip", "matched" if pv[("eo", "roundtrip_match")] == 1 else "did not match")
        M.set("provTriples", _n0(pv[("eo", "rdf_triples")]))
        M.set("provGeoms", _n0(pv[("eo", "geometry_literals")]))
        M.set("provSparqlChecked", _n0(pv[("eo", "sparql_upstream_checked")]))
        M.set("provSparqlAgree", _n0(pv[("eo", "sparql_upstream_agree")]))
        M.set("provEntities", _n0(pv[("eo", "records:entity")]))
        M.set("provDerivations", _n0(pv[("eo", "records:wasDerivedFrom")]))
        bl = eo.get("baseline", {})
        if bl:
            root, l1 = bl["root"], bl["L1"]
            M.set("baseChangedTiles", _n0(root["L4"]["inputs"]))
            for pl, nm in (("L3", "Comp"), ("L3-LC", "Class"), ("L4", "Map")):
                M.set(f"base{nm}Hit", _n0(root[pl]["impacted"]))
                M.set(f"base{nm}Total", _n0(root[pl]["total"]))
                M.set(f"base{nm}Asset", _n0(root[pl]["asset_level"]))
                M.set(f"base{nm}HitOne", _n0(l1[pl]["impacted"]))
                M.set(f"base{nm}TotalOne", _n0(l1[pl]["total"]))
            M.set("baseMapPc", _pc(root["L4"]["impacted"] / root["L4"]["total"], 0))
            M.set("baseMapAssetPc", _pc(root["L4"]["asset_level"] / root["L4"]["total"], 0))
            M.set("baseAgree", "all" if all(v["agree"] and v["oracle"] for d in bl.values() for v in d.values()) else "not all")
            M.set("baseLatGraph", _us(root["L4"]["lat_graph"]))
            M.set("baseLatSql", _us(root["L4"]["lat_sql"]))
    env = json.loads((out / "environment.json").read_text()) if (out / "environment.json").exists() else {}
    snap = json.loads((Path(__file__).resolve().parents[3] / "data" / "eo_snapshot.json").read_text())
    M.set("eoRetrieved", snap.get("retrieved_utc", "n/a")[:10])
    M.set("eoSnapshotHash", (env.get("eo_snapshot_sha256") or "n/a")[:16])
    M.set("eoSnapshotHashFull", env.get("eo_snapshot_sha256") or "n/a")
    M.set("envCodeHash", (env.get("code_tree_sha256") or "n/a")[:16])
    M.set("envCodeHashFull", env.get("code_tree_sha256") or "n/a")
    M.set("envCodeDirty", "dirty" if env.get("code_dirty") else "clean")
    M.set("envRdflib", env.get("rdflib", ""))
    M.set("envProv", env.get("prov", ""))


def new_macros(M, data: dict) -> None:
    """Macros for the identifier audit, the reprocessing case study, the spatial sample design and the call cost."""
    eo = data.get("eo") or {}
    rp = eo.get("repro") or {}
    if rp:
        r = rp["rows"]
        g = lambda grp, key: float(r[(grp, key)])  # noqa: E731
        M.set("eoKeysSameStrip", _n0(g("audit", "keys_repeated_same_datastrip")))
        M.set("eoKeysAdjStrips", _n0(g("audit", "keys_repeated_adjacent_datastrips")))
        M.set("eoLTwoAItems", _n0(g("audit", "l2a_items")))
        M.set("eoLinkUnique", _n0(g("audit", "l2a_unique_identifier_match")))
        M.set("eoLinkUniqueAgree", _n0(g("audit", "l2a_unique_time_rule_agrees")))
        M.set("eoLinkAmbig", _n0(g("audit", "l2a_ambiguous_identifier_match")))
        M.set("eoLinkAmbigEarlier", _n0(g("audit", "l2a_ambiguous_with_earlier_l1c")))
        M.set("eoLinkLagMedianH", f"{g('audit', 'lag_hours_median_unique'):.1f}")
        M.set("eoLinkLagMaxH", f"{g('audit', 'lag_hours_max_unique'):.0f}")
        M.set("eoLateLOneC", _n0(g("lag_over_30d", "l1c_05.11")))
        M.set("eoLateLTwoA", _n0(g("lag_over_30d", "l2a_05.11")))
        M.set("eoLateMaxDays", _n0(g("lag_over_30d", "l1c_max_days")))
        M.set("eoReproAssets", _n0(g("cases", "reprocessed_assets")))
        M.set("eoReproLOneC", _n0(g("cases", "reprocessed_assets_l1c")))
        M.set("eoReproLTwoA", _n0(g("cases", "reprocessed_assets_l2a")))
        for coll, cn in (("l1c", "LOneC"), ("l2a", "LTwoA")):
            for ver, vn in (("05.10", "Old"), ("05.11", "New")):
                M.set(f"eoBase{vn}{cn}", _n0(g("baseline_items", f"{coll}_{ver}")))
        M.set("eoBaseOldLast", _date(r[("baseline_last_proc_day", "l1c_05.10")]))
        M.set("eoBaseNewFirst", _date(r[("baseline_first_proc_day", "l1c_05.11")]))
        cases = rp["cases"]
        for start, sn in (("L1C", "LOneC"), ("L2A", "LTwoA")):
            cs = [c for c in cases if c["plevel"] == start and float(c["cloud_max"]) == 30.0]
            if cs:
                M.set(f"eoCase{sn}Gap", f"{statistics.median(float(c['gap_hours']) for c in cs) / 24:.0f}")
                M.set(f"eoCase{sn}Agree", _n0(sum(int(c["stores_agree"]) and int(c["oracle_ok"]) for c in cs)))
                M.set(f"eoCase{sn}Assets", _n0(len(cs)))
            for sfx, tag in (("", ""), ("_c100", "Full")):
                for pl, pn in (("L2A", "LTwoA"), ("L3", "Comp"), ("L3-LC", "Class"), ("L4", "Map")):
                    for grp, gn in (("union_only_old", "Stale"), ("union_asset_level", "Asset"), ("union_new", "New")):
                        key = (f"{grp}_{start}{sfx}", pl)
                        M.set(f"eoCase{tag}{sn}{gn}{pn}", _n0(float(r[key])) if key in r else "0")
        full = [c for c in cases if float(c["cloud_max"]) == 100.0]
        M.set("eoCaseFullAgree", _n0(sum(int(c["stores_agree"]) and int(c["oracle_ok"]) and int(c["compare_stores_agree"]) for c in full)))
        M.set("eoCaseFullTotal", _n0(len(full)))
        M.set("eoCaseAllAgree", _n0(sum(int(c["stores_agree"]) and int(c["oracle_ok"]) and int(c["compare_stores_agree"]) for c in cases)))
        M.set("eoCaseAllTotal", _n0(len(cases)))
    d = eo.get("sp_design")
    if d:
        M.set("eoSpPairs", _n0(d["pairs"]))
        M.set("eoSpRowsAll", _n0(d["rows"]))
        M.set("eoSpDistinct", _n0(d["distinct_answers"]))
        M.set("eoSpDisagreePairs", _n0(d["disagree_pairs"]))
        M.set("eoSpUpper", _pc(d["upper"], 1))
        sp = eo["spatial"]
        kms = sorted({k[1] for k in sp})
        for km, nm in ((kms[0], "Small"), (kms[1] if len(kms) > 1 else kms[0], "Mid"), (kms[-1], "Large")):
            r = sp[("EPSG:4326", km)]
            e, lo, hi = r["over_ci"]
            M.set(f"eoOver{nm}Ci", f"{_pc(e, 1)} (95\\% cluster CI {_pc(lo, 1)} to {_pc(hi, 1)})")
            M.set(f"eoOver{nm}Est", _pc(e, 1))
    cc = data.get("callcost")
    if cc:
        lat = cc["lat"]
        for e, nm in (("graph", "Graph"), ("sql_memory", "SqlMem"), ("sql_file", "SqlFile"),
                      ("sqlite_select_1", "SelectOne"), ("sqlite_indexed_lookup", "Indexed")):
            M.set(f"cc{nm}", _us(lat[e][0]))
        for e, nm in (("sql_memory", "SqlMem"), ("sql_file", "SqlFile"), ("sqlite_select_1", "SelectOne"),
                      ("sqlite_indexed_lookup", "Indexed")):
            m, lo, hi = cc["ratio_to_graph"][e]
            M.set(f"cc{nm}Ratio", _ci(m, lo, hi))
        M.set("ccSeeds", str(cc["n_seeds"]))


def _date(yyyymmdd: str) -> str:
    return f"{yyyymmdd[:4]}-{yyyymmdd[4:6]}-{yyyymmdd[6:]}"


def ext_tables(gd: Path, data: dict) -> None:
    # PROV / ISO mapping
    t = ["\\begin{table}[t]", "\\caption{Mapping of model elements to W3C PROV-DM and PROV-O terms and to ISO 19115-3 "
         "lineage schema elements. ``(none)'' means no element of the lineage schema covers it. The ISO column is read "
         "from the public XML implementation schema (\\texttt{mrl} 1.0), not from the standard text.}",
         "\\label{tab:mapping}", "\\centering\\scriptsize", "\\begin{tabular}{@{}llll@{}}", "\\toprule",
         "Model & PROV-DM & PROV-O / vocabulary & ISO 19115-3 \\\\", "\\midrule"]
    for model, dm, po, iso, _note in prov_export.MAPPING:
        t.append(f"{model} & {dm} & \\texttt{{{po}}} & {iso} \\\\")
    t += ["\\bottomrule", "\\end{tabular}", "\\end{table}"]
    (gd / "tab_mapping.tex").write_text(_fit(t))

    eo = data.get("eo")
    if eo:
        pv = eo["prov"]
        t = ["\\begin{table}[t]", "\\caption{PROV-CONSTRAINTS subset checked on the exported Earth-observation graph "
             "(instances checked; every check passed unless a violation count is shown).}", "\\label{tab:checks}",
             "\\centering\\scriptsize", "\\begin{tabular}{@{}llr@{}}", "\\toprule", "Check & Constraint & Instances \\\\",
             "\\midrule"]
        for name, cid, _desc in prov_export.CHECKS:
            n = pv.get(("eo", f"checked:{name}"))
            if n is not None:
                t.append(f"{name} & {cid} & {_n0(n)} \\\\")
        t += ["\\bottomrule", "\\end{tabular}", "\\end{table}"]
        (gd / "tab_checks.tex").write_text(_fit(t))

        wl = eo["workload"]
        rows = [("L0", "datatake", "catalogue id", "L0"), ("L1C", "Sentinel-2 L1C tile", "catalogue", "L1C"),
                ("L2A", "Sentinel-2 L2A tile", "catalogue", "L2A"), ("L1TP", "Landsat L1 (TP)", "catalogue", "L1TP"),
                ("L1GT", "Landsat L1 (GT)", "catalogue", "L1GT"), ("L2SP", "Landsat L2 SR", "catalogue", "L2SP"),
                ("L3", "monthly composite", "modeled", "L3"), ("L3-LC", "land-cover map", "modeled", "L3-LC"),
                ("L4", "delivered map", "modeled", "L4")]
        t = ["\\begin{table}[t]", "\\caption{Earth-observation workload: versions per processing level, mean footprint "
             "area and mean closure sizes (30 sampled versions per level). Records marked catalogue come from the STAC "
             "snapshot; modeled steps are defined in Section~\\ref{sec:eo}.}", "\\label{tab:eo}", "\\centering\\scriptsize",
             "\\begin{tabular}{@{}llrrrr@{}}", "\\toprule",
             "Level & Product & Versions & Footprint (km$^2$) & Upstream & Downstream \\\\", "\\midrule"]
        for pl, name, src, _ in rows:
            n = wl.get(("versions_by_plevel", pl))
            if n is None:
                continue
            t.append(f"\\texttt{{{pl}}} & {name} ({src}) & {_n0(n)} & {_n0(wl[('footprint_km2_mean', pl)])} & "
                     f"{_f1(wl[('upstream_closure_mean', pl)])} & {_f1(wl[('downstream_closure_mean', pl)])} \\\\")
        t += ["\\bottomrule", "\\end{tabular}", "\\end{table}"]
        (gd / "tab_eo.tex").write_text(_fit(t))

        sp = eo["spatial"]
        kms = sorted({k[1] for k in sp})
        t = ["\\begin{table}[t]", "\\caption{Exact CRS-aware predicate against a reprojected bounding box, by window "
             "size, on the catalogue workload. Hits are mean ancestors of a delivered map inside the window. The box "
             "excess is the same in all four window CRSs, so one value is shown; its interval resamples the "
             "\\eoSpPairs{} (window centre, map) pairs, which are the independent units, not the \\eoSpRowsAll{} rows. "
             "The shares of exact hits in another CRS are in Fig.~\\ref{fig:eo}c.}",
             "\\label{tab:eospatial}", "\\centering\\footnotesize", "\\begin{tabular}{@{}rrrr@{}}", "\\toprule",
             "Window side & Mean closure & Exact hits & Box excess (95\\% CI) \\\\", "\\midrule"]
        for km in kms:
            r = sp[("EPSG:4326", km)]
            e, lo, hi = r["over_ci"]
            t.append(f"{2 * km:g}\\,km & {_f1(r['closure'])} & {_f1(r['exact'])} & +{_pc(e, 1)} ({_pc(lo, 1)} to {_pc(hi, 1)}) \\\\")
        t += ["\\bottomrule", "\\end{tabular}", "\\end{table}"]
        (gd / "tab_eospatial.tex").write_text("\n".join(t) + "\n")

        q = eo["queries"]
        t = ["\\begin{table}[t]", "\\caption{Query latency on the Earth-observation workload (mean over the sampled versions of each row, 24 per row at most; "
             "descriptive, no interval, since the workload is one fixed snapshot). RDF is an in-memory rdflib graph queried by a SPARQL property path "
             "over the PROV-O export, without policy.}", "\\label{tab:eoq}", "\\centering\\footnotesize",
             "\\begin{tabular}{@{}llrrrr@{}}", "\\toprule", "Query & Start level & Result & Graph & SQLite & RDF \\\\",
             "\\midrule"]
        for kind, pl in (("upstream", "L4"), ("upstream", "L3-LC"), ("upstream", "L2A"), ("downstream", "L0"),
                         ("downstream", "L1C"), ("downstream", "L2A")):
            g, s, rd_ = q.get((kind, pl, "graph")), q.get((kind, pl, "sql")), q.get((kind, pl, "rdf"))
            if g:
                t.append(f"{kind} & \\texttt{{{pl}}} & {_f1(g['size'])} & {_us(g['mean_us'])} & {_us(s['mean_us'])} & "
                         f"{_us(rd_['mean_us']) if rd_ else '--'} \\\\")
        for kind in ("path", "compare"):
            g, s = q.get((kind, "L4", "graph")), q.get((kind, "L4", "sql"))
            if g:
                t.append(f"{kind} & \\texttt{{L4}} & {_f1(g['size'])} & {_us(g['mean_us'])} & {_us(s['mean_us'])} & -- \\\\")
        t += ["\\bottomrule", "\\end{tabular}", "\\end{table}"]
        (gd / "tab_eoq.tex").write_text("\n".join(t) + "\n")

    if eo and eo.get("repro"):
        t = ["\\begin{table}[t]", "\\caption{Impact of the reprocessing observed in the snapshot: the datastrip tile "
             "products that the catalogue lists twice (same tile, sensing time and datastrip, different processing time). "
             "Stale: versions downstream of the earlier run but not of the later one. Asset-level: versions downstream "
             "of any version of an affected asset. Counts are unions over the affected assets. The L1C-to-L2A links are "
             "inferred; composites, land-cover maps and delivered maps are modeled. The second pair of columns lifts "
             "the 30\\% cloud limit of the composite rule.}", "\\label{tab:repro}",
             "\\centering\\footnotesize", "\\begin{tabular}{@{}llrrrr@{}}", "\\toprule",
             " & & \\multicolumn{2}{c}{Cloud $\\le$ 30\\%} & \\multicolumn{2}{c}{No cloud limit} \\\\",
             "\\cmidrule(lr){3-4}\\cmidrule(lr){5-6}",
             "Reprocessed & Counted & Stale & Asset-level & Stale & Asset-level \\\\", "\\midrule"]
        for start, sn, lab in (("L1C", "LOneC", "L1C tile products"), ("L2A", "LTwoA", "L2A tile products")):
            first = True
            for pl, pn, nm in (("L2A", "LTwoA", "L2A tile"), ("L3", "Comp", "composite"), ("L3-LC", "Class", "land cover"),
                               ("L4", "Map", "delivered map")):
                if start == "L2A" and pl == "L2A":
                    continue
                t.append(f"{lab if first else ''} & {nm} & \\eoCase{sn}Stale{pn}{{}} & \\eoCase{sn}Asset{pn}{{}} & "
                         f"\\eoCaseFull{sn}Stale{pn}{{}} & \\eoCaseFull{sn}Asset{pn}{{}} \\\\")
                first = False
            t.append("\\midrule")
        t[-1] = "\\bottomrule"
        t += ["\\end{tabular}", "\\end{table}"]
        (gd / "tab_repro.tex").write_text("\n".join(t) + "\n")

    if eo and eo.get("baseline"):
        bl = eo["baseline"]
        t = ["\\begin{table}[t]", "\\caption{What-if scenario defined by the author, not an observed reprocessing: versions downstream of the "
             "\\baseChangedTiles{} L2A tiles produced under the later baseline, by level. Version-aware lineage counts the "
             "versions that actually descend from those tiles; an asset-level view marks every version of an affected "
             "asset. Principal L1 sees only the versions its labels permit.}", "\\label{tab:baseline}",
             "\\centering\\scriptsize", "\\begin{tabular}{@{}llrrr@{}}", "\\toprule",
             "Principal & Level & Impacted (version-aware) & Impacted (asset-level) & Visible versions \\\\", "\\midrule"]
        for pn, lab in (("root", "unrestricted"), ("L1", "L1")):
            for pl, nm in (("L3", "composite"), ("L3-LC", "land cover"), ("L4", "delivered map")):
                r = bl[pn][pl]
                t.append(f"{lab} & {nm} & {r['impacted']} & {r['asset_level']} & {r['total']} \\\\")
        t += ["\\bottomrule", "\\end{tabular}", "\\end{table}"]
        (gd / "tab_baseline.tex").write_text(_fit(t))

    # fairness table
    fl = {(r["cfg"], r["kind"], r["variant"]): r for r in data.get("fair", [])}
    fr = {(r["cfg"], r["kind"], r["num"], r["den"]): r for r in data.get("fair_ratio", [])}
    if fl:
        t = ["\\begin{table}[t]", "\\caption{Effect of the SQL formulation on the SQLite/graph latency ratio (mean of "
             "per-seed ratios, 95\\% BCa interval over seeds). Original: the path query materializes every reachable row "
             "and the upstream query walks the closure again for the incomplete flag. Tuned: the path query stops at "
             "the target and upstream carries placeholders in one pass. The ratio mixes data model, language runtime "
             "and durability.}", "\\label{tab:fair}", "\\centering\\footnotesize",
             "\\begin{tabular}{@{}llrrr@{}}", "\\toprule", "Query & SQL form & Base workflow & Depth 32 & Fan-in 8 \\\\",
             "\\midrule"]
        for kind, lab, slow, fast in (("path", "path", "sql_materialize_all", "sql_early_stop"),
                                      ("upstream", "upstream", "sql_two_pass", "sql_one_pass")):
            for form, var in (("original", slow), ("tuned", fast)):
                cells = []
                for cfg in ("base", "deep", "wide"):
                    r = fr.get((cfg, kind, var, "graph"))
                    cells.append(_ci(r["ratio"], r["ci_lo"], r["ci_hi"]) if r else "--")
                t.append(f"{lab if form == 'original' else ''} & {form} & " + " & ".join(cells) + " \\\\")
            t.append("\\midrule")
        t[-1] = "\\bottomrule"
        t += ["\\end{tabular}", "\\end{table}"]
        (gd / "tab_fair.tex").write_text("\n".join(t) + "\n")


def _fit(lines):
    txt = "\n".join(lines) + "\n"
    return txt.replace("\\begin{tabular}", "\\resizebox{\\columnwidth}{!}{\\begin{tabular}", 1).replace(
        "\\end{tabular}", "\\end{tabular}}", 1)

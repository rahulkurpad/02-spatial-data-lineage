"""Experiments on the Earth-observation workload built from public STAC metadata (see ../eo.py)."""

from __future__ import annotations

import hashlib
import random
import statistics
import sys
import time
from pathlib import Path

from .. import geo, prov_export
from ..eo import CLOUD_MAX, build_eo_workload, window_around
from ..graph_store import GraphStore
from ..model import Principal
from ..oracle import Oracle, naive_upstream
from ..sql_store import SqlStore
from .common import Rows, measure, measure_kind, normalise, size_of

ROOT = Principal.root()
CENTERS = {"munich": (11.576, 48.137), "west": (11.35, 47.95), "east": (12.35, 48.25)}
WINDOW_CRS = ["EPSG:4326", "EPSG:3857", "EPSG:32632", "EPSG:32633"]


def _log(msg: str) -> None:
    print(f"[{time.strftime('%H:%M:%S')}] {msg}", file=sys.stderr, flush=True)


def _depths(events) -> dict[int, int]:
    d: dict[int, int] = {}
    for e in events:
        d[e["out"]["id"]] = 1 + max((d[v[0]] for v in e["in"]), default=-1)
    return d


def _pick(rng, ids, n):
    return rng.sample(ids, min(n, len(ids)))


def exp_eo(P, out: Path) -> None:
    w = build_eo_workload()
    g, s = GraphStore(), SqlStore()
    g.ingest_many(w.events)
    s.ingest_many(w.events)
    assert g.dump() == s.dump()
    rng = random.Random(2024)
    prs_base = {"L1": Principal(1, frozenset())}
    by_pl: dict[str, list[int]] = {}
    for e in w.events:
        by_pl.setdefault(e["out"]["plevel"], []).append(e["out"]["id"])
    n_q = P["eo_queries"]

    # ------------------------------------------------------------ workload description
    wl = Rows(["group", "key", "value"])
    for k, v in w.stats.items():
        if isinstance(v, (int, float)):
            wl.add(group="totals", key=k, value=v)
    wl.add(group="totals", key="nodes", value=g.stats()["nodes"])
    wl.add(group="totals", key="edges", value=g.stats()["edges"])
    for pl, ids in sorted(by_pl.items()):
        wl.add(group="versions_by_plevel", key=pl, value=len(ids))
    crs_count: dict[str, int] = {}
    for e in w.events:
        crs_count[e["out"]["crs"]] = crs_count.get(e["out"]["crs"], 0) + 1
    for k, v in sorted(crs_count.items()):
        wl.add(group="versions_by_crs", key=k, value=v)
    depth = _depths(w.events)
    wl.add(group="totals", key="max_derivation_depth", value=max(depth.values()))
    lvl_count: dict[int, int] = {}
    for e in w.events:
        lvl_count[e["out"]["lvl"]] = lvl_count.get(e["out"]["lvl"], 0) + 1
    for k, v in sorted(lvl_count.items()):
        wl.add(group="versions_by_level", key=str(k), value=v)
    for pl, ids in sorted(by_pl.items()):
        areas = []
        for v in ids:
            fp = w.footprints[v]
            ring = geo.footprint_ring(fp["bbox"], fp["geom"])
            areas.append(geo.ring_area_km2(ring))
        wl.add(group="footprint_km2_mean", key=pl, value=round(statistics.mean(areas), 1))
        sample = _pick(rng, ids, 30)
        sizes = [len(g.upstream(v, ROOT)[0]) for v in sample]
        wl.add(group="upstream_closure_mean", key=pl, value=round(statistics.mean(sizes), 1))
        down = [len(g.downstream(v, ROOT)) for v in sample]
        wl.add(group="downstream_closure_mean", key=pl, value=round(statistics.mean(down), 1))
    wl.write(out / "eo_workload.csv")
    _log("eo: workload described")

    # ------------------------------------------------------------ queries on both stores and an RDF baseline
    doc = prov_export.export_prov_json(g, unit="days")
    rg = prov_export.to_rdf(doc, g)
    q = Rows(["kind", "source_plevel", "qi", "engine", "lat_us", "lat_min_us", "size", "agree"])
    plan = [("upstream", "L4"), ("upstream", "L3-LC"), ("upstream", "L2A"), ("upstream", "L1C"),
            ("downstream", "L0"), ("downstream", "L1C"), ("downstream", "L2A")]
    for kind, pl in plan:
        for qi, v in enumerate(_pick(rng, by_pl[pl], n_q)):
            engines = {"graph": g, "sql": s}
            lats, mins, res = measure_kind(engines, kind, (v,), ROOT, rng, P["reps"])
            agree = int(normalise(kind, res["graph"]) == normalise(kind, res["sql"]))
            rdf_agree = ""
            rdf_lat = None
            if kind == "upstream":
                runs = []
                for _ in range(min(2, P["reps"])):
                    t0 = time.perf_counter_ns()
                    r = prov_export.sparql_upstream(rg, v)
                    runs.append((time.perf_counter_ns() - t0) / 1000.0)
                rdf_lat = statistics.median(runs)
                rdf_agree = int(r == res["graph"][0])
            for name in engines:
                q.add(kind=kind, source_plevel=pl, qi=qi, engine=name, lat_us=round(lats[name], 3),
                      lat_min_us=round(mins[name], 3), size=size_of(kind, res[name]), agree=agree)
            if rdf_lat is not None:
                q.add(kind=kind, source_plevel=pl, qi=qi, engine="rdf", lat_us=round(rdf_lat, 3),
                      lat_min_us=round(min(runs), 3), size=len(r), agree=rdf_agree)
        _log(f"eo: {kind} from {pl} done")
    maps = by_pl["L4"]
    by_asset: dict[int, list[tuple[int, int]]] = {}
    for e in w.events:
        if e["out"]["plevel"] == "L4":
            by_asset.setdefault(e["out"]["asset"], []).append((e["out"]["seq"], e["out"]["id"]))
    pairs = [(a[1], b[1]) for lst in by_asset.values() for a, b in zip(sorted(lst), sorted(lst)[1:])]
    for qi, (a, b) in enumerate(_pick(rng, pairs, n_q)):
        lats, mins, res = measure_kind({"graph": g, "sql": s}, "compare", (a, b), ROOT, rng, P["reps"])
        for name in ("graph", "sql"):
            q.add(kind="compare", source_plevel="L4", qi=qi, engine=name, lat_us=round(lats[name], 3),
                  lat_min_us=round(mins[name], 3), size=size_of("compare", res[name]),
                  agree=int(res["graph"] == res["sql"]))
    for qi, v in enumerate(_pick(rng, maps, n_q)):
        anc = sorted(x for x in g.upstream(v, ROOT)[0] if w.footprints[x]["plevel"] == "L0")
        if not anc:
            continue
        t = rng.choice(anc)
        lats, mins, res = measure_kind({"graph": g, "sql": s}, "path", (v, t), ROOT, rng, P["reps"])
        for name in ("graph", "sql"):
            q.add(kind="path", source_plevel="L4", qi=qi, engine=name, lat_us=round(lats[name], 3),
                  lat_min_us=round(mins[name], 3), size=size_of("path", res[name]),
                  agree=int(normalise("path", res["graph"]) == normalise("path", res["sql"])))
    q.write(out / "eo_queries.csv")

    # ------------------------------------------------------------ CRS-aware spatial predicates
    sp = Rows(["crs", "half_km", "center", "qi", "closure", "n_exact", "n_bbox", "n_native", "native_fp",
               "native_fn", "exact_other_crs", "engines_agree",
               "exact_digest", "oracle_ok", "crs_pair_equal", "lat_graph_us", "lat_window_first_us", "lat_closure_first_us"])
    orc = Oracle(g.dump(), ROOT)
    srcs = _pick(rng, maps, n_q)
    native: dict[int, tuple[float, float, float, float]] = {}

    def native_box(x: int):
        """Footprint bounding box in the product's own CRS (what a catalogue that stores native boxes would hold)."""
        if x not in native:
            n = g.nodes[x]
            ring = geo.footprint_ring(n.bbox, n.geom)
            pts = [geo.from_lonlat(n.crs, px, py) for px, py in ring]
            native[x] = geo.ring_bbox(pts)
        return native[x]

    for km in P["eo_windows_km"]:
        for cname, (lon, lat) in CENTERS.items():
            for crs in WINDOW_CRS:
                win = window_around(lon, lat, km, crs)
                ring = geo.window_ring(win, crs)
                wbox = geo.ring_bbox(ring)
                for qi, v in enumerate(srcs):
                    anc = g.upstream(v, ROOT)[0]
                    exact = g.spatial_upstream(v, win, ROOT, crs=crs)
                    n_bbox = sum(1 for x in anc if geo.planar_hit(g.nodes[x].bbox, wbox))
                    nat = {x for x in anc if geo.planar_hit(native_box(x), win)}
                    fns = {"g": lambda v=v: g.spatial_upstream(v, win, ROOT, crs=crs),
                           "w": lambda v=v: s.spatial_upstream(v, win, ROOT, use_rtree=True, crs=crs),
                           "c": lambda v=v: s.spatial_upstream(v, win, ROOT, use_rtree=False, crs=crs)}
                    lats, _m, res = measure(fns, rng, P["reps"])
                    ok = int(res["g"] == res["w"] == res["c"])
                    ook = int(orc.spatial_upstream(v, win, crs) == exact)
                    pair = ""
                    if crs == "EPSG:3857":
                        (lx0, ly0), (lx1, ly1) = geo.to_lonlat(crs, win[0], win[1]), geo.to_lonlat(crs, win[2], win[3])
                        pair = int(g.spatial_upstream(v, (lx0, ly0, lx1, ly1), ROOT, crs="EPSG:4326") == exact)
                    other = sum(1 for x in exact if g.nodes[x].crs != crs)
                    sp.add(crs=crs, half_km=km, center=cname, qi=qi, closure=len(anc), n_exact=len(exact),
                           n_bbox=n_bbox, n_native=len(nat), native_fp=len(nat - exact),
                           native_fn=len(exact - nat), exact_other_crs=other, engines_agree=ok, oracle_ok=ook,
                           crs_pair_equal=pair,
                           exact_digest=hashlib.sha256(",".join(map(str, sorted(exact))).encode()).hexdigest()[:12],
                           lat_graph_us=round(lats["g"], 3), lat_window_first_us=round(lats["w"], 3),
                           lat_closure_first_us=round(lats["c"], 3))
        _log(f"eo: spatial windows {km} km done")
    sp.write(out / "eo_spatial.csv")

    # ------------------------------------------------------------ impact of a processing-baseline change
    base_rows = Rows(["principal", "plevel", "impacted", "total", "asset_level", "changed_inputs", "stores_agree",
                      "oracle_ok", "lat_graph_us", "lat_sql_us"])
    latest_base = max(e["act"]["sw"] for e in w.events if e["out"]["plevel"] == "L2A")
    changed = [e["out"]["id"] for e in w.events if e["out"]["plevel"] == "L2A" and e["act"]["sw"] == latest_base]
    asset_of = {e["out"]["id"]: e["out"]["asset"] for e in w.events}
    versions_of_asset: dict[int, list[int]] = {}
    for vid, a in asset_of.items():
        versions_of_asset.setdefault(a, []).append(vid)
    for pname, p in (("root", ROOT), ("L1", prs_base["L1"])):
        orc_p = Oracle(g.dump(), p)

        def impact(store, p=p):
            out: set[int] = set()
            for v in changed:
                out |= store.downstream(v, p)
            return out

        lats, _m, res = measure({"graph": lambda: impact(g), "sql": lambda: impact(s)}, rng, P["reps"])
        ok = int(res["graph"] == res["sql"])
        oracle_ok = int(res["graph"] == set().union(*(orc_p.downstream(v) for v in changed)))
        hit = res["graph"]
        hit_assets = {asset_of[v] for v in hit}
        for pl in ("L3", "L3-LC", "L4"):
            tot = [v for v in by_pl[pl] if v in orc_p.vis]
            n_imp = sum(1 for v in tot if v in hit)
            n_asset = sum(1 for v in tot if asset_of[v] in hit_assets)
            base_rows.add(principal=pname, plevel=pl, impacted=n_imp, total=len(tot), asset_level=n_asset,
                          changed_inputs=len(changed), stores_agree=ok, oracle_ok=oracle_ok,
                          lat_graph_us=round(lats["graph"], 3), lat_sql_us=round(lats["sql"], 3))
    base_rows.write(out / "eo_baseline.csv")
    _log("eo: baseline-change impact done")

    # ------------------------------------------------------------ policy on the EO labels
    pol = Rows(["principal", "qi", "visible_frac", "oracle_ok", "hidden", "none_div", "out_div", "enforced",
                "none_extra", "out_extra", "mut_changed"])
    dump = g.dump()
    n_ver = len(g.version_ids())
    prs = {"L0": Principal(0, frozenset()), "L1": Principal(1, frozenset()), "L2": Principal(2, frozenset()),
           "L3": Principal(3, frozenset())}
    for pname, p in prs.items():
        o = Oracle(dump, p)
        vis_frac = sum(1 for v in g.version_ids() if v in o.vis) / n_ver
        kept = [e for e in w.events if p.sees(e["out"]["lvl"], e["out"]["cmp"])]
        g1 = GraphStore()
        g1.ingest_many(kept)
        vis_maps = [v for v in maps if v in o.vis]
        for qi, v in enumerate(_pick(rng, vis_maps, n_q)):
            enforced, flag = g.upstream(v, p)
            ok = int(enforced == o.upstream(v)[0] and s.upstream(v, p) == (enforced, flag))
            nn = naive_upstream(g, v, p, "none")
            no = naive_upstream(g, v, p, "output")
            mut = int(g1.upstream(v, p) != (enforced, flag) or g1.downstream(v, p) != g.downstream(v, p))
            pol.add(principal=pname, qi=qi, visible_frac=round(vis_frac, 5), oracle_ok=ok,
                    hidden=int(len(nn) - len(no) > 0), none_div=int(len(nn - enforced) > 0),
                    out_div=int(len(no - enforced) > 0), enforced=len(enforced), none_extra=len(nn - enforced),
                    out_extra=len(no - enforced), mut_changed=mut)
    pol.write(out / "eo_policy.csv")
    _log("eo: policy done")

    # ------------------------------------------------------------ PROV export, validation and RDF
    pv = Rows(["dataset", "metric", "value"])
    for dname, store, document in (("eo", g, doc),):
        rep = prov_export.validate_prov_json(document)
        for name, n in sorted(rep["checked"].items()):
            pv.add(dataset=dname, metric=f"checked:{name}", value=n)
        pv.add(dataset=dname, metric="violations", value=len(rep["violations"]))
        for kind in ("entity", "activity", "agent", "used", "wasGeneratedBy", "wasDerivedFrom"):
            pv.add(dataset=dname, metric=f"records:{kind}", value=len(document.get(kind, {})))
        rt = prov_export.prov_json_roundtrip(document)
        pv.add(dataset=dname, metric="roundtrip_match", value=int(rt["match"]))
        pv.add(dataset=dname, metric="rdf_triples", value=len(rg))
        pv.add(dataset=dname, metric="geometry_literals",
               value=sum(1 for _ in rg.triples((None, None, None)) if "geosparql#asWKT" in str(_[1])))
    sample = _pick(rng, by_pl["L4"] + by_pl["L3-LC"] + by_pl["L2A"], n_q)
    agree = sum(int(prov_export.sparql_upstream(rg, v) == g.upstream(v, ROOT)[0]) for v in sample)
    pv.add(dataset="eo", metric="sparql_upstream_checked", value=len(sample))
    pv.add(dataset="eo", metric="sparql_upstream_agree", value=agree)
    pv.write(out / "eo_prov.csv")
    _log("eo: prov done")


def _hours(a: str, b: str) -> float:
    from datetime import datetime
    pa, pb = (datetime.fromisoformat(x.replace("Z", "+00:00")) for x in (a, b))
    return (pb - pa).total_seconds() / 3600.0


def exp_eo_reprocessing(P, out: Path) -> None:
    """Identifier audit of the catalogue links and a case study of the reprocessing observed in the snapshot."""
    from ..eo import _tile_key, datastrip_token, duplicate_key_classes, load_snapshot

    snap = load_snapshot()
    items = snap["items"]
    l1c = [f for f in items if f["collection"] == "sentinel-2-l1c"]
    l2a = [f for f in items if f["collection"] == "sentinel-2-l2a"]
    rows = Rows(["group", "key", "value"])

    # ---- 1. identifier audit: tile/time rule against datastrip-identifier rule
    repro, multi = duplicate_key_classes(l1c)
    rows.add(group="audit", key="tile_keys", value=len({_tile_key(f) for f in l1c}))
    rows.add(group="audit", key="keys_repeated_same_datastrip", value=len(repro))
    rows.add(group="audit", key="keys_repeated_adjacent_datastrips", value=len(multi))
    by_key: dict[tuple, list[dict]] = {}
    for f in l1c:
        by_key.setdefault(_tile_key(f), []).append(f)
    n_unique = n_ambig = agree_unique = rule_precedes = 0
    lags_unique: list[float] = []
    lags_ambig: list[float] = []
    for a in l2a:
        cand = by_key.get(_tile_key(a), [])
        same = [t for t in cand if datastrip_token(t) == datastrip_token(a)]
        before = [t for t in cand if t["properties"]["processing:datetime"] <= a["properties"]["processing:datetime"]]
        rule = max(before, key=lambda t: (t["properties"]["processing:datetime"], t["id"])) if before else None
        if len(same) == 1:
            n_unique += 1
            agree_unique += int(rule is not None and rule["id"] == same[0]["id"])
            lags_unique.append(_hours(same[0]["properties"]["processing:datetime"], a["properties"]["processing:datetime"]))
        elif len(same) > 1:
            n_ambig += 1
            before_same = [t for t in same if t in before]
            pick = max(before_same, key=lambda t: (t["properties"]["processing:datetime"], t["id"])) if before_same else None
            rule_precedes += int(pick is not None)
            if pick is not None:
                lags_ambig.append(_hours(pick["properties"]["processing:datetime"], a["properties"]["processing:datetime"]))
    rows.add(group="audit", key="l2a_items", value=len(l2a))
    rows.add(group="audit", key="l2a_unique_identifier_match", value=n_unique)
    rows.add(group="audit", key="l2a_unique_time_rule_agrees", value=agree_unique)
    rows.add(group="audit", key="l2a_ambiguous_identifier_match", value=n_ambig)
    rows.add(group="audit", key="l2a_ambiguous_with_earlier_l1c", value=rule_precedes)
    rows.add(group="audit", key="lag_hours_median_unique", value=round(statistics.median(lags_unique), 2))
    rows.add(group="audit", key="lag_hours_max_unique", value=round(max(lags_unique), 2))
    if lags_ambig:
        rows.add(group="audit", key="lag_hours_max_ambiguous", value=round(max(lags_ambig), 2))

    # ---- 2. observed processing lag and baseline window
    def lag_days(f):
        return _hours(f["properties"]["datetime"], f["properties"]["processing:datetime"]) / 24.0

    for coll, fs in (("l1c", l1c), ("l2a", l2a)):
        for ver in ("05.10", "05.11"):
            sel = [f for f in fs if f["properties"]["processing:version"] == ver]
            procs = sorted(f["properties"]["processing:datetime"] for f in sel)
            rows.add(group="baseline_items", key=f"{coll}_{ver}", value=len(sel))
            rows.add(group="baseline_first_proc_day", key=f"{coll}_{ver}", value=procs[0][:10].replace("-", ""))
            rows.add(group="baseline_last_proc_day", key=f"{coll}_{ver}", value=procs[-1][:10].replace("-", ""))
            rows.add(group="lag_over_30d", key=f"{coll}_{ver}", value=sum(1 for f in sel if lag_days(f) > 30))
    rows.add(group="lag_over_30d", key="l1c_max_days", value=round(max(lag_days(f) for f in l1c), 1))

    # ---- 3. lineage queries on the real reprocessing cases
    cases = Rows(["cloud_max", "asset", "plevel", "n_versions", "gap_hours", "old_down", "new_down", "only_old", "both",
                  "asset_level", "only_old_L2A", "only_old_L3", "only_old_L3-LC", "only_old_L4", "stores_agree",
                  "oracle_ok", "compare_stores_agree", "supersedes_ok"])
    for cm, sfx in ((CLOUD_MAX, ""), (100.0, "_c100")):
        w = build_eo_workload(cloud_max=cm)
        g, s = GraphStore(), SqlStore()
        g.ingest_many(w.events)
        s.ingest_many(w.events)
        orc = Oracle(g.dump(), ROOT)
        ev = {e["out"]["id"]: e for e in w.events}
        versions: dict[int, list[tuple[int, int]]] = {}
        for e in w.events:
            if e["out"]["plevel"] in ("L1C", "L2A"):
                versions.setdefault(e["out"]["asset"], []).append((e["out"]["seq"], e["out"]["id"]))
        multi_assets = {a: [v for _, v in sorted(vs)] for a, vs in versions.items() if len(vs) > 1}
        plevels = ("L2A", "L3", "L3-LC", "L4")
        for a, vs in sorted(multi_assets.items()):
            old, new = vs[0], vs[-1]
            d_old, d_new = g.downstream(old, ROOT), g.downstream(new, ROOT)
            d_all = set().union(*(g.downstream(v, ROOT) for v in vs))
            ok = int(all(g.downstream(v, ROOT) == s.downstream(v, ROOT) for v in vs))
            ook = int(all(g.downstream(v, ROOT) == orc.downstream(v) for v in vs))
            only = d_old - d_new
            pl = ev[old]["out"]["plevel"]
            cmp_g = g.compare(old, new, ROOT)
            cmp_ok = int(cmp_g == s.compare(old, new, ROOT))
            gap = (ev[new]["ts"] - ev[old]["ts"]) * 24.0
            sup = int(ev[new]["out"]["prev"] == old)
            cases.add(cloud_max=cm, asset=a, plevel=pl, n_versions=len(vs), gap_hours=round(gap, 1), old_down=len(d_old),
                      new_down=len(d_new), only_old=len(only), both=len(d_old & d_new), asset_level=len(d_all),
                      **{f"only_old_{p}": sum(1 for v in only if ev[v]["out"]["plevel"] == p) for p in plevels},
                      stores_agree=ok, oracle_ok=ook, compare_stores_agree=cmp_ok, supersedes_ok=sup)
        for start in ("L1C", "L2A"):
            sel = [vs for vs in multi_assets.values() if ev[vs[0]]["out"]["plevel"] == start]
            only_u: set[int] = set()
            new_u: set[int] = set()
            all_u: set[int] = set()
            for vs in sel:
                d_old, d_new = g.downstream(vs[0], ROOT), g.downstream(vs[-1], ROOT)
                only_u |= d_old - d_new
                new_u |= d_new
                all_u |= set().union(*(g.downstream(v, ROOT) for v in vs))
            for pl in plevels:
                rows.add(group=f"union_only_old_{start}{sfx}", key=pl, value=sum(1 for v in only_u if ev[v]["out"]["plevel"] == pl))
                rows.add(group=f"union_new_{start}{sfx}", key=pl, value=sum(1 for v in new_u if ev[v]["out"]["plevel"] == pl))
                rows.add(group=f"union_asset_level_{start}{sfx}", key=pl, value=sum(1 for v in all_u if ev[v]["out"]["plevel"] == pl))
        rows.add(group=f"cases{sfx}", key="reprocessed_assets", value=len(multi_assets))
        rows.add(group=f"cases{sfx}", key="reprocessed_assets_l1c", value=sum(1 for a in multi_assets if ev[multi_assets[a][0]]["out"]["plevel"] == "L1C"))
        rows.add(group=f"cases{sfx}", key="reprocessed_assets_l2a", value=sum(1 for a in multi_assets if ev[multi_assets[a][0]]["out"]["plevel"] == "L2A"))
    cases.write(out / "eo_reprocessing_cases.csv")
    rows.write(out / "eo_reprocessing.csv")
    _log("eo: reprocessing case study done")

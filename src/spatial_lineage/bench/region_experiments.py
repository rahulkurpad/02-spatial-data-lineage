"""Experiments over every committed region-year of catalogue metadata (data/eo_regions) and the public
traceability records (data/eo_traces).

Per region-year: the identifier audit, the observed reprocessing cases and their stale sets, the CRS-aware spatial
predicate against reprojected boxes, and the trace evidence. The same rules are applied to every region-year,
including Bavaria 2024, so the pooled analysis treats all of them alike. Latency is not measured here.
"""

from __future__ import annotations

import hashlib
import random
import sys
import time
from datetime import datetime
from pathlib import Path

from .. import geo
from ..eo import (
    CLOUD_MAX,
    _tile_key,
    build_eo_workload,
    datastrip_token,
    duplicate_key_classes,
    load_region_snapshot,
    load_traces,
    parse_s2_name,
    region_years,
    window_around,
)
from ..graph_store import GraphStore
from ..model import Principal
from ..oracle import Oracle
from ..sql_store import SqlStore
from .common import Rows

ROOT = Principal.root()
REL_CENTERS = {"c1": (0.36, 0.546), "c2": (0.219, 0.3125), "c3": (0.844, 0.6875)}
DS_FIELD = "_DS_"


def _log(msg: str) -> None:
    print(f"[{time.strftime('%H:%M:%S')}] {msg}", file=sys.stderr, flush=True)


def _hours(a: str, b: str) -> float:
    pa, pb = (datetime.fromisoformat(x.replace("Z", "+00:00")) for x in (a, b))
    return (pb - pa).total_seconds() / 3600.0


def centers_for(aoi) -> dict[str, tuple[float, float]]:
    x0, y0, x1, y1 = aoi
    return {k: (round(x0 + fx * (x1 - x0), 4), round(y0 + fy * (y1 - y0), 4)) for k, (fx, fy) in REL_CENTERS.items()}


def window_crss(lon: float, lat: float, aoi) -> list[str]:
    """EPSG:4326, EPSG:3857 and the two UTM zones that the area straddles, in the centre's hemisphere."""
    z0, z1 = geo.utm_zone_of(aoi[0], lat), geo.utm_zone_of(aoi[2], lat)
    return ["EPSG:4326", "EPSG:3857", geo.utm_epsg(z0, lat >= 0), geo.utm_epsg(z1, lat >= 0)]


def shapely_hits(g: GraphStore, ids, win, crs: str) -> set[int]:
    """Independent check with shapely and pyproj (densified window, 200 points per side). Used only where the stores
    and the reference implementation disagree."""
    from pyproj import Transformer
    from shapely.geometry import Polygon

    t = Transformer.from_crs(crs, "EPSG:4326", always_xy=True)
    xs = [win[0] + (win[2] - win[0]) * i / 200 for i in range(201)]
    ys = [win[1] + (win[3] - win[1]) * i / 200 for i in range(201)]
    ring = ([(x, win[1]) for x in xs] + [(win[2], y) for y in ys] + [(x, win[3]) for x in xs[::-1]]
            + [(win[0], y) for y in ys[::-1]])
    wp = Polygon([t.transform(x, y) for x, y in ring])
    return {x for x in ids if Polygon(geo.footprint_ring(g.nodes[x].bbox, g.nodes[x].geom)).intersects(wp)}


def audit(snap: dict, add) -> None:
    items = snap["items"]
    l1c = [f for f in items if f["collection"] == "sentinel-2-l1c"]
    l2a = [f for f in items if f["collection"] == "sentinel-2-l2a"]
    for c in ("sentinel-2-l1c", "sentinel-2-l2a", "landsat-c2l1", "landsat-c2l2-sr"):
        add("items", c, sum(1 for f in items if f["collection"] == c))
    vers: dict[str, int] = {}
    for f in l1c + l2a:
        v = f["properties"].get("processing:version", "none")
        vers[v] = vers.get(v, 0) + 1
    for v, n in sorted(vers.items()):
        add("baseline_items", v, n)
    add("audit", "datastrip_token_missing", sum(1 for f in l1c + l2a if datastrip_token(f) is None))
    repro, multi = duplicate_key_classes(l1c)
    add("audit", "tile_keys", len({_tile_key(f) for f in l1c}))
    add("audit", "keys_repeated_same_datastrip", len(repro))
    add("audit", "keys_repeated_adjacent_datastrips", len(multi))
    by_key: dict[tuple, list[dict]] = {}
    for f in l1c:
        by_key.setdefault(_tile_key(f), []).append(f)
    n_unique = n_ambig = agree_unique = 0
    for a in l2a:
        cand = by_key.get(_tile_key(a), [])
        same = [t for t in cand if datastrip_token(t) == datastrip_token(a)]
        before = [t for t in cand if t["properties"]["processing:datetime"] <= a["properties"]["processing:datetime"]]
        rule = max(before, key=lambda t: (t["properties"]["processing:datetime"], t["id"])) if before else None
        if len(same) == 1:
            n_unique += 1
            agree_unique += int(rule is not None and rule["id"] == same[0]["id"])
        elif len(same) > 1:
            n_ambig += 1
    add("audit", "l2a_unique_identifier_match", n_unique)
    add("audit", "l2a_unique_time_rule_agrees", agree_unique)
    add("audit", "l2a_ambiguous_identifier_match", n_ambig)
    late = [f for f in l1c + l2a if _hours(f["properties"]["datetime"], f["properties"]["processing:datetime"]) > 720]
    add("audit", "processed_over_30d_after_sensing", len(late))


def reprocessing(snap: dict, add, cases: Rows, region: str, year: int) -> GraphStore:
    plevels = ("L2A", "L3", "L3-LC", "L4")
    g_out = None
    for cm in (CLOUD_MAX, 100.0):
        w = build_eo_workload(snap, cloud_max=cm)
        g, s = GraphStore(), SqlStore()
        g.ingest_many(w.events)
        s.ingest_many(w.events)
        if cm == CLOUD_MAX:
            assert g.dump() == s.dump()
            for k in ("events", "items_used", "datatakes", "composites", "classifications", "maps",
                      "l2a_without_l1c", "l1c_without_l2a"):
                add("workload", k, w.stats[k])
            add("workload", "versions", len(g.version_ids()))
            add("workload", "edges", g.stats()["edges"])
            g_out = (g, s, w)
        orc = Oracle(g.dump(), ROOT)
        ev = {e["out"]["id"]: e for e in w.events}
        versions: dict[int, list[tuple[int, int]]] = {}
        for e in w.events:
            if e["out"]["plevel"] in ("L1C", "L2A"):
                versions.setdefault(e["out"]["asset"], []).append((e["out"]["seq"], e["out"]["id"]))
        multi = {a: [v for _, v in sorted(vs)] for a, vs in versions.items() if len(vs) > 1}
        for a, vs in sorted(multi.items()):
            old, new = vs[0], vs[-1]
            d_old, d_new = g.downstream(old, ROOT), g.downstream(new, ROOT)
            d_all = set().union(*(g.downstream(v, ROOT) for v in vs))
            ok = int(all(g.downstream(v, ROOT) == s.downstream(v, ROOT) == orc.downstream(v) for v in vs))
            only = d_old - d_new
            cases.add(region=region, year=year, cloud_max=cm, asset=a, plevel=ev[old]["out"]["plevel"],
                      n_versions=len(vs), gap_hours=round((ev[new]["ts"] - ev[old]["ts"]) * 24.0, 1),
                      old_down=len(d_old), new_down=len(d_new), only_old=len(only), asset_level=len(d_all),
                      **{f"only_old_{p}": sum(1 for v in only if ev[v]["out"]["plevel"] == p) for p in plevels},
                      **{f"asset_{p}": sum(1 for v in d_all if ev[v]["out"]["plevel"] == p) for p in plevels},
                      stores_agree=ok, supersedes_ok=int(ev[new]["out"]["prev"] == old))
        sfx = "" if cm == CLOUD_MAX else "_c100"
        add(f"cases{sfx}", "reprocessed_assets", len(multi))
        def datatake(vid: int) -> int:
            while ev[vid]["out"]["plevel"] != "L0":
                vid = ev[vid]["in"][0][0]
            return vid

        add(f"cases{sfx}", "datatakes", len({datatake(vs[0]) for vs in multi.values()}))
    return g_out


def spatial(snap: dict, gsw, P, sp: Rows, region: str, year: int) -> None:
    g, s, w = gsw
    rng = random.Random(f"{region}-{year}-spatial")
    maps = sorted(e["out"]["id"] for e in w.events if e["out"]["plevel"] == "L4")
    srcs = rng.sample(maps, min(P["eo_queries"], len(maps)))
    orc = Oracle(g.dump(), ROOT)
    closures = {v: g.upstream(v, ROOT)[0] for v in srcs}
    for km in P["eo_windows_km"]:
        for cname, (lon, lat) in centers_for(snap["aoi_bbox_lonlat"]).items():
            for crs in window_crss(lon, lat, snap["aoi_bbox_lonlat"]):
                win = window_around(lon, lat, km, crs)
                wbox = geo.ring_bbox(geo.window_ring(win, crs))
                for qi, v in enumerate(srcs):
                    anc = closures[v]
                    exact = g.spatial_upstream(v, win, ROOT, crs=crs)
                    agree = int(exact == s.spatial_upstream(v, win, ROOT, use_rtree=True, crs=crs)
                                == s.spatial_upstream(v, win, ROOT, use_rtree=False, crs=crs))
                    ref = orc.spatial_upstream(v, win, crs)
                    adjudicated = ""
                    if ref != exact or not agree:
                        diff = ref ^ exact
                        adjudicated = int(shapely_hits(g, diff, win, crs) == (exact & diff))
                    sp.add(region=region, year=year, crs=crs, half_km=km, center=cname, qi=qi, closure=len(anc),
                           n_exact=len(exact), n_bbox=sum(1 for x in anc if geo.planar_hit(g.nodes[x].bbox, wbox)),
                           exact_other_crs=sum(1 for x in exact if g.nodes[x].crs != crs), engines_agree=agree,
                           oracle_ok=int(ref == exact), ref_only=len(ref - exact), store_only=len(exact - ref),
                           shapely_sides_with_stores=adjudicated,
                           exact_digest=hashlib.sha256(",".join(map(str, sorted(exact))).encode()).hexdigest()[:12])


def traces(snap: dict, add, tr_rows: Rows, region: str, year: int) -> None:
    tr = load_traces(region, year)
    if tr is None:
        add("traces", "available", 0)
        return
    add("traces", "available", 1)
    cat = {f["id"]: f for f in snap["items"] if f["source"] == "copernicus"}
    by_key: dict[tuple, list[str]] = {}
    for i in cat:
        n = parse_s2_name(i)
        if n:
            by_key.setdefault((n["mission"], n["level"], n["sensing"], n["orbit"], n["tile"]), []).append(i)
    repro_ids = set()
    for lvl in ("sentinel-2-l1c", "sentinel-2-l2a"):
        fs = [f for f in cat.values() if f["collection"] == lvl]
        rk, _ = duplicate_key_classes(fs)
        repro_ids |= {f["id"] for f in fs if _tile_key(f) in rk}
    obsolete_names = {t["name"][: -len(".SAFE.zip")] for t in tr["obsolete"] if t["name"].endswith(".SAFE.zip")}
    rand_dt = set(tr["datatakes_random"])
    add("traces", "obsolete_queries", len(tr["datatake_prefixes"]))
    add("traces", "obsolete_truncated", len(tr["truncated_prefixes"]))
    add("traces", "obsolete_records_in_region", len(tr["obsolete"]))
    add("traces", "obsolete_products_in_region", len(obsolete_names))
    add("traces", "obsolete_from_random_datatakes",
        sum(1 for n in obsolete_names if n[:3] + n[10:26] in rand_dt))
    add("traces", "random_datatake_products_in_catalogue",
        sum(1 for i in cat if i[:3] + i[10:26] in rand_dt))
    reasons = sorted({t["obsolescence"] or "" for t in tr["obsolete"]})
    add("traces", "obsolescence_reasons", len(reasons))
    looked = tr["by_name"]
    sampled = set(tr["sample_repeated"]) | set(tr["sample_random"])
    add("traces", "catalogue_products_looked_up", len(sampled))
    add("traces", "catalogue_products_with_trace", sum(1 for i in sampled if looked.get(i)))
    add("traces", "random_products_with_trace", sum(1 for i in tr["sample_random"] if looked.get(i)))
    add("traces", "random_products_looked_up", len(tr["sample_random"]))
    ds_checked = ds_agree = 0
    for i in sorted(sampled):
        recs = looked.get(i) or []
        f = cat.get(i)
        ds_names = sorted({x for t in recs for x in t["inputs"] if DS_FIELD in x})
        tok = datastrip_token(f) if f else None
        trace_tok = None
        if ds_names:
            parts = [p for p in ds_names[0].split("_") if p.startswith("S") and len(p) == 16]
            trace_tok = parts[0][1:] if parts else None
        if ds_names and tok:
            ds_checked += 1
            ds_agree += int(trace_tok == tok)
        events = sorted({t["event"] for t in recs})
        tr_rows.add(region=region, year=year, product=i, source="catalogue",
                    sample="repeated" if i in tr["sample_repeated"] else "random", in_catalogue=int(f is not None),
                    n_traces=len(recs), events="+".join(events), obsolete=int(i in obsolete_names),
                    datastrip_trace=trace_tok or "", datastrip_catalogue=tok or "",
                    replacement_in_catalogue="", reprocessed_key=int(i in repro_ids))
    l2a_recs = [t for i, recs in looked.items() if "_MSIL2A_" in i for t in (recs or [])]
    add("traces", "l2a_records_with_inputs", sum(1 for t in l2a_recs if t["inputs"]))
    add("traces", "l2a_inputs_naming_l1c", sum(1 for t in l2a_recs if any("L1C" in x for x in t["inputs"])))
    add("traces", "datastrip_checked", ds_checked)
    add("traces", "datastrip_agree", ds_agree)
    n_in_cat = n_repl = n_repl_same_ds = 0
    for i in sorted(obsolete_names):
        n = parse_s2_name(i)
        recs = looked.get(i) or []
        ds_names = sorted({x for t in recs for x in t["inputs"] if DS_FIELD in x})
        parts = [p for p in (ds_names[0].split("_") if ds_names else []) if p.startswith("S") and len(p) == 16]
        trace_tok = parts[0][1:] if parts else None
        repl = []
        if n:
            repl = [j for j in by_key.get((n["mission"], n["level"], n["sensing"], n["orbit"], n["tile"]), [])
                    if j != i and parse_s2_name(j)["generated"] > n["generated"]]
        same_ds = [j for j in repl if trace_tok and datastrip_token(cat[j]) == trace_tok]
        n_in_cat += int(i in cat)
        n_repl += int(bool(repl))
        n_repl_same_ds += int(bool(same_ds))
        tr_rows.add(region=region, year=year, product=i, source="obsolete", sample="", in_catalogue=int(i in cat),
                    n_traces=len(recs), events="+".join(sorted({t["event"] for t in recs})), obsolete=1,
                    datastrip_trace=trace_tok or "", datastrip_catalogue="",
                    replacement_in_catalogue=len(repl), reprocessed_key=int(i in repro_ids))
    add("traces", "obsolete_in_catalogue", n_in_cat)
    add("traces", "obsolete_with_newer_catalogue_product", n_repl)
    add("traces", "obsolete_with_newer_same_datastrip", n_repl_same_ds)
    older = []
    for key, ids in by_key.items():
        if len(ids) > 1:
            ids = sorted(ids, key=lambda j: parse_s2_name(j)["generated"])
            older += [j for j in ids[:-1] if j in repro_ids]
    add("traces", "catalogue_superseded_by_rule", len(older))
    add("traces", "catalogue_superseded_and_obsolete", sum(1 for j in older if j in obsolete_names))
    add("traces", "catalogue_superseded_looked_up", sum(1 for j in older if j in looked))
    add("traces", "catalogue_superseded_with_trace", sum(1 for j in older if looked.get(j)))


def exp_eo_regions(P, out: Path) -> None:
    rows = Rows(["region", "year", "group", "key", "value"])
    cases = Rows(["region", "year", "cloud_max", "asset", "plevel", "n_versions", "gap_hours", "old_down", "new_down",
                  "only_old", "asset_level", "only_old_L2A", "only_old_L3", "only_old_L3-LC", "only_old_L4",
                  "asset_L2A", "asset_L3", "asset_L3-LC", "asset_L4", "stores_agree", "supersedes_ok"])
    sp = Rows(["region", "year", "crs", "half_km", "center", "qi", "closure", "n_exact", "n_bbox", "exact_other_crs",
               "engines_agree", "oracle_ok", "ref_only", "store_only", "shapely_sides_with_stores", "exact_digest"])
    tr_rows = Rows(["region", "year", "product", "source", "sample", "in_catalogue", "n_traces", "events", "obsolete",
                    "datastrip_trace", "datastrip_catalogue", "replacement_in_catalogue", "reprocessed_key"])
    for region, year in region_years():
        snap = load_region_snapshot(region, year)

        def add(group, key, value, region=region, year=year):
            rows.add(region=region, year=year, group=group, key=key, value=value)

        add("meta", "retrieved_utc", snap["retrieved_utc"])
        audit(snap, add)
        gsw = reprocessing(snap, add, cases, region, year)
        spatial(snap, gsw, P, sp, region, year)
        traces(snap, add, tr_rows, region, year)
        _log(f"regions: {region} {year} done ({len(snap['items'])} items)")
    rows.write(out / "eo_regions.csv")
    cases.write(out / "eo_regions_cases.csv")
    sp.write(out / "eo_regions_spatial.csv")
    tr_rows.write(out / "eo_regions_traces.csv")


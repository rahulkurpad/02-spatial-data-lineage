"""Earth-observation workload built from a snapshot of public STAC item metadata.

Real inputs: Sentinel-2 L1C and L2A items (Copernicus) and Landsat Collection 2 Level-1 and Level-2 SR items (USGS)
over one area of interest and one year, with their real footprints, UTM zones, acquisition and processing times,
processing baselines and cloud cover. Real links: datatake to L1C tile (datatake identifier), L1C tile to L2A tile
(same MGRS tile, sensing time and orbit), Landsat L1 to L2 (same mission, WRS path/row, date and collection).
Modeled steps (not observed in any catalog): monthly rolling composites, land-cover classification with one
classifier update, and a delivered map; a sharing zone assigns restricted labels. Every event is derived from the
snapshot by fixed rules, so the workload is deterministic and needs no network.
"""

from __future__ import annotations

import gzip
import hashlib
import json
import math
import re
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

from . import geo

SNAPSHOT = Path(__file__).resolve().parents[2] / "data" / "eo_snapshot.json"
T0 = datetime(2024, 1, 1, tzinfo=timezone.utc)
CLOUD_MAX = 30.0
RESTRICTED_ZONE = (11.2, 48.3, 11.6, 48.5)
CLASSIFIER_SWITCH_DAY = 196.0
LEVELS_ORDER = ["L0", "L1C", "L2A", "L1TP", "L1GT", "L2SP", "L3", "L3-LC", "L4"]


def load_snapshot(path: Path | None = None) -> dict:
    return json.loads((path or SNAPSHOT).read_text())


DATA = SNAPSHOT.parent
REGIONS_DIR = DATA / "eo_regions"
TRACES_DIR = DATA / "eo_traces"


def region_years() -> list[tuple[str, int]]:
    """(region, year) pairs with committed catalogue metadata, from data/eo_regions/MANIFEST.json."""
    man = json.loads((REGIONS_DIR / "MANIFEST.json").read_text())
    have = {tuple(k.rsplit("_", 1)) for k in man["existing"]}
    have |= {tuple(k[: -len(".json.gz")].rsplit("_", 1)) for k in man["files"]}
    return sorted((r, int(y)) for r, y in have)


def load_region_snapshot(region: str, year: int) -> dict:
    man = json.loads((REGIONS_DIR / "MANIFEST.json").read_text())
    name = f"{region}_{year}"
    if name in man["existing"]:
        snap = load_snapshot(DATA.parent / man["existing"][name])
    else:
        snap = json.loads(gzip.decompress((REGIONS_DIR / f"{name}.json.gz").read_bytes()))
    return {**snap, "region": region, "year": year}


def load_traces(region: str, year: int) -> dict | None:
    path = TRACES_DIR / f"{region}_{year}.json.gz"
    return json.loads(gzip.decompress(path.read_bytes())) if path.exists() else None


S2_NAME = re.compile(r"(S2[ABCD])_MSI(L1C|L2A)_(\d{8}T\d{6})_N(\d{4})_R(\d{3})_T(\d\d[A-Z]{3})_(\d{8}T\d{6})")


def parse_s2_name(name: str) -> dict | None:
    """Fields of a Sentinel-2 product name: mission, level, datatake sensing start, baseline, relative orbit, tile and
    the product discriminator (generation time)."""
    m = S2_NAME.match(name)
    if not m:
        return None
    k = ("mission", "level", "sensing", "baseline", "orbit", "tile", "generated")
    return dict(zip(k, m.groups()))


def _days(iso: str, t0: datetime = T0) -> float:
    return (datetime.fromisoformat(iso.replace("Z", "+00:00")) - t0).total_seconds() / 86400.0


def _date_days(yyyymmdd: str, t0: datetime = T0) -> float:
    return (datetime.strptime(yyyymmdd, "%Y%m%d").replace(tzinfo=timezone.utc) - t0).total_seconds() / 86400.0


def epoch_of(snap: dict) -> datetime:
    """Start of the snapshot's query interval; event times are days since this instant."""
    return datetime.fromisoformat(snap.get("interval", "2024-01-01T00:00:00Z").split("/")[0].replace("Z", "+00:00"))


def zone_for(aoi: list[float]) -> tuple[float, float, float, float]:
    """Modeled restricted zone at the same relative position in any area of interest as RESTRICTED_ZONE has in the
    original Bavarian area (x 12.5-37.5 %, y 75-100 %)."""
    x0, y0, x1, y1 = aoi
    if [round(v, 6) for v in aoi] == [11.0, 47.7, 12.6, 48.5]:
        return RESTRICTED_ZONE
    w, h = x1 - x0, y1 - y0
    return (round(x0 + 0.125 * w, 6), round(y0 + 0.75 * h, 6), round(x0 + 0.375 * w, 6), round(y1, 6))


def _ring(coords) -> list[tuple[float, float]]:
    return [(float(x), float(y)) for x, y in coords]


def _parts(geom: dict) -> list[list[tuple[float, float]]]:
    """Outer rings of a Polygon or MultiPolygon footprint (the type is read from the coordinate nesting)."""
    c = geom["coordinates"]
    if isinstance(c[0][0][0], list):
        return [_ring(poly[0]) for poly in c]
    return [_ring(c[0])]


def _wraps_antimeridian(geom: dict) -> bool:
    """True for footprints split at, or spanning across, the antimeridian. No area of interest here is near it, so
    such items are catalogue search artefacts (the search matched their world-wide bounding box)."""
    parts = _parts(geom)
    return len(parts) > 1 and any(abs(x) >= 179.99 for r in parts for x, _ in r)


def _union_box(boxes):
    return (min(b[0] for b in boxes), min(b[1] for b in boxes), max(b[2] for b in boxes), max(b[3] for b in boxes))


@dataclass
class EoWorkload:
    events: list[dict]
    stats: dict
    footprints: dict[int, dict] = field(default_factory=dict)  # version id -> {plevel, crs, bbox, geom, ts}
    items: list[dict] = field(default_factory=list)


class _Builder:
    def __init__(self):
        self.n = 0
        self.events: list[dict] = []
        self.latest: dict[str, tuple[int, int]] = {}  # asset key -> (latest version id, its level)
        self.seq: dict[str, int] = {}
        self.asset_id: dict[str, int] = {}
        self.fp: dict[int, dict] = {}
        self.actors: dict[str, int] = {}

    def new_id(self) -> int:
        self.n += 1
        return self.n

    def actor(self, name: str) -> int:
        if name not in self.actors:
            self.actors[name] = self.new_id()
        return self.actors[name]

    def emit(self, ts, kind, sw, agent, loc, inputs, key, plevel, bbox, geom, crs, lvl):
        """inputs: list of (version id, version level, confidence, inferred)."""
        if key not in self.asset_id:
            self.asset_id[key] = self.new_id()
        prev = self.latest.get(key)
        vid = self.new_id()
        seq = self.seq.get(key, 0)
        self.seq[key] = seq + 1
        ins = [[v, max(lvl, vl), conf, inf, 0] for v, vl, conf, inf in inputs]
        for v, *_ in ins:
            assert self.fp[v]["ts"] < ts, (key, v)
        ev = {
            "eid": 0, "ts": round(ts, 5),
            "act": {"id": self.new_id(), "kind": kind, "sw": sw, "lvl": lvl, "cmp": -1},
            "agent": {"id": self.actor(agent)}, "loc": {"id": self.actor("loc:" + loc)},
            "in": ins,
            "out": {"id": vid, "asset": self.asset_id[key], "seq": seq, "bbox": [round(x, 6) for x in bbox],
                    "crs": crs, "sum": hashlib.sha256(f"{key}#{seq}".encode()).hexdigest()[:16],
                    "lvl": lvl, "cmp": -1, "prev": prev[0] if prev else None,
                    "slv": max(lvl, prev[1]) if prev else lvl, "plevel": plevel,
                    "geom": [list(p) for p in geom] if geom else None},
        }
        self.events.append(ev)
        self.latest[key] = (vid, lvl)
        self.fp[vid] = {"plevel": plevel, "crs": crs, "bbox": tuple(bbox), "geom": geom, "ts": ev["ts"], "key": key,
                        "lvl": lvl}
        return vid


def _norm_time(iso: str) -> str:
    """Sensing time at millisecond precision. The catalogue writes the same instant as ...T10:14:11.024Z in one
    collection and ...T10:14:11.024000Z in another."""
    t = datetime.fromisoformat(iso.replace("Z", "+00:00"))
    return t.strftime("%Y-%m-%dT%H:%M:%S.") + f"{t.microsecond // 1000:03d}Z"


def _tile_key(f: dict) -> tuple:
    p = f["properties"]
    return p["grid:code"], _norm_time(p["datetime"]), p["sat:relative_orbit"]


def datastrip_token(f: dict) -> str | None:
    """Sensing start of the datastrip (the ``S<yyyymmddThhmmss>`` field of ``eopf:datastrip_id``), shared by the
    L1C and L2A items made from the same datastrip. None when the identifier has no such field."""
    m = re.search(r"_S(\d{8}T\d{6})_N", f["properties"].get("eopf:datastrip_id", ""))
    return m.group(1) if m else None


def _duplicate_keys(items: list[dict]) -> set:
    seen: dict[tuple, int] = {}
    for f in items:
        seen[_tile_key(f)] = seen.get(_tile_key(f), 0) + 1
    return {k for k, n in seen.items() if n > 1}


def duplicate_key_classes(items: list[dict]) -> tuple[set, set]:
    """Split tile keys that occur more than once into reprocessing (the copies share one datastrip sensing start, so
    the same sensed data were processed again) and multi-datastrip (adjacent datastrips of one datatake that both
    cover the tile; the copies have different sensing starts and are not versions of each other)."""
    by_key: dict[tuple, list[dict]] = {}
    for f in items:
        by_key.setdefault(_tile_key(f), []).append(f)
    repro, multi = set(), set()
    for k, v in by_key.items():
        if len(v) < 2:
            continue
        (repro if len({datastrip_token(x) for x in v}) == 1 else multi).add(k)
    return repro, multi


def _asset_key(prefix: str, f: dict) -> str:
    """Asset identity of a Sentinel-2 tile product: tile, sensing time, orbit and datastrip. Processing runs of the
    same datastrip are versions of one asset."""
    g, _dt, orb = _tile_key(f)
    return f"{prefix}:{g}:{f['properties']['datetime']}:{orb}:{datastrip_token(f)}"


def _pair_l2a_to_l1c(l1c: list[dict], l2a: list[dict]) -> dict[str, list[dict]]:
    """Map each L1C item id to the L2A items derived from it.

    Items with the same MGRS tile, sensing time and orbit can exist several times, either as reprocessing of one
    datastrip or as copies from adjacent datastrips. An L2A item is linked to the latest L1C item of that key and of
    the same datastrip sensing start whose processing time is not later than its own. An L2A item with no such L1C
    item is left unlinked.
    """
    by_key: dict[tuple, list[dict]] = {}
    for f in l1c:
        by_key.setdefault(_tile_key(f), []).append(f)
    children: dict[str, list[dict]] = {}
    for a in sorted(l2a, key=lambda f: (f["properties"]["processing:datetime"], f["id"])):
        ok = [t for t in by_key.get(_tile_key(a), [])
              if t["properties"]["processing:datetime"] <= a["properties"]["processing:datetime"]
              and datastrip_token(t) == datastrip_token(a)]
        if ok:
            parent = max(ok, key=lambda t: (t["properties"]["processing:datetime"], t["id"]))
            children.setdefault(parent["id"], []).append(a)
    return children


def _utm_crs_of_grid(grid_code: str) -> str:
    """EPSG code of the WGS 84 UTM zone named by an MGRS grid code such as MGRS-32UPU."""
    return geo.utm_epsg(int(grid_code[5:7]), grid_code[7] >= "N")


def _rect(bbox) -> list[tuple[float, float]]:
    return geo.rect_ring(*bbox)


def build_eo_workload(snapshot: dict | None = None, cloud_max: float = CLOUD_MAX,
                      zone: tuple[float, float, float, float] | None = None) -> EoWorkload:
    snap = snapshot or load_snapshot()
    t0 = epoch_of(snap)
    zone = zone or zone_for(snap["aoi_bbox_lonlat"])

    def days(iso: str) -> float:
        return _days(iso, t0)

    def date_days(yyyymmdd: str) -> float:
        return _date_days(yyyymmdd, t0)
    b = _Builder()
    aoi = geo.rect_ring(*snap["aoi_bbox_lonlat"])
    wraps = {f["id"] for f in snap["items"] if _wraps_antimeridian(f["geometry"])}
    items = [f for f in snap["items"] if f["id"] not in wraps
             and any(geo.rings_intersect(r, aoi) for r in _parts(f["geometry"]))]
    n_bbox_only = len(snap["items"]) - len(items) - len(wraps)
    multi = [f["id"] for f in items if len(_parts(f["geometry"])) > 1]
    if multi:
        raise ValueError(f"multi-part footprint inside the area of interest is not supported: {multi[:3]}")
    zone_ring = geo.rect_ring(*zone)
    by_coll: dict[str, list[dict]] = {}
    for f in items:
        by_coll.setdefault(f["collection"], []).append(f)
    for lst in by_coll.values():
        lst.sort(key=lambda f: f["id"])

    # ---- Sentinel-2: datatake (L0) -> L1C tile -> L2A tile
    l1c = by_coll.get("sentinel-2-l1c", [])
    l2a_children = _pair_l2a_to_l1c(l1c, by_coll.get("sentinel-2-l2a", []))
    n_l2a_orphans = len(by_coll.get("sentinel-2-l2a", [])) - sum(len(v) for v in l2a_children.values())
    datatakes: dict[str, list[dict]] = {}
    for f in l1c:
        datatakes.setdefault(f["properties"]["eopf:datatake_id"], []).append(f)
    tile_l2a: dict[int, dict] = {}
    n_l1c_no_l2a = 0
    repro_keys, multi_keys = duplicate_key_classes(l1c)
    n_reprocessed, n_multi = len(repro_keys), len(multi_keys)

    def sentinel_chain(dt_id: str, tiles: list[dict]):
        boxes = [tuple(t["bbox"]) for t in tiles]
        sens = min(days(t["properties"]["datetime"]) for t in tiles)
        dt_vid = b.emit(sens, "acquire", "MSI-acquisition", "agent:ESA", "CDSE", [], f"datatake:{dt_id}", "L0",
                        _union_box(boxes), None, "EPSG:4326", 0)
        for t in sorted(tiles, key=lambda x: (x["properties"]["processing:datetime"], x["id"])):
            p = t["properties"]
            crs = _utm_crs_of_grid(p["grid:code"])
            vid1 = b.emit(days(p["processing:datetime"]), "L1C-processing", f"baseline-{p['processing:version']}",
                          "agent:ESA", "CDSE", [(dt_vid, 0, 1.0, 0)], _asset_key("s2-l1c", t), "L1C", t["bbox"],
                          _ring(t["geometry"]["coordinates"][0]), crs, 0)
            for a in l2a_children.get(t["id"], []):
                q = a["properties"]
                conf = 0.9 if q["processing:version"] == p["processing:version"] else 0.6
                vid2 = b.emit(max(days(q["processing:datetime"]), b.fp[vid1]["ts"] + 0.001), "L2A-processing",
                              f"baseline-{q['processing:version']}", "agent:ESA", "CDSE", [(vid1, 0, conf, 1)],
                              _asset_key("s2-l2a", a), "L2A", a["bbox"], _ring(a["geometry"]["coordinates"][0]), crs, 0)
                tile_l2a[vid2] = {"item": a, "crs": crs}

    # events are built in ascending time so that every input exists before its consumer
    for dt_id, tiles in sorted(datatakes.items(), key=lambda kv: min(days(t["properties"]["datetime"]) for t in kv[1])):
        sentinel_chain(dt_id, tiles)
    n_l1c_no_l2a = sum(1 for f in l1c if f["id"] not in l2a_children)

    # ---- Landsat: L1 scene -> L2 SR scene
    def lkey(i: str):
        m = re.match(r"(LC0[89])_(L1TP|L1GT|L1GS|L2SP)_(\d{6})_(\d{8})_(\d{8})_(\d\d)_(T1|T2|RT)", i)
        return (m.group(1), m.group(3), m.group(4), m.group(6)), m.group(5)

    ls2 = {lkey(f["id"])[0]: f for f in by_coll.get("landsat-c2l2-sr", [])}
    landsat_l2: dict[int, dict] = {}
    for f in sorted(by_coll.get("landsat-c2l1", []), key=lambda f: f["properties"]["datetime"]):
        p = f["properties"]
        k, proc = lkey(f["id"])
        crs = f"EPSG:{p['proj:epsg']}"
        ring = _ring(f["geometry"]["coordinates"][0])
        ts1 = max(date_days(proc) + 0.5, days(p["datetime"]) + 0.05)
        v1 = b.emit(ts1, "L1-processing", f"collection-{p['landsat:collection_number']}-{p['landsat:collection_category']}",
                    "agent:USGS", "USGS-EROS", [], f"ls-l1:{f['id']}", p["landsat:correction"], f["bbox"], ring, crs, 0)
        g = ls2.get(k)
        if g is not None:
            _, proc2 = lkey(g["id"])
            v2 = b.emit(max(date_days(proc2) + 0.75, ts1 + 0.05), "L2-processing", "surface-reflectance",
                        "agent:USGS", "USGS-EROS", [(v1, 0, 0.9, 1)], f"ls-l2:{g['id']}", "L2SP", g["bbox"],
                        _ring(g["geometry"]["coordinates"][0]), crs, 0)
            landsat_l2[v2] = {"item": g, "crs": crs}

    # ---- user-level products (modeled)
    groups: dict[str, dict] = {}
    for vid, info in tile_l2a.items():
        p = info["item"]["properties"]
        if p.get("eo:cloud_cover", 100.0) > cloud_max:
            continue
        g = p["grid:code"][5:8]
        groups.setdefault(g, {"inputs": [], "boxes": [], "crs": info["crs"]})
        groups[g]["inputs"].append(vid)
    for g, d in groups.items():
        d["ref"] = _union_box([tuple(tile_l2a[v]["item"]["bbox"]) for v in d["inputs"]])
    for vid, info in landsat_l2.items():
        p = info["item"]["properties"]
        if p.get("eo:cloud_cover") is None or p["eo:cloud_cover"] > cloud_max:
            continue
        fp = _ring(info["item"]["geometry"]["coordinates"][0])
        for g, d in groups.items():
            if geo.rings_intersect(fp, geo.rect_ring(*d["ref"])):
                d["inputs"].append(vid)

    def month_of(day: float) -> int:
        return int(day // 30.4375) + 1 if day < 366 else 12

    def week_end(day: float) -> float:
        return (int(day // 7) + 1) * 7.0

    plan: list[tuple[float, str, tuple]] = []  # time-ordered user-level steps
    for g, d in sorted(groups.items()):
        by_month: dict[int, list[int]] = {}
        for vid in d["inputs"]:
            by_month.setdefault(month_of(b.fp[vid]["ts"]), []).append(vid)
        for m, vids in by_month.items():
            for te in sorted({week_end(b.fp[v]["ts"]) for v in vids}):
                plan.append((te + 0.1, "composite", (g, m, te + 0.1)))
    plan.sort(key=lambda s: (s[0], s[1], s[2]))
    comp_latest: dict[tuple[str, int], int] = {}
    class_latest: dict[tuple[str, int], int] = {}
    n_comp = n_class = n_map = 0

    def deliver(g_unused, m, ts):
        nonlocal n_map
        ins = [(class_latest[(gg, m)], b.fp[class_latest[(gg, m)]]["lvl"], 1.0, 0)
               for gg in sorted(groups) if (gg, m) in class_latest]
        box = _union_box([b.fp[v]["bbox"] for v, *_ in ins])
        lvl = 1 if any(i[1] >= 2 for i in ins) else 0
        ts = max(ts, max(b.fp[i[0]]["ts"] for i in ins) + 0.01)
        b.emit(ts, "mosaic-reproject", "map-export-1.0", "agent:analyst", "local-archive", ins, f"map:{m}", "L4",
               box, _rect(box), "EPSG:4326", lvl)
        n_map += 1

    def classify(g, m, ts):
        nonlocal n_class
        cv = comp_latest[(g, m)]
        ts = max(ts, b.fp[cv]["ts"] + 0.01)
        sw = "classifier-1.1" if ts >= CLASSIFIER_SWITCH_DAY else "classifier-1.0"
        v = b.emit(ts, "classify", sw, "agent:analyst", "local-archive", [(cv, b.fp[cv]["lvl"], 1.0, 0)],
                   f"lc:{g}:{m}", "L3-LC", b.fp[cv]["bbox"], _rect(b.fp[cv]["bbox"]), groups[g]["crs"],
                   b.fp[cv]["lvl"])
        class_latest[(g, m)] = v
        n_class += 1
        deliver(g, m, ts + 0.05)

    switched = False
    for ts, kind, (g, m, te) in plan:
        if not switched and ts >= CLASSIFIER_SWITCH_DAY:
            switched = True
            for k, (gg, mm) in enumerate(sorted(class_latest)):
                classify(gg, mm, CLASSIFIER_SWITCH_DAY + 0.2 + 0.002 * k)
        d = groups[g]
        vids = [v for v in d["inputs"] if month_of(b.fp[v]["ts"]) == m and b.fp[v]["ts"] < te - 0.05]
        newest: dict[str, int] = {}
        for v in sorted(vids, key=lambda x: b.fp[x]["ts"]):
            newest[b.fp[v]["key"]] = v  # a composite uses the newest version of each input available at that time
        vids = sorted(newest.values())
        s2 = [b.fp[v]["bbox"] for v in vids if b.fp[v]["plevel"] == "L2A"]
        box = _union_box(s2) if s2 else d["ref"]
        lvl = 2 if geo.rings_intersect(_rect(box), zone_ring) else 0
        ins = [(v, b.fp[v]["lvl"], 1.0, 0) for v in vids]
        cv = b.emit(te, "composite", "composite-1.0", "agent:analyst", "local-archive", ins, f"comp:{g}:{m}", "L3",
                    box, _rect(box), d["crs"], lvl)
        comp_latest[(g, m)] = cv
        n_comp += 1
        classify(g, m, te + 0.05)

    ev = sorted(b.events, key=lambda e: (e["ts"], e["out"]["id"]))
    for i, e in enumerate(ev, 1):
        e["eid"] = i
    levels: dict[str, int] = {}
    for e in ev:
        levels[e["out"]["plevel"]] = levels.get(e["out"]["plevel"], 0) + 1
    stats = {
        "events": len(ev), "snapshot_items": len(snap["items"]), "items_used": len(items),
        "items_bbox_only": n_bbox_only, "items_antimeridian": len(wraps), "l1c_without_l2a": n_l1c_no_l2a, "l2a_without_l1c": n_l2a_orphans,
        "reprocessed_tile_keys": n_reprocessed, "multi_datastrip_tile_keys": n_multi, "datatakes": len(datatakes),
        "by_level": levels, "composites": n_comp, "classifications": n_class, "maps": n_map,
        "crs": sorted({e["out"]["crs"] for e in ev}), "groups": sorted(groups),
    }
    return EoWorkload(ev, stats, b.fp, items)


def window_around(lon: float, lat: float, half_km: float, crs: str) -> tuple[float, float, float, float]:
    """Axis-aligned window in crs centered on lon/lat whose sides span about 2 * half_km kilometres on the ground.

    UTM: half-side in metres. EPSG:4326: latitude half-side half_km / 111.32 degrees and longitude half-side
    divided by cos(latitude). EPSG:3857: half-side in Web Mercator metres divided by cos(latitude), since Mercator
    distances are stretched by 1 / cos(latitude).
    """
    x, y = geo.from_lonlat(crs, lon, lat)
    kind, _ = geo.parse_crs(crs)
    if kind == "geo":
        dy = half_km / 111.32
        dx = dy / math.cos(math.radians(lat))
        return (x - dx, y - dy, x + dx, y + dy)
    h = half_km * 1000.0 / (math.cos(math.radians(lat)) if kind == "merc" else 1.0)
    return (x - h, y - h, x + h, y + h)

"""An executed raster processing workflow with observed provenance capture.

The workflow processes the committed public Sentinel-2 windows in ``data/raster_inputs`` (two MGRS tiles in UTM zones
32 and 33, bands B04, B08 and SCL, one sensing in two processing baselines). Every step is real computation with
rasterio/GDAL and NumPy:

  ingest   read a committed GeoTIFF and check its SHA-256 against the manifest
  mask     scene-classification filter (SCL), resampled from 20 m to the 10 m band grid
  refl     DN to reflectance with the item's scale and offset; masked and nodata pixels become NaN
  warp     CRS conversion from the native UTM zone to EPSG:3035 on a fixed 10 m grid (bilinear)
  clip     clip to an area-of-interest polygon
  mosaic   combine the two tiles (mean where both are valid)
  ndvi     derived index from the red and near-infrared mosaics
  vegmask  derived classification NDVI > 0.5
  stats    derived summary (JSON)

Each step is content-addressed: its cache key is the step, its parameters and the digests of its inputs. A run executes
only steps whose key is new and reuses the rest, so changing one input reprocesses exactly what depends on it. A
product gets a new version when its output digest changes, linked to the previous version by ``wasRevisionOf``.

Evidence classes are kept apart. ``observed`` records are written by the executing code at run time: a random
execution id, wall-clock start and end (UTC), software versions, input and output digests and the PROV relations.
``metadata`` records are links read from catalogue metadata (a committed file was copied from a STAC item; a 05.00
item is a reprocessing of the 03.01 item of the same sensing and tile) and are not observed processing. Synthetic
lineage lives in ``generator.py`` and never enters this module.
"""

from __future__ import annotations

import hashlib
import json
import platform
import tempfile
import time
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

import numpy as np

OBSERVED, METADATA, SYNTHETIC = "observed", "metadata", "synthetic"
DATA = Path(__file__).resolve().parents[2] / "data" / "raster_inputs"
TILES = ("32UQU", "33UUP")
BANDS = ("B04", "B08")
SENSING = "20210722"
BASELINE_ITEM = {"03.01": "0", "05.00": "1"}  # Earth Search item suffix per processing baseline
TARGET_CRS = "EPSG:3035"
RES = 10.0
SCL_INVALID = (0, 1, 3, 8, 9, 10)  # no data, saturated, cloud shadow, cloud medium/high, cirrus
VEG_THRESHOLD = 0.5
# Area-of-interest polygon (lon, lat), a field-block outline inside the fetched windows.
AOI_POLY = ((12.2725, 48.2015), (12.3170, 48.2010), (12.3185, 48.2160), (12.3000, 48.2235), (12.2740, 48.2215))
STEP_VERSION = "1"  # bump when a step's code changes, so cached outputs are not reused across code versions


def software() -> dict:
    import rasterio

    from . import __version__ as lib_version  # noqa: F401

    return {"python": platform.python_version(), "numpy": np.__version__, "rasterio": rasterio.__version__,
            "gdal": rasterio.__gdal_version__, "spatial_lineage": lib_version, "step_version": STEP_VERSION}


def _utc(ns: int) -> str:
    return datetime.fromtimestamp(ns / 1e9, timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def _sha_bytes(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def _canon(arr: np.ndarray) -> np.ndarray:
    if arr.dtype.kind == "f":
        arr = np.where(np.isnan(arr), np.array(np.nan, dtype=arr.dtype), arr)
    return np.ascontiguousarray(arr)


@dataclass
class Raster:
    arr: np.ndarray
    transform: tuple
    crs: str
    nodata: float | int | None

    def digest(self) -> str:
        a = _canon(self.arr)
        head = json.dumps({"dtype": str(a.dtype), "shape": list(a.shape), "crs": self.crs,
                           "transform": [round(float(v), 9) for v in self.transform[:6]],
                           "nodata": None if self.nodata is None else repr(self.nodata)}, sort_keys=True)
        return _sha_bytes(head.encode() + a.tobytes())

    def lonlat_ring(self) -> list[tuple[float, float]]:
        from rasterio.warp import transform

        a, b, c, d, e, f = self.transform[:6]
        h, w = self.arr.shape
        xs = [c, c + a * w, c + a * w + b * h, c + b * h, c]
        ys = [f, f + d * w, f + d * w + e * h, f + e * h, f]
        lon, lat = transform(self.crs, "EPSG:4326", xs, ys)
        return [(round(x, 6), round(y, 6)) for x, y in zip(lon, lat)]


@dataclass
class Entity:
    """One immutable content state. ``eid`` is its digest-derived identifier."""

    eid: str
    kind: str  # raster, json, file, item
    digest: str
    attrs: dict
    file_sha256: str | None = None


@dataclass
class Execution:
    exec_id: str
    run: str
    step: str
    params: dict
    inputs: list[tuple[str, str]]  # (role, entity id)
    outputs: list[str]
    started: str
    ended: str
    duration_ms: float
    software: dict
    status: str  # executed | reused
    cache_key: str


@dataclass
class Version:
    product: str
    n: int
    entity: str
    run: str
    prev: str | None


@dataclass
class Store:
    """Content-addressed cache, entity registry, product versions and the provenance log of every run."""

    work: Path
    cache: dict[str, list[str]] = field(default_factory=dict)
    entities: dict[str, Entity] = field(default_factory=dict)
    values: dict[str, object] = field(default_factory=dict)  # entity id -> Raster or dict, kept for later steps
    versions: dict[str, list[Version]] = field(default_factory=dict)
    executions: list[Execution] = field(default_factory=list)
    relations: list[dict] = field(default_factory=list)  # (run, relation, subject, object, evidence, ...)

    def version_of(self, entity: str) -> Version | None:
        for vs in self.versions.values():
            for v in vs:
                if v.entity == entity:
                    return v
        return None


def load_manifest() -> dict:
    return json.loads((DATA / "MANIFEST.json").read_text())


def _write_tif(path: Path, r: Raster) -> str:
    import rasterio
    from rasterio.transform import Affine

    with rasterio.open(path, "w", driver="GTiff", width=r.arr.shape[1], height=r.arr.shape[0], count=1,
                       dtype=r.arr.dtype, crs=r.crs, transform=Affine(*r.transform[:6]), nodata=r.nodata,
                       compress="deflate") as dst:
        dst.write(_canon(r.arr), 1)
    return hashlib.sha256(path.read_bytes()).hexdigest()


# ----------------------------------------------------------------------------------------------- step functions
def _read_tif(path: Path) -> Raster:
    import rasterio

    with rasterio.open(path) as src:
        return Raster(src.read(1), tuple(src.transform)[:6], src.crs.to_string(), src.nodata)


def step_mask(scl: Raster, like: Raster) -> Raster:
    from rasterio.enums import Resampling
    from rasterio.warp import reproject

    dst = np.zeros(like.arr.shape, dtype=np.uint8)
    reproject(scl.arr, dst, src_transform=_aff(scl.transform), src_crs=scl.crs, dst_transform=_aff(like.transform),
              dst_crs=like.crs, resampling=Resampling.nearest, src_nodata=None, dst_nodata=0, num_threads=1)
    valid = (~np.isin(dst, SCL_INVALID)).astype(np.uint8)
    return Raster(valid, like.transform, like.crs, None)


def step_refl(band: Raster, mask: Raster, scale: float, offset: float) -> Raster:
    dn = band.arr.astype(np.float32)
    out = dn * np.float32(scale) + np.float32(offset)
    bad = (band.arr == (band.nodata if band.nodata is not None else 0)) | (mask.arr == 0)
    out[bad] = np.nan
    return Raster(out.astype(np.float32), band.transform, band.crs, float("nan"))


def target_grid() -> tuple[tuple, int, int]:
    from rasterio.warp import transform

    lon = [p[0] for p in AOI_POLY]
    lat = [p[1] for p in AOI_POLY]
    xs, ys = transform("EPSG:4326", TARGET_CRS, lon, lat)
    x0 = np.floor(min(xs) / RES) * RES - RES
    y1 = np.ceil(max(ys) / RES) * RES + RES
    w = int(np.ceil((max(xs) - x0) / RES)) + 1
    h = int(np.ceil((y1 - min(ys)) / RES)) + 1
    return (RES, 0.0, float(x0), 0.0, -RES, float(y1)), w, h


def _aff(t):
    from rasterio.transform import Affine

    return Affine(*t[:6])


def step_warp(r: Raster) -> Raster:
    from rasterio.enums import Resampling
    from rasterio.warp import reproject

    t, w, h = target_grid()
    dst = np.full((h, w), np.nan, dtype=np.float32)
    reproject(r.arr, dst, src_transform=_aff(r.transform), src_crs=r.crs, dst_transform=_aff(t), dst_crs=TARGET_CRS,
              resampling=Resampling.bilinear, src_nodata=np.nan, dst_nodata=np.nan, num_threads=1)
    return Raster(dst, t, TARGET_CRS, float("nan"))


def aoi_target() -> dict:
    from rasterio.warp import transform_geom

    ring = [list(p) for p in AOI_POLY] + [list(AOI_POLY[0])]
    return transform_geom("EPSG:4326", TARGET_CRS, {"type": "Polygon", "coordinates": [ring]})


def step_clip(r: Raster) -> Raster:
    from rasterio.features import geometry_mask

    outside = geometry_mask([aoi_target()], out_shape=r.arr.shape, transform=_aff(r.transform), all_touched=False)
    out = r.arr.copy()
    out[outside] = np.nan
    return Raster(out, r.transform, r.crs, float("nan"))


def step_mosaic(parts: list[Raster]) -> Raster:
    stack = np.stack([p.arr for p in parts])
    n = np.sum(~np.isnan(stack), axis=0)
    total = np.nansum(stack, axis=0, dtype=np.float64)
    out = np.full(n.shape, np.nan, dtype=np.float32)
    out[n > 0] = (total[n > 0] / n[n > 0]).astype(np.float32)
    return Raster(out, parts[0].transform, parts[0].crs, float("nan"))


def step_ndvi(red: Raster, nir: Raster) -> Raster:
    with np.errstate(invalid="ignore", divide="ignore"):
        s = nir.arr + red.arr
        out = np.where(s != 0, (nir.arr - red.arr) / s, np.nan).astype(np.float32)
    return Raster(out, red.transform, red.crs, float("nan"))


def step_vegmask(ndvi: Raster) -> Raster:
    out = np.full(ndvi.arr.shape, 255, dtype=np.uint8)
    ok = ~np.isnan(ndvi.arr)
    out[ok] = (ndvi.arr[ok] > VEG_THRESHOLD).astype(np.uint8)
    return Raster(out, ndvi.transform, ndvi.crs, 255)


def step_stats(ndvi: Raster, veg: Raster) -> dict:
    ok = ~np.isnan(ndvi.arr)
    inside = veg.arr != 255
    return {"valid_pixels": int(ok.sum()), "aoi_pixels": int(inside.sum()),
            "ndvi_mean": round(float(np.nanmean(ndvi.arr)), 6) if ok.any() else None,
            "ndvi_p50": round(float(np.nanmedian(ndvi.arr)), 6) if ok.any() else None,
            "veg_fraction": round(float((veg.arr == 1).sum() / max(1, inside.sum())), 6)}


# ----------------------------------------------------------------------------------------------- the engine
def plan(config: dict[str, str]) -> list[dict]:
    """The workflow as a list of steps in dependency order. config maps tile -> processing baseline."""
    steps: list[dict] = []
    for tile in TILES:
        item = f"S2A_{tile}_{SENSING}_{BASELINE_ITEM[config[tile]]}_L2A"
        for band in (*BANDS, "SCL"):
            steps.append({"id": f"ingest/{tile}/{band}", "op": "ingest", "file": f"{item}_{band}.tif",
                          "inputs": {}, "product": f"in/{tile}/{band}"})
        steps.append({"id": f"mask/{tile}", "op": "mask", "inputs": {"scl": f"in/{tile}/SCL", "like": f"in/{tile}/B04"},
                      "product": f"mask/{tile}", "params": {"invalid_classes": list(SCL_INVALID)}})
        for band in BANDS:
            steps.append({"id": f"refl/{tile}/{band}", "op": "refl",
                          "inputs": {"band": f"in/{tile}/{band}", "mask": f"mask/{tile}"},
                          "product": f"refl/{tile}/{band}", "item_file": f"{item}_{band}.tif"})
            steps.append({"id": f"warp/{tile}/{band}", "op": "warp", "inputs": {"src": f"refl/{tile}/{band}"},
                          "product": f"warp/{tile}/{band}",
                          "params": {"dst_crs": TARGET_CRS, "res": RES, "resampling": "bilinear"}})
            steps.append({"id": f"clip/{tile}/{band}", "op": "clip", "inputs": {"src": f"warp/{tile}/{band}"},
                          "product": f"clip/{tile}/{band}", "params": {"aoi": [list(p) for p in AOI_POLY]}})
    for band in BANDS:
        steps.append({"id": f"mosaic/{band}", "op": "mosaic",
                      "inputs": {f"part{i}": f"clip/{t}/{band}" for i, t in enumerate(TILES)},
                      "product": f"mosaic/{band}", "params": {"rule": "mean of valid"}})
    steps.append({"id": "ndvi", "op": "ndvi", "inputs": {"red": "mosaic/B04", "nir": "mosaic/B08"}, "product": "ndvi"})
    steps.append({"id": "vegmask", "op": "vegmask", "inputs": {"ndvi": "ndvi"}, "product": "vegmask",
                  "params": {"threshold": VEG_THRESHOLD}})
    steps.append({"id": "stats", "op": "stats", "inputs": {"ndvi": "ndvi", "veg": "vegmask"}, "product": "stats"})
    return steps


def _file_entity(store: Store, name: str, man: dict) -> Entity:
    info = man["files"][name]
    eid = f"file:{info['sha256'][:16]}"
    if eid not in store.entities:
        store.entities[eid] = Entity(eid, "file", info["sha256"], {"name": name, "href": info["href"],
                                                                   "item": info["item"]}, info["sha256"])
        item = info["item"]
        iid = f"item:{item}"
        if iid not in store.entities:
            props = man["items"][item]["properties"]
            store.entities[iid] = Entity(iid, "item", _sha_bytes(item.encode()),
                                         {"stac_id": item, "baseline": props["s2:processing_baseline"],
                                          "generation_time": props["s2:generation_time"],
                                          "datastrip": props["s2:datastrip_id"]})
        store.relations.append({"run": "", "relation": "wasDerivedFrom", "subject": eid, "object": iid,
                                "evidence": METADATA, "note": "file copied from the STAC item's asset window"})
    return store.entities[eid]


def run(store: Store, run_id: str, config: dict[str, str], manifest: dict | None = None,
        naive_offset: bool = False) -> list[Execution]:
    """Execute the plan for one configuration and record observed provenance. Returns this run's executions."""
    man = manifest or load_manifest()
    sw = software()
    current: dict[str, str] = {}  # product -> entity id for this run
    execs: list[Execution] = []
    for st in plan(config):
        params = dict(st.get("params", {}))
        inputs: list[tuple[str, str]] = []
        if st["op"] == "ingest":
            fe = _file_entity(store, st["file"], man)
            inputs.append(("file", fe.eid))
        if st["op"] == "refl":
            info = man["files"][st["item_file"]]
            applied = bool(man["items"][info["item"]]["properties"].get("earthsearch:boa_offset_applied"))
            stac_offset = info["offset"] or 0.0
            # The 05.00 files already carry the provider offset in their values (boa_offset_applied), although the
            # item still lists offset -0.1; applying it again shifts every reflectance. naive_offset reproduces that.
            eff = stac_offset if (naive_offset or not applied) else 0.0
            params.update(scale=info["scale"], offset=eff, stac_offset=stac_offset, boa_offset_applied=applied)
        for role, prod in st["inputs"].items():
            inputs.append((role, current[prod]))
        digests = sorted((role, store.entities[e].digest) for role, e in inputs)
        key = _sha_bytes(json.dumps([st["id"], STEP_VERSION, params, digests], sort_keys=True).encode())
        t0 = time.time_ns()
        p0 = time.perf_counter_ns()
        if key in store.cache:
            out_ids = store.cache[key]
            status = "reused"
        else:
            value = _execute(st, store, inputs, params, man)
            ent = _register(store, st, value)
            out_ids = [ent.eid]
            store.cache[key] = out_ids
            status = "executed"
        p1 = time.perf_counter_ns()
        t1 = t0 + (p1 - p0)
        ex = Execution(str(uuid.uuid4()), run_id, st["id"], params, inputs, out_ids, _utc(t0), _utc(t1),
                       round((p1 - p0) / 1e6, 3), sw, status, key)
        execs.append(ex)
        store.executions.append(ex)
        current[st["product"]] = out_ids[0]
        if status == "executed":
            for role, e in inputs:
                store.relations.append({"run": run_id, "relation": "used", "subject": ex.exec_id, "object": e,
                                        "evidence": OBSERVED, "note": role})
            for o in out_ids:
                store.relations.append({"run": run_id, "relation": "wasGeneratedBy", "subject": o,
                                        "object": ex.exec_id, "evidence": OBSERVED, "note": ""})
                for _role, e in inputs:
                    store.relations.append({"run": run_id, "relation": "wasDerivedFrom", "subject": o, "object": e,
                                            "evidence": OBSERVED, "note": ""})
        _version(store, st["product"], out_ids[0], run_id)
    return execs


def _version(store: Store, product: str, entity: str, run_id: str) -> None:
    vs = store.versions.setdefault(product, [])
    if vs and store.entities[vs[-1].entity].digest == store.entities[entity].digest:
        return
    prev = vs[-1].entity if vs else None
    vs.append(Version(product, len(vs) + 1, entity, run_id, prev))
    store.relations.append({"run": run_id, "relation": "specializationOf", "subject": entity, "object": product,
                            "evidence": OBSERVED, "note": f"version {len(vs)}"})
    if prev:
        store.relations.append({"run": run_id, "relation": "wasRevisionOf", "subject": entity, "object": prev,
                                "evidence": OBSERVED, "note": f"version {len(vs)} of {product}"})


def _execute(st: dict, store: Store, inputs: list[tuple[str, str]], params: dict, man: dict):
    op = st["op"]
    ins = {role: (store.values.get(e)) for role, e in inputs}
    if op == "ingest":
        path = DATA / st["file"]
        got = hashlib.sha256(path.read_bytes()).hexdigest()
        want = man["files"][st["file"]]["sha256"]
        if got != want:
            raise ValueError(f"{st['file']}: SHA-256 {got} does not match the manifest")
        return _read_tif(path)
    if op == "mask":
        return step_mask(ins["scl"], ins["like"])
    if op == "refl":
        return step_refl(ins["band"], ins["mask"], params["scale"], params["offset"])
    if op == "warp":
        return step_warp(ins["src"])
    if op == "clip":
        return step_clip(ins["src"])
    if op == "mosaic":
        return step_mosaic([ins[k] for k in sorted(ins)])
    if op == "ndvi":
        return step_ndvi(ins["red"], ins["nir"])
    if op == "vegmask":
        return step_vegmask(ins["ndvi"])
    if op == "stats":
        return step_stats(ins["ndvi"], ins["veg"])
    raise ValueError(op)


def _register(store: Store, st: dict, value) -> Entity:
    """Register a step output. A PROV entity has one generation, so an output whose content equals an earlier one
    (a re-execution that produced the same bytes) becomes a new entity linked to the first by alternateOf."""
    if isinstance(value, Raster):
        d = value.digest()
        base, kind = f"ras:{d[:16]}", "raster"
        attrs = {"product": st["product"], "crs": value.crs, "shape": list(value.arr.shape),
                 "dtype": str(value.arr.dtype), "ring": value.lonlat_ring()}
    else:
        blob = json.dumps(value, sort_keys=True).encode()
        d = _sha_bytes(blob)
        base, kind = f"json:{d[:16]}", "json"
        attrs = {"product": st["product"], "value": value}
    eid, k = base, 1
    while eid in store.entities:
        k += 1
        eid = f"{base}.{k}"
    name = store.work / eid.replace(":", "_")
    if kind == "raster":
        fsha = _write_tif(name.with_suffix(".tif"), value)
    else:
        name.with_suffix(".json").write_bytes(blob)
        fsha = d
    store.entities[eid] = Entity(eid, kind, d, attrs, fsha)
    if eid != base:
        store.relations.append({"run": "", "relation": "alternateOf", "subject": eid, "object": base,
                                "evidence": OBSERVED, "note": "same content digest"})
    store.values[eid] = value
    return store.entities[eid]


# ----------------------------------------------------------------------------------------------- scenario
SCENARIO = [
    ("R1", {"32UQU": "03.01", "33UUP": "03.01"}, "initial run, both tiles in baseline 03.01"),
    ("R2", {"32UQU": "03.01", "33UUP": "05.00"}, "input change: tile 33UUP replaced by its 2023 reprocessing"),
    ("R3", {"32UQU": "05.00", "33UUP": "05.00"}, "input change: tile 32UQU replaced by its 2023 reprocessing"),
    ("R4", {"32UQU": "05.00", "33UUP": "05.00"}, "rerun without change (negative control)"),
]


def gdal_warmup() -> None:
    """Open one input once before timing, so that GDAL driver initialisation is not charged to the first step."""
    man = load_manifest()
    _read_tif(DATA / sorted(man["files"])[0])


def run_scenario(work: Path | None = None) -> Store:
    work = work or Path(tempfile.mkdtemp(prefix="raster-wf-"))
    work.mkdir(parents=True, exist_ok=True)
    store = Store(work)
    man = load_manifest()
    gdal_warmup()
    for rid, cfg, _note in SCENARIO:
        run(store, rid, cfg, man)
    _metadata_revisions(store, man)
    return store


def _metadata_revisions(store: Store, man: dict) -> None:
    """Catalogue-derived links between the two baselines of one tile (same sensing, same tile, different baseline)."""
    for tile in TILES:
        old, new = f"item:S2A_{tile}_{SENSING}_0_L2A", f"item:S2A_{tile}_{SENSING}_1_L2A"
        if old in store.entities and new in store.entities:
            store.relations.append({"run": "", "relation": "wasRevisionOf", "subject": new, "object": old,
                                    "evidence": METADATA, "note": "same tile and sensing start, later baseline"})


def from_scratch(config: dict[str, str], work: Path | None = None, naive_offset: bool = False) -> Store:
    """One run with an empty cache, the reference for incremental reprocessing."""
    work = work or Path(tempfile.mkdtemp(prefix="raster-scratch-"))
    work.mkdir(parents=True, exist_ok=True)
    store = Store(work)
    run(store, "scratch", config, naive_offset=naive_offset)
    return store


def final_entities(store: Store, run_id: str) -> dict[str, str]:
    """product -> output entity of each step in a run."""
    out = {}
    steps = {s["id"]: s["product"] for s in plan(SCENARIO[0][1])}
    for ex in store.executions:
        if ex.run == run_id:
            out[steps[ex.step]] = ex.outputs[0]
    return out


def cleanup(store: Store) -> None:
    import shutil

    if store.work and store.work.exists() and str(store.work).startswith(tempfile.gettempdir()):
        shutil.rmtree(store.work, ignore_errors=True)


# ----------------------------------------------------------------------------------------------- lineage events
PRODUCT_LABELS = {
    # Modeled policy labels on the observed graph: the zone-33 tile is a partner delivery in compartment 0, and the
    # vegetation mask is a level-2 product. Every edge label dominates both endpoints (assumption A1 holds).
    "33UUP": (1, 0),
    "vegmask": (2, -1),
}


def label_of(product: str) -> tuple[int, int]:
    if "/33UUP" in product:
        return PRODUCT_LABELS["33UUP"]
    return PRODUCT_LABELS.get(product, (0, -1))


def to_events(store: Store, runs: list[str] | None = None) -> tuple[list[dict], dict[str, int]]:
    """Convert executed steps into lineage events for the stores. Returns (events, entity id -> integer node id).

    Every event carries ``evidence`` = observed. Ingest steps use the committed file as input; that file node is linked
    by a metadata-derived edge only in the PROV export, not in these events, so the stores hold observed lineage only.
    """
    ids: dict[str, int] = {}
    nxt = [0]

    def nid(key: str) -> int:
        if key not in ids:
            nxt[0] += 1
            ids[key] = nxt[0]
        return ids[key]

    agent = nid("agent:raster_workflow")
    loc = nid("loc:local-disk")
    steps = {s["id"]: s for s in plan(SCENARIO[0][1])}
    events: list[dict] = []
    t_first = None
    ver_lookup = {v.entity: v for vs in store.versions.values() for v in vs}
    for ex in store.executions:
        if ex.status != "executed" or (runs and ex.run not in runs):
            continue
        st = steps[ex.step]
        out = ex.outputs[0]
        ent = store.entities[out]
        lvl, cmp_ = label_of(st["product"])
        ts = datetime.strptime(ex.ended, "%Y-%m-%dT%H:%M:%S.%fZ").replace(tzinfo=timezone.utc).timestamp()
        t_first = ts if t_first is None else t_first
        ins = []
        for role, e in ex.inputs:
            if role == "file":
                fkey = e
                ilvl, icmp = label_of(st["product"])
                ins.append([nid(fkey), ilvl, 1.0, 0, 0 if icmp < 0 else 1 << icmp])
                continue
            iprod = store.entities[e].attrs["product"]
            ilvl, icmp = label_of(iprod)
            elvl = max(lvl, ilvl)
            cm = (0 if cmp_ < 0 else 1 << cmp_) | (0 if icmp < 0 else 1 << icmp)
            ins.append([nid(e), elvl, 1.0, 0, cm])
        v = ver_lookup.get(out)
        prev = nid(v.prev) if v and v.prev else None
        ring = ent.attrs.get("ring")
        bbox = None
        if ring:
            xs, ys = [p[0] for p in ring], [p[1] for p in ring]
            bbox = [min(xs), min(ys), max(xs), max(ys)]
        events.append({
            "eid": len(events) + 1, "ts": round(ts - t_first, 6), "evidence": OBSERVED,
            "act": {"id": nid("act:" + ex.exec_id), "kind": st["op"], "sw": f"rasterio-{ex.software['rasterio']}",
                    "lvl": lvl, "cmp": cmp_},
            "agent": {"id": agent}, "loc": {"id": loc}, "in": ins,
            "out": {"id": nid(out), "asset": nid("product:" + st["product"]), "seq": (v.n - 1) if v else 0,
                    "bbox": bbox or [0.0, 0.0, 0.0, 0.0], "crs": ent.attrs.get("crs", ""), "sum": ent.digest[:16],
                    "lvl": lvl, "cmp": cmp_, "prev": prev, "slv": lvl, "plevel": st["op"],
                    "geom": [list(p) for p in ring] if ring else None},
        })
    # File nodes are referenced but never produced by an event; give them a resolving event so they are not
    # placeholders (the ingest of a committed file is observed; its origin in the catalogue is metadata).
    file_events = []
    for key, i in list(ids.items()):
        if key.startswith("file:"):
            fe = store.entities[key]
            tile = fe.attrs["name"].split("_")[1]
            lvl, cmp_ = label_of(f"in/{tile}")
            file_events.append({
                "eid": 0, "ts": -1.0, "evidence": OBSERVED,
                "act": {"id": nid("act:commit:" + key), "kind": "commit", "sw": "git", "lvl": lvl, "cmp": cmp_},
                "agent": {"id": agent}, "loc": {"id": loc}, "in": [],
                "out": {"id": i, "asset": nid("product:file:" + fe.attrs["name"]), "seq": 0,
                        "bbox": [0.0, 0.0, 0.0, 0.0], "crs": "", "sum": fe.digest[:16], "lvl": lvl, "cmp": cmp_,
                        "prev": None, "slv": lvl, "plevel": "file", "geom": None}})
    allev = file_events + events
    for k, e in enumerate(allev):
        e["eid"] = k + 1
    return allev, ids


# ----------------------------------------------------------------------------------------------- PROV-JSON
def _q(x: str) -> str:
    return "lin:" + x.replace(":", "_").replace("/", "_")


def prov_document(store: Store) -> dict:
    """PROV-JSON of all runs. Every record carries lin:evidence: observed (written while the step ran) or metadata
    (read from the catalogue). Usage and generation times are the activity's start and end times."""
    ent, act = {}, {}
    used, gen, der, assoc, spec, alt = {}, {}, {}, {}, {}, {}
    agent = {"lin:raster_workflow": {"prov:type": "prov:SoftwareAgent", "lin:evidence": OBSERVED}}
    for e in store.entities.values():
        a = {"lin:kind": e.kind, "lin:sha256": e.digest, "lin:evidence": METADATA if e.kind == "item" else OBSERVED}
        if e.file_sha256:
            a["lin:file_sha256"] = e.file_sha256
        for k, v in e.attrs.items():
            if k not in ("ring", "value"):
                a[f"lin:{k}"] = json.dumps(v) if isinstance(v, (list, dict)) else v
        ent[_q(e.eid)] = a
    for prod in sorted(store.versions):
        ent[_q("product/" + prod)] = {"lin:kind": "product", "lin:evidence": OBSERVED}
    for ex in store.executions:
        if ex.status != "executed":
            continue
        a = _q(ex.exec_id)
        act[a] = {"prov:startTime": ex.started, "prov:endTime": ex.ended, "lin:step": ex.step, "lin:run": ex.run,
                  "lin:params": json.dumps(ex.params, sort_keys=True),
                  "lin:software": json.dumps(ex.software, sort_keys=True), "lin:evidence": OBSERVED}
        assoc[f"_:assoc-{ex.exec_id}"] = {"prov:activity": a, "prov:agent": "lin:raster_workflow",
                                          "lin:evidence": OBSERVED}
        uids = []
        for k, (role, e) in enumerate(ex.inputs):
            uid = f"lin:u-{ex.exec_id}-{k}"
            used[uid] = {"prov:activity": a, "prov:entity": _q(e), "prov:time": ex.started, "prov:role": role,
                         "lin:evidence": OBSERVED}
            uids.append((uid, e))
        for o in ex.outputs:
            gid = f"lin:g-{ex.exec_id}"
            gen[gid] = {"prov:entity": _q(o), "prov:activity": a, "prov:time": ex.ended, "lin:evidence": OBSERVED}
            for uid, e in uids:
                der[f"_:d-{ex.exec_id}-{uid[-3:]}-{e[-6:]}"] = {
                    "prov:generatedEntity": _q(o), "prov:usedEntity": _q(e), "prov:activity": a,
                    "prov:generation": gid, "prov:usage": uid, "lin:evidence": OBSERVED}
    for i, r in enumerate(store.relations):
        if r["relation"] == "wasRevisionOf":
            der[f"_:rev{i}"] = {"prov:generatedEntity": _q(r["subject"]), "prov:usedEntity": _q(r["object"]),
                                "prov:type": "prov:Revision", "lin:evidence": r["evidence"]}
        elif r["relation"] == "specializationOf":
            spec[f"_:spec{i}"] = {"prov:specificEntity": _q(r["subject"]),
                                  "prov:generalEntity": _q("product/" + r["object"]), "lin:evidence": r["evidence"]}
        elif r["relation"] == "alternateOf":
            alt[f"_:alt{i}"] = {"prov:alternate1": _q(r["subject"]), "prov:alternate2": _q(r["object"]),
                                "lin:evidence": r["evidence"]}
        elif r["relation"] == "wasDerivedFrom" and r["evidence"] == METADATA:
            der[f"_:meta{i}"] = {"prov:generatedEntity": _q(r["subject"]), "prov:usedEntity": _q(r["object"]),
                                 "prov:type": "lin:CatalogueCopy",
                                 "lin:evidence": METADATA}
    doc = {"prefix": {"lin": "https://example.org/lineage#"}, "entity": ent, "activity": act, "agent": agent,
           "used": used, "wasGeneratedBy": gen, "wasDerivedFrom": der, "wasAssociatedWith": assoc,
           "specializationOf": spec}
    if alt:
        doc["alternateOf"] = alt
    return doc

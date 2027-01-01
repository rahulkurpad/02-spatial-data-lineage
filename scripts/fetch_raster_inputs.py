#!/usr/bin/env python3
"""Fetch the small public raster inputs of the observed processing workflow (data/raster_inputs/).

Reads four public Sentinel-2 L2A STAC items of one sensing (2021-07-22, tiles 32UQU and 33UUP) in two processing
baselines (03.01, processed in 2021, and 05.00 from the provider's 2023 reprocessing). The items and their
Cloud-Optimized GeoTIFFs are the public Earth Search (Element 84) Sentinel-2 L2A COG archive; each item JSON is stored
next to its images in the archive, and the script reads it from there. It copies, without resampling, the native-grid pixel window of bands B04, B08 and SCL that covers the area of interest
plus a margin. Each window is written as a GeoTIFF in its native CRS; nothing else is changed. The manifest records
the source item, asset URL, window, scale and offset, processing baseline and the SHA-256 of every file.

Read-only anonymous HTTPS requests to public services; no credentials. Refetching may give different bytes if the
provider replaces the files, which changes the results. Run from the study root:
    uv run python scripts/fetch_raster_inputs.py
"""

from __future__ import annotations

import hashlib
import json
import math
import sys
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import rasterio
from rasterio.transform import Affine
from rasterio.warp import transform as warp_transform
from rasterio.windows import Window

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "data" / "raster_inputs"
ARCHIVE = "https://sentinel-cogs.s3.us-west-2.amazonaws.com/sentinel-s2-l2a-cogs"
COLLECTION = "sentinel-2-l2a"
ITEMS = ["S2A_32UQU_20210722_0_L2A", "S2A_32UQU_20210722_1_L2A", "S2A_33UUP_20210722_0_L2A", "S2A_33UUP_20210722_1_L2A"]
BANDS = {"red": "B04", "nir": "B08", "scl": "SCL"}
AOI_LONLAT = (12.270, 48.200, 12.320, 48.225)  # west, south, east, north (EPSG:4326)
MARGIN_M = 200.0
KEEP_PROPS = ["datetime", "platform", "proj:epsg", "grid:code", "s2:processing_baseline", "s2:generation_time",
              "s2:datastrip_id", "s2:datatake_id", "s2:product_uri", "eo:cloud_cover", "s2:nodata_pixel_percentage",
              "earthsearch:boa_offset_applied", "processing:software", "created", "updated"]


def _get(url: str) -> dict:
    req = urllib.request.Request(url, headers={"User-Agent": "spatial-lineage-artifact/0.1"})
    with urllib.request.urlopen(req, timeout=120) as r:
        return json.load(r)


def item_url(iid: str) -> str:
    """S2A_32UQU_20210722_0_L2A -> <archive>/32/U/QU/2021/7/S2A_32UQU_20210722_0_L2A/S2A_32UQU_20210722_0_L2A.json"""
    tile, date = iid.split("_")[1], iid.split("_")[2]
    return f"{ARCHIVE}/{tile[:2]}/{tile[2]}/{tile[3:]}/{date[:4]}/{int(date[4:6])}/{iid}/{iid}.json"


def _sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def native_window(src, epsg: int) -> Window:
    xs, ys = warp_transform("EPSG:4326", f"EPSG:{epsg}", [AOI_LONLAT[0], AOI_LONLAT[2], AOI_LONLAT[0], AOI_LONLAT[2]],
                            [AOI_LONLAT[1], AOI_LONLAT[1], AOI_LONLAT[3], AOI_LONLAT[3]])
    x0, x1 = min(xs) - MARGIN_M, max(xs) + MARGIN_M
    y0, y1 = min(ys) - MARGIN_M, max(ys) + MARGIN_M
    inv = ~src.transform
    c0, r0 = inv * (x0, y1)
    c1, r1 = inv * (x1, y0)
    c0, r0 = math.floor(c0), math.floor(r0)
    return Window(c0, r0, math.ceil(c1) - c0, math.ceil(r1) - r0)


def main() -> int:
    OUT.mkdir(parents=True, exist_ok=True)
    by_id = {iid: _get(item_url(iid)) for iid in ITEMS}
    bad = [i for i, f in by_id.items() if f.get("id") != i]
    if bad:
        print(f"unexpected item documents: {bad}", file=sys.stderr)
        return 1
    manifest = {
        "retrieved": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "source": f"{ARCHIVE} (Earth Search {COLLECTION} COG archive, item JSON beside the images)",
        "aoi_lonlat": AOI_LONLAT,
        "margin_m": MARGIN_M,
        "rasterio": rasterio.__version__,
        "gdal": rasterio.__gdal_version__,
        "terms": "Contains modified Copernicus Sentinel data 2021; see data/README.md",
        "items": {},
        "files": {},
    }
    env = rasterio.Env(GDAL_DISABLE_READDIR_ON_OPEN="EMPTY_DIR", CPL_VSIL_CURL_ALLOWED_EXTENSIONS=".tif",
                       GDAL_HTTP_MAX_RETRY="3")
    with env:
        for iid in ITEMS:
            f = by_id[iid]
            props = {k: f["properties"].get(k) for k in KEEP_PROPS}
            manifest["items"][iid] = {"properties": props, "bbox": f["bbox"],
                                      "self": item_url(iid)}
            epsg = int(props["proj:epsg"])
            for role, band in BANDS.items():
                a = f["assets"][role]
                rb = (a.get("raster:bands") or [{}])[0]
                href = a["href"]
                with rasterio.open(href) as src:
                    win = native_window(src, epsg)
                    arr = src.read(1, window=win)
                    tr: Affine = src.window_transform(win)
                    crs = src.crs
                    nodata = src.nodata
                name = f"{iid}_{band}.tif"
                path = OUT / name
                with rasterio.open(path, "w", driver="GTiff", width=arr.shape[1], height=arr.shape[0], count=1,
                                   dtype=arr.dtype, crs=crs, transform=tr, nodata=nodata, compress="deflate",
                                   predictor=2) as dst:
                    dst.write(arr, 1)
                manifest["files"][name] = {
                    "item": iid, "band": band, "role": role, "href": href,
                    "window": {"col_off": int(win.col_off), "row_off": int(win.row_off),
                               "width": int(win.width), "height": int(win.height)},
                    "shape": list(arr.shape), "dtype": str(arr.dtype), "crs": f"EPSG:{epsg}",
                    "scale": rb.get("scale"), "offset": rb.get("offset"), "nodata": nodata,
                    "pixel_sha256": hashlib.sha256(np.ascontiguousarray(arr).tobytes()).hexdigest(),
                    "sha256": _sha(path), "bytes": path.stat().st_size,
                }
                print(f"{name}: {arr.shape} {path.stat().st_size} bytes")
    (OUT / "MANIFEST.json").write_text(json.dumps(manifest, indent=1, sort_keys=True) + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())

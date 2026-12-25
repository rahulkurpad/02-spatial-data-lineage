#!/usr/bin/env python3
"""Fetch public STAC item metadata for several regions and years and write data/eo_regions/<region>_<year>.json.gz.

Same sources, fields and terms as fetch_eo_snapshot.py (Copernicus Data Space Sentinel-2 L1C/L2A, USGS Landsat
Collection 2 Level-1/Level-2 SR). Every area of interest spans 1.6 x 0.8 degrees and straddles a UTM zone boundary.
Landsat items are restricted to the OLI/TIRS missions (LC08, LC09) so that the sensor family matches the original
snapshot; the number of dropped items is recorded. Files fetched before slim() kept the geometry type were labelled
Polygon throughout; --manifest-only restores the type from the coordinate nesting and records how many it changed. Bavaria 2024 is not refetched: the committed data/eo_snapshot.json
is that region-year. Files are gzip-compressed with a fixed header so their digests are stable. A manifest with
retrieval times, queries, item counts and SHA-256 digests is written to data/eo_regions/MANIFEST.json.

    python3 scripts/fetch_eo_regions.py [--only bavaria_2019 ...]
"""

from __future__ import annotations

import argparse
import gzip
import hashlib
import io
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from fetch_eo_snapshot import LICENSES, SOURCES, search, slim  # noqa: E402

REGIONS = {
    "bavaria": {"aoi": [11.0, 47.7, 12.6, 48.5], "utm": "32/33", "country": "Germany"},
    "central_valley": {"aoi": [-120.8, 36.6, -119.2, 37.4], "utm": "10/11", "country": "United States"},
    "kenya_equator": {"aoi": [35.2, -0.4, 36.8, 0.4], "utm": "36/37", "country": "Kenya"},
    "victoria": {"aoi": [143.2, -38.0, 144.8, -37.2], "utm": "54/55", "country": "Australia"},
}
YEARS = [2019, 2022, 2024]
EXISTING = {("bavaria", 2024): "data/eo_snapshot.json"}
OUT = Path(__file__).resolve().parent.parent / "data" / "eo_regions"


def write_gz(path: Path, doc: dict) -> str:
    raw = (json.dumps(doc, separators=(",", ":"), sort_keys=True) + "\n").encode()
    buf = io.BytesIO()
    with gzip.GzipFile(filename="", mode="wb", fileobj=buf, mtime=0, compresslevel=9) as z:
        z.write(raw)
    path.write_bytes(buf.getvalue())
    return hashlib.sha256(path.read_bytes()).hexdigest()


def fetch(region: str, year: int) -> tuple[dict, dict]:
    aoi = REGIONS[region]["aoi"]
    interval = f"{year}-01-01T00:00:00Z/{year}-12-31T23:59:59Z"
    items: list[dict] = []
    counts: dict[str, int] = {}
    dropped = 0
    for src in SOURCES:
        for c in src["collections"]:
            got = search(src["search"], c, aoi, interval)
            if src["name"] == "usgs-landsat":
                keep = [f for f in got if f["id"][:4] in ("LC08", "LC09")]
                dropped += len(got) - len(keep)
                got = keep
            counts[c] = len(got)
            print(f"{region} {year} {c}: {len(got)} items", flush=True)
            items.extend({**slim(f), "source": src["name"]} for f in got)
    items.sort(key=lambda f: (f["collection"], f["id"]))
    doc = {
        "description": "Public STAC item metadata (identifiers, footprints, acquisition and processing attributes). "
                       "No imagery and no asset links.",
        "region": region, "year": year,
        "retrieved_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "aoi_bbox_lonlat": aoi, "interval": interval,
        "landsat_filter": "ids starting LC08 or LC09", "landsat_dropped": dropped,
        "sources": [{"name": s["name"], "search_endpoint": s["search"], "collections": s["collections"],
                     **LICENSES[s["name"]]} for s in SOURCES],
        "items": items,
    }
    return doc, {"items": len(items), "by_collection": counts, "landsat_dropped": dropped,
                 "retrieved_utc": doc["retrieved_utc"], "aoi_bbox_lonlat": aoi, "interval": interval}


def write_manifest() -> dict:
    """Rebuild MANIFEST.json from the files present, so that several fetch processes can run side by side."""
    man = {"regions": REGIONS, "years": YEARS, "existing": {f"{r}_{y}": p for (r, y), p in EXISTING.items()},
           "files": {}}
    for path in sorted(OUT.glob("*.json.gz")):
        doc = json.loads(gzip.decompress(path.read_bytes()))
        fixed = 0
        for f in doc["items"]:
            kind = "MultiPolygon" if isinstance(f["geometry"]["coordinates"][0][0][0], list) else "Polygon"
            if f["geometry"]["type"] != kind:
                f["geometry"]["type"] = kind
                fixed += 1
        if fixed:
            doc["geometry_type_corrected"] = doc.get("geometry_type_corrected", 0) + fixed
            write_gz(path, doc)
        counts: dict[str, int] = {}
        for f in doc["items"]:
            counts[f["collection"]] = counts.get(f["collection"], 0) + 1
        man["files"][path.name] = {"items": len(doc["items"]), "by_collection": counts,
                                   "landsat_dropped": doc["landsat_dropped"],
                                   "geometry_type_corrected": doc.get("geometry_type_corrected", 0), "retrieved_utc": doc["retrieved_utc"],
                                   "aoi_bbox_lonlat": doc["aoi_bbox_lonlat"], "interval": doc["interval"],
                                   "sha256": hashlib.sha256(path.read_bytes()).hexdigest()}
    (OUT / "MANIFEST.json").write_text(json.dumps(man, indent=2, sort_keys=True) + "\n")
    return man


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--only", nargs="*")
    ap.add_argument("--manifest-only", action="store_true")
    args = ap.parse_args()
    OUT.mkdir(parents=True, exist_ok=True)
    if not args.manifest_only:
        for region in REGIONS:
            for year in YEARS:
                name = f"{region}_{year}"
                if (region, year) in EXISTING or (args.only and name not in args.only):
                    continue
                doc, _info = fetch(region, year)
                write_gz(OUT / f"{name}.json.gz", doc)
    man = write_manifest()
    print(json.dumps({k: v["items"] for k, v in man["files"].items()}))


if __name__ == "__main__":
    main()

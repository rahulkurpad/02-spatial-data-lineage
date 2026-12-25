#!/usr/bin/env python3
"""Fetch public STAC item metadata (no imagery, no asset links) and write data/eo_snapshot.json.

Sources: the Copernicus Data Space Ecosystem STAC catalogue (Sentinel-2 L1C and L2A) and the USGS Landsat STAC
server (Collection 2 Level-1 and Level-2 surface reflectance). Standard library only. Run once to refresh the
snapshot; the benchmark reads the committed snapshot and needs no network.

    python3 scripts/fetch_eo_snapshot.py [--out data/eo_snapshot.json]
"""

from __future__ import annotations

import argparse
import json
import time
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

AOI = [11.0, 47.7, 12.6, 48.5]
INTERVAL = "2024-01-01T00:00:00Z/2024-12-31T23:59:59Z"
SOURCES = [
    {"name": "copernicus", "search": "https://stac.dataspace.copernicus.eu/v1/search",
     "collections": ["sentinel-2-l1c", "sentinel-2-l2a"]},
    {"name": "usgs-landsat", "search": "https://landsatlook.usgs.gov/stac-server/search",
     "collections": ["landsat-c2l1", "landsat-c2l2-sr"]},
]
KEEP = [
    "datetime", "platform", "eo:cloud_cover", "processing:level", "processing:version", "processing:datetime",
    "product:type", "grid:code", "sat:relative_orbit", "sat:absolute_orbit", "eopf:datatake_id",
    "eopf:datastrip_id", "proj:epsg", "proj:shape", "proj:transform", "landsat:wrs_path", "landsat:wrs_row",
    "landsat:scene_id", "landsat:collection_category", "landsat:collection_number", "landsat:correction",
]
LICENSES = {
    "copernicus": {"terms": "Copernicus Sentinel data: free, full and open access",
                   "reference": "Commission Delegated Regulation (EU) No 1159/2013, https://eur-lex.europa.eu/eli/reg_del/2013/1159/oj"},
    "usgs-landsat": {"terms": "USGS Landsat data: no restrictions on use or redistribution; source statement requested",
                     "reference": "https://www.usgs.gov/faqs/are-there-any-restrictions-use-or-redistribution-landsat-data"},
}


def post(url: str, body: dict) -> dict:
    req = urllib.request.Request(url, data=json.dumps(body).encode(), headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=120) as r:
        return json.load(r)


def post_retry(url: str, body: dict, tries: int = 4) -> dict:
    for k in range(tries):
        try:
            return post(url, body)
        except (OSError, ValueError):
            if k == tries - 1:
                raise
            time.sleep(5 * (k + 1))
    raise RuntimeError("unreachable")


def rnd(obj):
    if isinstance(obj, float):
        return round(obj, 6)
    if isinstance(obj, list):
        return [rnd(x) for x in obj]
    return obj


def search(url: str, collection: str, aoi: list[float] | None = None, interval: str | None = None) -> list[dict]:
    body = {"collections": [collection], "bbox": aoi or AOI, "datetime": interval or INTERVAL, "limit": 100,
            "sortby": [{"field": "id", "direction": "asc"}]}
    items: list[dict] = []
    while True:
        page = post_retry(url, body)
        items.extend(page["features"])
        nxt = next((ln for ln in page.get("links", []) if ln.get("rel") == "next"), None)
        if not nxt or not page["features"]:
            return items
        if isinstance(nxt.get("body"), dict):
            body = {**body, **nxt["body"]}
        else:
            return items


def slim(f: dict) -> dict:
    props = {k: f["properties"][k] for k in KEEP if k in f["properties"]}
    return {"id": f["id"], "collection": f["collection"], "bbox": rnd(f["bbox"]),
            "geometry": {"type": f["geometry"]["type"], "coordinates": rnd(f["geometry"]["coordinates"])},
            "properties": props}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=str(Path(__file__).resolve().parent.parent / "data" / "eo_snapshot.json"))
    out = Path(ap.parse_args().out)
    items: list[dict] = []
    for src in SOURCES:
        for c in src["collections"]:
            got = search(src["search"], c)
            print(f"{c}: {len(got)} items")
            items.extend({**slim(f), "source": src["name"]} for f in got)
    items.sort(key=lambda f: (f["collection"], f["id"]))
    doc = {
        "description": "Public STAC item metadata (identifiers, footprints, acquisition and processing attributes). "
                       "No imagery and no asset links.",
        "retrieved_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "aoi_bbox_lonlat": AOI,
        "interval": INTERVAL,
        "sources": [{"name": s["name"], "search_endpoint": s["search"], "collections": s["collections"],
                     **LICENSES[s["name"]]} for s in SOURCES],
        "items": items,
    }
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(doc, separators=(",", ":"), sort_keys=True) + "\n")
    print(f"wrote {out} ({out.stat().st_size} bytes, {len(items)} items)")


if __name__ == "__main__":
    main()

#!/usr/bin/env python3
"""Fetch public records of the Copernicus Data Space Traceability Service for the Sentinel-2 items of each
region-year and write data/eo_traces/<region>_<year>.json.gz.

Two queries, both read-only GET requests to https://trace.dataspace.copernicus.eu/api/v1:

1. ``/traces/obsolete?name_prefix=<mission>_<level>_<sensing start>`` for a seeded random datatake per sensing
   month present in the catalogue snapshot and for every datatake with a repeated tile key, for both levels, paged with ``after`` (at most MAX_PAGES pages of
   20). A datatake covers about 200 tiles, so querying every datatake would take hours per region-year. Records whose
   MGRS tile is one of the region's tiles are kept. These are provider-issued OBSOLETE events ("no longer recommended
   for use") with the provider's reason code.
2. ``/traces/name/<item id>.SAFE.zip`` for a seeded sample of catalogue items (every item whose tile key occurs more
   than once, at most 80, and 30 other L1C and 30 other L2A items) and for the in-region obsolete products of query 1
   (at most 150), whose earlier traces name their datastrip. These records list the product's input
   components (tile granule and datastrip names) and its events.

Kept fields: product name, product hash and size, input component names, the number of listed contents, event,
obsolescence reason, timestamp and hash algorithm. Signatures, certificates, per-file content lists and the
registering account are dropped. Terms: https://dataspace.copernicus.eu/terms-and-conditions .

    python3 scripts/fetch_trace_evidence.py [--only bavaria_2024 ...]
"""

from __future__ import annotations

import argparse
import gzip
import hashlib
import json
import random
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from fetch_eo_regions import EXISTING, REGIONS, YEARS, write_gz  # noqa: E402

BASE = "https://trace.dataspace.copernicus.eu/api/v1"
ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "data" / "eo_traces"
TERMS = "https://dataspace.copernicus.eu/terms-and-conditions"
TILE = re.compile(r"_T(\d\d[A-Z]{3})_")
N_SAMPLE = 30
N_REPEAT_MAX = 80
N_OBSOLETE_MAX = 150
MAX_PAGES = 40


def get(url: str, tries: int = 4):
    for k in range(tries):
        try:
            with urllib.request.urlopen(url, timeout=90) as r:
                return json.load(r)
        except urllib.error.HTTPError as e:
            if e.code == 404:
                return []
            if k == tries - 1:
                raise
        except (OSError, ValueError):
            if k == tries - 1:
                raise
        time.sleep(3 * (k + 1))
    raise RuntimeError("unreachable")


def slim_trace(t: dict) -> dict:
    p = t.get("product") or {}
    return {"name": p.get("name"), "hash": p.get("hash"), "size": p.get("size"),
            "inputs": sorted(i["name"] for i in (p.get("inputs") or [])),
            "n_contents": len(p.get("contents") or []), "event": t.get("event"),
            "obsolescence": t.get("obsolescence"), "timestamp": t.get("timestamp"),
            "hash_algorithm": t.get("hash_algorithm")}


def load_items(region: str, year: int) -> list[dict]:
    if (region, year) in EXISTING:
        return json.loads((ROOT / EXISTING[(region, year)]).read_text())["items"]
    return json.loads(gzip.decompress((ROOT / "data" / "eo_regions" / f"{region}_{year}.json.gz").read_bytes()))["items"]


def tile_key(f: dict) -> tuple:
    p = f["properties"]
    return f["collection"], p.get("grid:code"), p.get("datetime"), p.get("sat:relative_orbit")


def fetch(region: str, year: int) -> dict:
    items = [f for f in load_items(region, year) if f["source"] == "copernicus"]
    tiles = {f["properties"]["grid:code"][5:] for f in items if f["properties"].get("grid:code")}
    rng = random.Random(f"{region}-{year}")
    by_month: dict[str, set[str]] = {}
    for f in items:
        by_month.setdefault(f["id"][11:17], set()).add(f["id"][:3] + f["id"][10:26])
    random_dt = sorted(rng.choice(sorted(v)) for _m, v in sorted(by_month.items()))
    counts: dict[tuple, int] = {}
    for f in items:
        counts[tile_key(f)] = counts.get(tile_key(f), 0) + 1
    repeated_dt = sorted({f["id"][:3] + f["id"][10:26] for f in items if counts[tile_key(f)] > 1} - set(random_dt))
    prefixes = [d[:3] + lvl + d[3:] for d in random_dt + repeated_dt for lvl in ("_MSIL1C", "_MSIL2A")]
    obsolete: list[dict] = []
    totals: dict[str, int] = {}
    truncated: list[str] = []
    n_requests = 0
    for pre in prefixes:
        after = None
        pages = 0
        while True:
            q = {"name_prefix": pre, **({"after": after} if after else {})}
            page = get(f"{BASE}/traces/obsolete?{urllib.parse.urlencode(q)}")
            n_requests += 1
            pages += 1
            totals.setdefault(pre, page.get("total", 0))
            for t in page.get("traces", []):
                m = TILE.search(t["product"]["name"])
                if m and m.group(1) in tiles:
                    obsolete.append(slim_trace(t))
            after = page.get("next")
            if not after or not page.get("traces"):
                break
            if pages >= MAX_PAGES:
                truncated.append(pre)
                break
            time.sleep(0.1)
        time.sleep(0.1)
    repeated = sorted(f["id"] for f in items if counts[tile_key(f)] > 1)[:N_REPEAT_MAX]
    rest = sorted(f["id"] for f in items if counts[tile_key(f)] == 1)
    sample = [i for lvl in ("MSIL1C", "MSIL2A") for i in rng.sample([x for x in rest if lvl in x],
                                                                    min(N_SAMPLE, sum(lvl in x for x in rest)))]
    by_name: dict[str, list[dict]] = {}
    for i in sorted(set(repeated) | set(sample)):
        by_name[i] = [slim_trace(t) for t in get(f"{BASE}/traces/name/{urllib.parse.quote(i)}.SAFE.zip")]
        n_requests += 1
        time.sleep(0.1)
    obsolete.sort(key=lambda t: (t["name"], t["timestamp"]))
    obsolete_names = sorted({t["name"][: -len(".SAFE.zip")] for t in obsolete if t["name"].endswith(".SAFE.zip")})
    for i in obsolete_names[:N_OBSOLETE_MAX]:
        if i not in by_name:
            by_name[i] = [slim_trace(t) for t in get(f"{BASE}/traces/name/{urllib.parse.quote(i)}.SAFE.zip")]
            n_requests += 1
            time.sleep(0.1)
    return {"region": region, "year": year, "endpoint": BASE, "terms": TERMS,
            "retrieved_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "datatake_prefixes": prefixes, "datatakes_random": random_dt, "datatakes_repeated": repeated_dt, "obsolete_totals": totals, "truncated_prefixes": truncated,
            "region_tiles": sorted(tiles), "requests": n_requests,
            "sample_repeated": repeated, "sample_random": sorted(sample), "obsolete": obsolete, "by_name": by_name}


def write_manifest() -> dict:
    """Rebuild MANIFEST.json from the files present, so that several fetch processes can run side by side."""
    man = {"endpoint": BASE, "terms": TERMS, "fields_kept": "product name, hash, size, input component names, "
           "number of contents, event, obsolescence reason, timestamp, hash algorithm", "files": {}}
    for path in sorted(OUT.glob("*.json.gz")):
        doc = json.loads(gzip.decompress(path.read_bytes()))
        man["files"][path.name] = {
            "sha256": hashlib.sha256(path.read_bytes()).hexdigest(), "retrieved_utc": doc["retrieved_utc"],
            "requests": doc["requests"], "obsolete_records": len(doc["obsolete"]),
            "products_looked_up": len(doc["by_name"]),
            "products_with_traces": sum(1 for v in doc["by_name"].values() if v)}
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
                if args.only and name not in args.only:
                    continue
                write_gz(OUT / f"{name}.json.gz", fetch(region, year))
                print(name, "done", flush=True)
    man = write_manifest()
    print(json.dumps({k: v["obsolete_records"] for k, v in man["files"].items()}))


if __name__ == "__main__":
    main()

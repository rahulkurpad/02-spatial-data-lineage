"""Check that the committed results support the claims the paper makes, and that the paper fragments are current.

Usage: python scripts/check_claims.py [--allow-dirty]
Exit status 0 when every check passes. Each line prints PASS or FAIL with the evidence.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
RES = ROOT / "results"
failures: list[str] = []


def check(name: str, ok: bool, evidence: str) -> None:
    print(f"{'PASS' if ok else 'FAIL'}  {name}: {evidence}")
    if not ok:
        failures.append(name)


def rows(name: str) -> list[dict]:
    with open(RES / "raw" / f"{name}.csv", newline="") as f:
        return list(csv.DictReader(f))


def sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--allow-dirty", action="store_true")
    args = ap.parse_args()
    env = json.loads((RES / "environment.json").read_text())
    man = json.loads((RES / "manifest.json").read_text())

    check("provenance: run from a clean tree", args.allow_dirty or env.get("code_dirty") is False,
          f"code_dirty={env.get('code_dirty')} git_head_at_run={str(env.get('git_head_at_run'))[:12]}")
    sys.path.insert(0, str(ROOT / "src"))
    from spatial_lineage.bench.env import code_tree_hash

    check("provenance: code tree hash matches the results", env.get("code_tree_sha256") == code_tree_hash(),
          f"recorded {str(env.get('code_tree_sha256'))[:16]}")
    snap = ROOT / "data" / "eo_snapshot.json"
    check("provenance: snapshot hash", env.get("eo_snapshot_sha256") == sha(snap), sha(snap)[:16])
    bad = [n for n, h in man["raw_files"].items() if sha(RES / "raw" / n) != h]
    check("provenance: raw files match the manifest", not bad, f"{len(man['raw_files'])} files, mismatches {bad}")

    for name in ("scale", "depth", "fanin", "versions", "overlap", "hops", "spatial", "fairness"):
        r = rows(name)
        check(f"agreement: synthetic {name}", all(x["agree"] == "1" for x in r), f"{len(r)} comparisons")
    q = rows("eo_queries")
    check("agreement: catalogue queries (graph and SQLite)", all(x["agree"] == "1" for x in q if x["engine"] != "rdf"),
          f"{sum(1 for x in q if x['engine'] != 'rdf')} rows")
    sp = rows("eo_spatial")
    pairs = {(x["center"], x["qi"]) for x in sp}
    check("spatial: no disagreement between stores or with the reference implementation",
          all(x["engines_agree"] == "1" and x["oracle_ok"] == "1" for x in sp),
          f"{len(sp)} rows from {len(pairs)} distinct centre/map pairs")
    check("spatial: rows are not independent (rows exceed pairs)", len(sp) > len(pairs), f"{len(sp)} rows, {len(pairs)} pairs")

    a1 = rows("a1")
    zero = [x for x in a1 if float(x["p_violate"]) == 0.0]
    check("A1: negative control changed no answer", all(x["changed"] == "0" for x in zero) and bool(zero), f"{len(zero)} rows")
    viol = [x for x in a1 if float(x["p_violate"]) > 0.0]
    flag = sum(int(x["changed_flag"]) for x in viol)
    sets = sum(int(x["changed_set"]) for x in viol)
    check("A1: violations changed the incomplete flag and no result set", flag > 0 and sets == 0, f"flag changes {flag}, set changes {sets}")

    pol = rows("policy")
    check("policy: enforced answers equal the reference implementation", all(x["oracle_ok"] == "1" for x in pol if "oracle_ok" in x),
          f"{len(pol)} rows")

    rp = {(x["group"], x["key"]): x["value"] for x in rows("eo_reprocessing")}
    cases = rows("eo_reprocessing_cases")
    check("reprocessing: stores and reference agree on every case",
          all(c["stores_agree"] == "1" and c["oracle_ok"] == "1" and c["compare_stores_agree"] == "1" and c["supersedes_ok"] == "1" for c in cases),
          f"{len(cases)} case rows")
    check("reprocessing: only keys sharing one datastrip count as reprocessed",
          int(rp[("audit", "keys_repeated_same_datastrip")]) == int(rp[("cases", "reprocessed_assets_l1c")]),
          f"{rp[('audit', 'keys_repeated_same_datastrip')]} keys, {rp[('cases', 'reprocessed_assets_l1c')]} L1C assets")

    for sub in ("eo_regions", "eo_traces"):
        mpath = ROOT / "data" / sub / "MANIFEST.json"
        m = json.loads(mpath.read_text())
        bad = [n for n, i in m["files"].items() if sha(ROOT / "data" / sub / n) != i["sha256"]]
        check(f"provenance: {sub} files match their manifest", not bad, f"{len(m['files'])} files, mismatches {bad}")
        check(f"provenance: {sub} manifest hash recorded", env.get(f"{sub}_manifest_sha256") == sha(mpath),
              sha(mpath)[:16])

    rg = rows("eo_regions")
    kv = {(x["region"], x["year"], x["group"], x["key"]): x["value"] for x in rg}
    ry = sorted({(x["region"], x["year"]) for x in rg})
    check("regions: four regions and three years", len({r for r, _ in ry}) == 4 and len({y for _, y in ry}) == 3,
          f"{len(ry)} region-years")
    same = all(kv[("bavaria", "2024", "audit", k)] == rp[("audit", k)]
               for k in ("tile_keys", "keys_repeated_same_datastrip", "keys_repeated_adjacent_datastrips",
                         "l2a_unique_identifier_match", "l2a_unique_time_rule_agrees"))
    check("regions: Bavaria 2024 audit equals the single-region audit", same, "five audit counts")
    rsp = rows("eo_regions_spatial")
    rpairs = {(x["region"], x["year"], x["center"], x["qi"]) for x in rsp}
    check("regions: the stores agree on every spatial answer", all(x["engines_agree"] == "1" for x in rsp),
          f"{len(rsp)} rows, {len(rpairs)} pairs")
    dis = [x for x in rsp if x["oracle_ok"] != "1"]
    check("regions: every reference disagreement is a reference over-report that shapely rejects",
          all(x["shapely_sides_with_stores"] == "1" and x["store_only"] == "0" for x in dis), f"{len(dis)} rows")
    rc = rows("eo_regions_cases")
    check("regions: reprocessing cases agree and are linked by supersedes",
          all(c["stores_agree"] == "1" and c["supersedes_ok"] == "1" for c in rc), f"{len(rc)} case rows")
    l1c_named = sum(int(kv[(r, y, "traces", "l2a_inputs_naming_l1c")]) for r, y in ry
                    if (r, y, "traces", "l2a_inputs_naming_l1c") in kv)
    check("traces: no L2A trace names an L1C input (the L1C-to-L2A link stays inferred)", l1c_named == 0,
          f"{l1c_named} records")
    tr_ry = sum(int(kv[(r, y, "traces", "available")]) for r, y in ry)
    check("traces: every region-year has trace records", tr_ry == len(ry), f"{tr_ry} of {len(ry)}")
    st = rows("stores")
    engines = sorted({x["engine"] for x in st})
    check("stores: every engine returned the graph store's answer", all(x["agree"] == "1" for x in st),
          f"{len(st)} rows, engines {engines}")
    check("stores: SPARQL engines were measured", {"rdflib", "oxigraph_mem", "oxigraph_disk", "oxigraph_mem_naive"}
          <= set(engines), "rdflib, Oxigraph memory/disk, naive form")

    tmp = Path(tempfile.mkdtemp(prefix="claims-"))
    try:
        shutil.copytree(RES, tmp / "results")
        subprocess.run([sys.executable, "-m", "spatial_lineage.bench.cli", "report", "--out", str(tmp / "results"),
                        "--paper-dir", str(tmp / "paper")], check=True, cwd=ROOT, capture_output=True,
                       env={"PYTHONPATH": str(ROOT / "src"), "PATH": "/usr/bin:/bin", "MPLBACKEND": "Agg",
                            "HOME": str(tmp), "MPLCONFIGDIR": str(tmp)})
        stale = [p.name for p in sorted((tmp / "paper" / "generated").glob("*.tex"))
                 if not (ROOT / "paper" / "generated" / p.name).exists()
                 or (ROOT / "paper" / "generated" / p.name).read_text() != p.read_text()]
        check("paper fragments are regenerated from the committed results", not stale, f"stale: {stale}")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    print(f"{len(failures)} failed")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())

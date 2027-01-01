"""Check that the committed results support the claims the paper makes, and that the paper fragments are current.

Usage: python scripts/check_claims.py [--allow-dirty] [--results DIR]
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
    ap.add_argument("--results", help="results directory (default: results/); fragment checks need the paper's")
    args = ap.parse_args()
    global RES
    if args.results:
        RES = Path(args.results).resolve()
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

    # ------------------------------------------------------------------ observed raster workflow
    mpath = ROOT / "data" / "raster_inputs" / "MANIFEST.json"
    m = json.loads(mpath.read_text())
    bad = [n for n, i in m["files"].items() if sha(ROOT / "data" / "raster_inputs" / n) != i["sha256"]]
    check("provenance: raster input files match their manifest", not bad, f"{len(m['files'])} files, mismatches {bad}")
    check("provenance: raster manifest hash recorded", env.get("raster_inputs_manifest_sha256") == sha(mpath),
          sha(mpath)[:16])
    rk = {(x["group"], x["key"]): x["value"] for x in rows("raster_checks")}
    det = all(rk[(f"determinism:{r}", k)] == "1" for r in ("R1", "R2", "R3")
              for k in ("pixel_digests_equal", "file_digests_equal", "incremental_equals_scratch"))
    check("raster: reruns are bit-identical and incremental reprocessing equals a fresh run", det, "R1-R3")
    imp = rows("raster_impact")
    check("raster: the lineage-predicted steps are exactly the executed steps after each input change",
          all(x["predicted_not_executed"] == x["executed_not_predicted"] == "0" and x["engines_agree"] == "1"
              for x in imp), "; ".join(f"{x['change']}: {x['predicted_steps']} predicted, {x['executed_steps']} executed"
                                         for x in imp))
    check("raster: the unchanged rerun executes nothing (negative control)",
          rk[("run:R4", "executed")] == "0", f"executed {rk[('run:R4', 'executed')]}")
    check("raster: observed PROV-JSON has no checked violation and round-trips",
          rk[("prov", "violations")] == "0" and rk[("prov", "roundtrip_match")] == "1",
          f"{rk[('prov', 'instances')]} instances")
    ex = rows("raster_executions")
    done = [x for x in ex if x["status"] == "executed"]
    check("raster: every executed step has a distinct execution id, timestamps, versions and digests",
          len({x["exec_id"] for x in done}) == len(done) and all(x["started"] <= x["ended"] and x["gdal"]
                                                                  and x["output_sha256"] for x in done),
          f"{len(done)} executions")
    rel = rows("raster_relations")
    check("raster: evidence classes are separate (observed and metadata only, no synthetic)",
          {x["evidence"] for x in rel} == {"observed", "metadata"}
          and all(x["subject"].startswith(("file:", "item:")) for x in rel if x["evidence"] == "metadata"),
          f"{sum(x['evidence'] == 'observed' for x in rel)} observed, {sum(x['evidence'] == 'metadata' for x in rel)} metadata")
    rq = rows("raster_queries")
    check("raster: stores, oracle and SPARQL agree on the observed graph",
          all(x["graph_sql"] == x["graph_oracle"] == x["graph_rdf"] == "1" for x in rq), f"{len(rq)} queries")

    # ------------------------------------------------------------------ servers
    se = rows("servers_env")
    sk = {(x["engine"], x["key"]): x["value"] for x in se if not x["dataset"]}
    check("servers: both servers ran from the pinned binaries",
          sk.get(("ox_server", "available")) == "yes" and sk.get(("fuseki", "available")) == "yes"
          and sk.get(("ox_server", "pinned")) == "1" and sk.get(("fuseki", "pinned")) == "1",
          f"oxigraph {sk.get(('ox_server', 'sha256'), '')[:12]}, fuseki {sk.get(('fuseki', 'sha256'), '')[:12]}")
    listen = {x["value"] for x in se if x["key"] == "listen"}
    check("servers: every server listened on loopback only", bool(listen) and listen <= {"127.0.0.1", "[::1]"},
          f"{sorted(listen)}")
    sl = rows("servers_lat")
    engines = {x["engine"] for x in sl}
    check("servers: every engine returned the reference answer",
          all(x["agree"] == "1" for x in sl) and {"ox_server", "fuseki", "fuseki_index"} <= engines,
          f"{len(sl)} rows, engines {sorted(engines)}")
    check("servers: upstream and downstream answers equal the oracle",
          all(x["oracle_ok"] == "1" for x in sl if x["oracle_ok"] != ""), f"{sum(x['oracle_ok'] != '' for x in sl)} rows")
    check("servers: no answer contained an identifier hidden from its principal", all(x["leak"] == "0" for x in sl),
          f"{len(sl)} rows")
    sc = rows("servers_conc")
    rd_ = [x for x in sc if x["mode"] == "read"]
    check("servers: concurrent readers got the reference answers without leaks",
          all(x["mismatches"] == x["leaks"] == x["errors"] == "0" for x in rd_), f"{len(rd_)} runs")
    rw_ = [x for x in sc if x["mode"] == "read+write" and x["engine"] != "graph"]
    check("servers: no torn read under concurrent writes on SQLite, Oxigraph and Fuseki",
          bool(rw_) and all(x["torn"] == x["mismatches"] == x["errors"] == "0" for x in rw_),
          f"{sum(int(x['queries']) for x in rw_)} reads")
    lk = rows("servers_leak")
    anyg = [x for x in lk if x["probe"] == "upstream_any_graph"]
    own = [x for x in lk if x["probe"] in ("upstream_own_graph", "spatial_index_own_graph")]
    check("servers: a client that names no graph reads hidden lineage (the endpoint enforces nothing)",
          sum(int(x["exposing"]) for x in anyg) > 0, f"{sum(int(x['hidden_ids']) for x in anyg)} hidden identifiers")
    check("servers: queries inside the principal's graph expose nothing", all(x["hidden_ids"] == "0" for x in own),
          f"{len(own)} probes")
    idx = {}
    for x in lk:
        idx.setdefault(x["probe"], []).append(x["hidden_ids"])
    check("servers: GeoSPARQL index form misses an inserted geometry that the filter form finds, until rebuilt",
          set(idx.get("inserted_found_filter", ["0"])) == {"1"} and set(idx.get("inserted_found_index", ["1"])) == {"0"}
          and set(idx.get("inserted_found_index_after_rebuild", ["0"])) == {"1"},
          f"{len(idx.get('inserted_found_index', []))} probes")
    ig = rows("servers_ingest")
    check("servers: incremental ingest gives the bulk-load answers", bool(ig) and all(x["agree"] == x["checked"] for x in ig),
          f"{len(ig)} runs")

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

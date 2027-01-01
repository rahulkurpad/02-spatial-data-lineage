import json
import re

from spatial_lineage.bench.cli import main


def test_quick_profile_runs_and_generates_paper_fragments(tmp_path):
    out, paper = tmp_path / "results", tmp_path / "paper"
    assert main(["all", "--profile", "quick", "--out", str(out), "--paper-dir", str(paper)]) == 0
    checks = json.loads((out / "summary" / "checks.json").read_text())
    assert all(v == 1.0 for v in checks["engine_agreement_rate"].values())
    assert checks["policy_oracle"]["queries"] == checks["policy_oracle"]["oracle_ok"] > 0
    macros = (paper / "generated" / "macros.tex").read_text()
    assert re.search(r"\\newcommand\{\\nEngineComparisons\}", macros)
    assert checks["eo_provenance_violations"] == 0 and checks["eo_oracle_ok_rate"] == 1.0
    assert checks["rtree_window_first_plan"] and "INDEX 2:" in checks["rtree_window_first_plan"][0]
    for name in ("scale", "sweeps", "ingest", "storage", "faults", "policy", "params", "realized", "fair", "eo",
                 "eoq", "eospatial", "baseline", "mapping", "checks", "raster", "servers"):
        assert (paper / "generated" / f"tab_{name}.tex").stat().st_size > 0
    manifest = json.loads((out / "manifest.json").read_text())
    assert manifest["raw_files"] and all(len(h) == 64 for h in manifest["raw_files"].values())
    assert (out / "figures" / "fig_scale.pdf").exists() and (out / "figures" / "fig_eo.pdf").exists()
    env = json.loads((out / "environment.json").read_text())
    assert len(env["code_tree_sha256"]) == 64 and "code_dirty" in env

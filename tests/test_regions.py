import hashlib
import json

import numpy as np
import pytest

from spatial_lineage.bench.stats import cluster_ratio_ci, hierarchical_ratio_ci
from spatial_lineage.eo import (
    REGIONS_DIR,
    RESTRICTED_ZONE,
    TRACES_DIR,
    _norm_time,
    build_eo_workload,
    load_region_snapshot,
    load_snapshot,
    parse_s2_name,
    region_years,
    zone_for,
)


def _sha(p):
    return hashlib.sha256(p.read_bytes()).hexdigest()


def test_region_files_match_manifest():
    man = json.loads((REGIONS_DIR / "MANIFEST.json").read_text())
    assert len(man["files"]) >= 11
    for name, info in man["files"].items():
        assert _sha(REGIONS_DIR / name) == info["sha256"], name


def test_trace_files_match_manifest():
    man = json.loads((TRACES_DIR / "MANIFEST.json").read_text())
    for name, info in man["files"].items():
        assert _sha(TRACES_DIR / name) == info["sha256"], name


def test_region_years_cover_four_regions_and_three_years():
    ry = region_years()
    assert {r for r, _ in ry} == {"bavaria", "central_valley", "kenya_equator", "victoria"}
    assert {y for _, y in ry} == {2019, 2022, 2024}


def test_bavaria_2024_is_the_original_snapshot():
    a = load_region_snapshot("bavaria", 2024)
    assert a["items"] == load_snapshot()["items"]
    assert build_eo_workload(a).events == build_eo_workload().events


def test_zone_for_original_area_is_unchanged():
    assert zone_for([11.0, 47.7, 12.6, 48.5]) == RESTRICTED_ZONE
    z = zone_for([0.0, 0.0, 1.6, 0.8])
    assert z == (0.2, 0.6, 0.6, 0.8)


def test_norm_time_equates_precisions():
    assert _norm_time("2019-01-04T10:14:11.024Z") == _norm_time("2019-01-04T10:14:11.024000Z")
    assert _norm_time("2019-01-04T10:14:11Z") == "2019-01-04T10:14:11.000Z"


def test_parse_s2_name():
    n = parse_s2_name("S2C_MSIL1C_20241206T102441_N0511_R065_T33VWE_20260805T082330")
    assert n == {"mission": "S2C", "level": "L1C", "sensing": "20241206T102441", "baseline": "0511",
                 "orbit": "065", "tile": "33VWE", "generated": "20260805T082330"}
    assert parse_s2_name("LC09_L2SP_192027_20240825_20240826_02_T1") is None


@pytest.mark.parametrize("region,year", [("kenya_equator", 2024), ("victoria", 2019)])
def test_other_regions_build_and_link(region, year):
    w = build_eo_workload(load_region_snapshot(region, year))
    assert w.stats["l2a_without_l1c"] <= 0.01 * w.stats["items_used"]
    assert w.stats["maps"] > 0
    ts = [e["ts"] for e in w.events]
    assert min(ts) > -1.0


def test_hierarchical_ci_point_estimate_is_pooled_ratio():
    rng = np.random.default_rng(0)
    keys = [(r, f"{r}_{y}", p) for r in "abcd" for y in (1, 2, 3) for p in range(6) for _ in range(4)]
    den = rng.integers(5, 20, size=len(keys)).astype(float)
    num = den * rng.uniform(0.0, 0.2, size=len(keys))
    est, lo, hi = hierarchical_ratio_ci(num, den, keys, n_boot=400)
    assert est == pytest.approx(num.sum() / den.sum())
    assert lo <= est <= hi
    flat = cluster_ratio_ci(num, den, [k[1:] for k in keys], n_boot=400)
    assert (hi - lo) >= (flat[2] - flat[1]) * 0.5


def test_hierarchical_ci_single_value_clusters():
    keys = [("a", "a1", 0), ("a", "a1", 1), ("b", "b1", 0), ("b", "b1", 1)]
    est, lo, hi = hierarchical_ratio_ci([1, 1, 1, 1], [10, 10, 10, 10], keys, n_boot=100)
    assert est == lo == hi == pytest.approx(0.1)

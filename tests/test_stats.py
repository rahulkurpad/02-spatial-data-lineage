import numpy as np

from spatial_lineage.bench.stats import bootstrap_ci


def test_bca_interval_and_degenerate_inputs():
    v = np.random.default_rng(0).lognormal(0, 1, 8)
    m, lo, hi = bootstrap_ci(v)
    assert lo < hi and abs(m - v.mean()) < 1e-12
    assert bootstrap_ci([2.0, 2.0, 2.0]) == (2.0, 2.0, 2.0)
    assert bootstrap_ci([1.0]) == (1.0, 1.0, 1.0)
    p = bootstrap_ci(v, method="percentile")
    assert p[1] <= p[0] <= p[2]


def test_cluster_ratio_ci_resamples_clusters_not_rows():
    from spatial_lineage.bench.stats import cluster_ratio_ci

    num = [1, 1, 1, 1, 3, 3]
    den = [10, 10, 10, 10, 10, 10]
    est, lo, hi = cluster_ratio_ci(num, den, ["a", "a", "b", "b", "c", "c"], n_boot=500)
    assert abs(est - 10 / 60) < 1e-12 and lo <= est <= hi
    _, lo1, hi1 = cluster_ratio_ci(num, den, list("abcdef"), n_boot=500)
    assert (hi - lo) >= (hi1 - lo1) - 1e-9


def test_zero_failure_upper_bound_matches_rule_of_three():
    from spatial_lineage.bench.stats import zero_failure_upper

    assert abs(zero_failure_upper(72) - 3 / 72) < 0.006

"""Small statistics helpers: bootstrap confidence intervals over independent seeds, percentiles."""

from __future__ import annotations

from statistics import NormalDist

import numpy as np

_ND = NormalDist()


def bootstrap_ci(values, n_boot: int = 4000, alpha: float = 0.05, seed: int = 12345,
                 method: str = "bca") -> tuple[float, float, float]:
    """Mean and bootstrap (1-alpha) CI over the given values (one per seed).

    method="bca" is the bias-corrected and accelerated interval. It adjusts the percentile interval for bias and
    skew but still under-covers at 5 to 10 values, so the intervals are indicative. It falls back to the percentile
    interval when the correction is undefined, and returns [min, max] when all values are equal.
    """
    v = np.asarray(list(values), dtype=float)
    if v.size == 0:
        return float("nan"), float("nan"), float("nan")
    if v.size == 1 or float(v.max() - v.min()) == 0.0:
        return float(v.mean()), float(v.min()), float(v.max())
    rng = np.random.default_rng(seed)
    idx = rng.integers(0, v.size, size=(n_boot, v.size))
    means = v[idx].mean(axis=1)
    theta = float(v.mean())
    qlo, qhi = alpha / 2, 1 - alpha / 2
    if method == "bca":
        frac = float(np.mean(means < theta))
        if 0.0 < frac < 1.0:
            z0 = _ND.inv_cdf(frac)
            jack = (v.sum() - v) / (v.size - 1)
            d = jack.mean() - jack
            den = 6.0 * float((d**2).sum()) ** 1.5
            acc = float((d**3).sum()) / den if den > 0 else 0.0

            def adj(q: float) -> float:
                z = _ND.inv_cdf(q)
                return _ND.cdf(z0 + (z0 + z) / (1 - acc * (z0 + z)))

            qlo, qhi = adj(qlo), adj(qhi)
    lo, hi = np.quantile(means, [min(max(qlo, 0.0), 1.0), min(max(qhi, 0.0), 1.0)])
    return theta, float(lo), float(hi)


def pct(values, q: float) -> float:
    v = np.asarray(list(values), dtype=float)
    return float(np.percentile(v, q)) if v.size else float("nan")


def paired_ratio_ci(num, den, **kw) -> tuple[float, float, float]:
    """Bootstrap CI of the mean of per-seed ratios num/den."""
    r = [a / b for a, b in zip(num, den) if b > 0]
    return bootstrap_ci(r, **kw)


def cluster_ratio_ci(num, den, clusters, n_boot: int = 4000, alpha: float = 0.05, seed: int = 12345):
    """Pooled ratio sum(num)/sum(den) with a percentile bootstrap CI that resamples whole clusters.

    Rows that share a cluster (for example the same window centre and delivered map, queried in several CRSs and
    sizes) are not independent, so the cluster is the unit of replication.
    """
    num = np.asarray(list(num), dtype=float)
    den = np.asarray(list(den), dtype=float)
    labels = list(clusters)
    uniq = sorted(set(labels))
    idx_of = {c: i for i, c in enumerate(uniq)}
    cn = np.zeros(len(uniq))
    cd = np.zeros(len(uniq))
    for lab, a, b in zip(labels, num, den):
        cn[idx_of[lab]] += a
        cd[idx_of[lab]] += b
    est = float(cn.sum() / cd.sum()) if cd.sum() else float("nan")
    rng = np.random.default_rng(seed)
    pick = rng.integers(0, len(uniq), size=(n_boot, len(uniq)))
    d = cd[pick].sum(axis=1)
    r = np.where(d > 0, cn[pick].sum(axis=1) / np.where(d > 0, d, 1), np.nan)
    lo, hi = np.nanquantile(r, [alpha / 2, 1 - alpha / 2])
    return est, float(lo), float(hi)


def hierarchical_ratio_ci(num, den, keys, n_boot: int = 4000, alpha: float = 0.05, seed: int = 12345):
    """Pooled ratio sum(num)/sum(den) with a percentile interval from a nested cluster bootstrap.

    keys holds one tuple per row, outermost cluster first, for example (region, region-year, centre/map pair). Each
    replicate resamples outer clusters with replacement, then inner clusters within each chosen outer cluster, down to
    the innermost key; rows sharing the innermost key stay together. With few outer clusters (here four regions) the
    interval is indicative and tends to be too narrow.
    """
    num = np.asarray(list(num), dtype=float)
    den = np.asarray(list(den), dtype=float)
    keys = [tuple(k) for k in keys]
    depth = len(keys[0])
    leaf_n: dict[tuple, float] = {}
    leaf_d: dict[tuple, float] = {}
    for k, a, b in zip(keys, num, den):
        leaf_n[k] = leaf_n.get(k, 0.0) + a
        leaf_d[k] = leaf_d.get(k, 0.0) + b
    tree: dict = {}
    for k in leaf_n:
        node = tree
        for part in k[:-1]:
            node = node.setdefault(part, {})
        node.setdefault(k[-1], k)

    def children(node):
        return [node[c] for c in sorted(node)]

    est = float(num.sum() / den.sum()) if den.sum() else float("nan")
    rng = np.random.default_rng(seed)

    def draw(node, level) -> tuple[float, float]:
        kids = children(node)
        pick = rng.integers(0, len(kids), size=len(kids))
        sn = sd = 0.0
        for i in pick:
            if level == depth - 1:
                sn += leaf_n[kids[i]]
                sd += leaf_d[kids[i]]
            else:
                a, b = draw(kids[i], level + 1)
                sn += a
                sd += b
        return sn, sd

    reps = []
    for _ in range(n_boot):
        a, b = draw(tree, 0)
        reps.append(a / b if b > 0 else np.nan)
    lo, hi = np.nanquantile(np.asarray(reps), [alpha / 2, 1 - alpha / 2])
    return est, float(lo), float(hi)


def zero_failure_upper(n: int, alpha: float = 0.05) -> float:
    """One-sided (1-alpha) Clopper-Pearson upper bound on a failure rate after 0 failures in n independent trials."""
    return 1.0 - alpha ** (1.0 / n)

"""Statistics for Assist mode: weighted κ, ICC(A,1), Wilson CI, Se/Sp.

Unweighted Cohen's κ comes from stats_kappa.cohen_kappa (shared with Bench mode).
"""
from __future__ import annotations

from typing import Sequence

import numpy as np
from scipy import stats

from stats_kappa import Z975, confusion


def weighted_kappa(a: Sequence, b: Sequence, categories: Sequence, weights: str = "linear",
                   n_boot: int = 2000, seed: int = 20261206) -> dict:
    """Cohen's weighted κ for ordinal categories (linear or quadratic disagreement weights),
    percentile bootstrap 95% CI over items."""
    cats = list(categories)
    k = len(cats)
    i, j = np.meshgrid(np.arange(k), np.arange(k), indexing="ij")
    w = np.abs(i - j) / (k - 1) if weights == "linear" else ((i - j) / (k - 1)) ** 2

    def kw(m):
        n = m.sum()
        if n == 0:
            return np.nan
        p = m / n
        e = np.outer(p.sum(1), p.sum(0))
        de = (w * e).sum()
        return np.nan if np.isclose(de, 0) else 1 - (w * p).sum() / de

    m = confusion(a, b, cats)
    n = int(m.sum())
    est = kw(m)
    lo = hi = np.nan
    if n >= 2 and n_boot:
        idx = {c: t for t, c in enumerate(cats)}
        ai, bi = np.array([idx[x] for x in a]), np.array([idx[y] for y in b])
        rng = np.random.default_rng(seed)
        ks = []
        for _ in range(n_boot):
            s = rng.integers(0, n, n)
            mb = np.zeros((k, k))
            np.add.at(mb, (ai[s], bi[s]), 1)
            ks.append(kw(mb))
        ks = np.array(ks)
        ks = ks[np.isfinite(ks)]
        if ks.size:
            lo, hi = np.percentile(ks, [2.5, 97.5])
    return {"n": n, "kappa": float(est), "ci_low": float(lo), "ci_high": float(hi),
            "weights": weights}


def icc_a1(x: np.ndarray, alpha: float = 0.05) -> dict:
    """ICC(A,1): two-way random effects, absolute agreement, single rater
    (McGraw & Wong 1996 case 2A = Shrout & Fleiss ICC(2,1)), with F-based CI.
    x: n items × k raters, no missing values."""
    x = np.asarray(x, dtype=float)
    n, k = x.shape
    if n < 2 or k < 2:
        return {"n": n, "icc": np.nan, "ci_low": np.nan, "ci_high": np.nan}
    gm = x.mean()
    ssr = k * ((x.mean(1) - gm) ** 2).sum()
    ssc = n * ((x.mean(0) - gm) ** 2).sum()
    sse = ((x - gm) ** 2).sum() - ssr - ssc
    msr, msc = ssr / (n - 1), ssc / (k - 1)
    mse = sse / ((n - 1) * (k - 1))
    den = msr + (k - 1) * mse + k * (msc - mse) / n
    if np.isclose(den, 0):
        return {"n": n, "icc": np.nan, "ci_low": np.nan, "ci_high": np.nan}
    icc = (msr - mse) / den
    lo = hi = np.nan
    if 0 < icc < 1 and mse > 0:
        a = k * icc / (n * (1 - icc))
        b = 1 + k * icc * (n - 1) / (n * (1 - icc))
        v = (a * msc + b * mse) ** 2 / ((a * msc) ** 2 / (k - 1) + (b * mse) ** 2 / ((n - 1) * (k - 1)))
        fs = stats.f.ppf(1 - alpha / 2, n - 1, v)
        fs2 = stats.f.ppf(1 - alpha / 2, v, n - 1)
        lo = n * (msr - fs * mse) / (fs * (k * msc + (k * n - k - n) * mse) + n * msr)
        hi = n * (fs2 * msr - mse) / (k * msc + (k * n - k - n) * mse + n * fs2 * msr)
    return {"n": n, "icc": float(icc), "ci_low": float(lo), "ci_high": float(hi)}


def wilson(x: int, n: int, z: float = Z975) -> tuple[float, float, float]:
    """Proportion with Wilson score 95% CI."""
    if n == 0:
        return np.nan, np.nan, np.nan
    p = x / n
    d = 1 + z * z / n
    c = (p + z * z / (2 * n)) / d
    h = z * np.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / d
    return p, max(0.0, c - h), min(1.0, c + h)


def se_sp(pred: Sequence, truth: Sequence, pos: str = "BDD+") -> dict:
    """Se/Sp with Wilson CI. Predictions other than pos/neg (e.g. 'ข้อมูลไม่พอ') count as
    errors (conservative) and are reported separately."""
    pred, truth = list(pred), list(truth)
    tp = sum(p == pos and t == pos for p, t in zip(pred, truth))
    npos = sum(t == pos for t in truth)
    tn = sum(p != pos and p in ("BDD−",) and t != pos for p, t in zip(pred, truth))
    nneg = sum(t != pos for t in truth)
    indet = sum(p not in (pos, "BDD−") for p in pred)
    se, sel, seh = wilson(tp, npos)
    sp, spl, sph = wilson(tn, nneg)
    return {"n_pos": npos, "TP": tp, "Se": se, "Se_low": sel, "Se_high": seh,
            "n_neg": nneg, "TN": tn, "Sp": sp, "Sp_low": spl, "Sp_high": sph,
            "indeterminate": indet}

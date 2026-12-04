"""Compare model variants fairly: same LOSO split, same metric (freezes caught at a false-beat budget).

    python -m ml.experiments --sensor ankle

Each variant: LOSO gradient boosting (no inner threshold search; the operating curve picks
the threshold), then optional causal smoothing of the probability, then the live beat logic.
"""

from __future__ import annotations

import argparse
import time

import numpy as np
import pandas as pd

from ml.dataset import load_windows
from ml.evaluate import sweep
from ml.features import FEATURE_NAMES, LONG_FEATURE_NAMES, STEP_S
from ml.model import make_classifier

TARGETS = (10, 25)
KEY = ["mag_fi", "mag_loco_pow", "mag_frz_pow", "mag_total_pow", "vert_loco_pow", "horiz_loco_pow",
       "mag_std", "vert_frz_pow", "horiz_frz_pow", "mag_dom_hz"]


def context_block(F: np.ndarray, lags_w: tuple[int, ...], roll_w: int) -> np.ndarray:
    """Causal history for ONE segment: lagged values, deltas, rolling mean/std over roll_w windows."""
    m = len(F)
    out = []
    for lag in lags_w:
        idx = np.maximum(np.arange(m) - lag, 0)
        prev = F[idx]
        out += [prev, F - prev]
    if roll_w > 1:
        c = np.cumsum(np.vstack([np.zeros((1, F.shape[1])), F]), axis=0)
        c2 = np.cumsum(np.vstack([np.zeros((1, F.shape[1])), F ** 2]), axis=0)
        hi = np.arange(1, m + 1)
        lo = np.maximum(hi - roll_w, 0)
        n = (hi - lo)[:, None]
        mean = (c[hi] - c[lo]) / n
        var = np.maximum((c2[hi] - c2[lo]) / n - mean ** 2, 0)
        out += [mean, np.sqrt(var)]
    return np.hstack(out) if out else np.empty((m, 0))


def build_X(w: pd.DataFrame, base_cols: list[str], ctx_cols: list[str], lags_s: tuple[float, ...], roll_s: float) -> np.ndarray:
    lags_w = tuple(int(round(s / STEP_S)) for s in lags_s)
    roll_w = int(round(roll_s / STEP_S))
    blocks = np.empty((len(w), 0))
    parts = []
    for _, seg in w.groupby(["subject", "run", "segment_start_s"], sort=False):
        b = seg[base_cols].to_numpy()
        ctx = context_block(seg[ctx_cols].to_numpy(), lags_w, roll_w) if ctx_cols else np.empty((len(seg), 0))
        parts.append((seg.index.to_numpy(), np.hstack([b, ctx])))
    blocks = np.empty((len(w), parts[0][1].shape[1]))
    for idx, x in parts:
        blocks[idx] = x
    return blocks


CALIB_S = 300.0   # personal calibration: the wearer's first 5 minutes (no labels used)


def personal_normalize(w: pd.DataFrame, X: np.ndarray, calib_s: float = CALIB_S) -> np.ndarray:
    """Scale each feature by the wearer's own median/IQR from their first calib_s seconds.

    Unsupervised: only the wearer's movement is used, never their freeze labels. Live, this is
    a calibration walk at setup.
    """
    Xn = np.empty_like(X)
    for s, g in w.groupby("subject", sort=False):
        idx = g.index.to_numpy()
        first_run = g["run"].min()
        g0 = g[g["run"] == first_run]
        cal = g0.index.to_numpy()[(g0["t_end_s"] - g0["t_end_s"].min()).to_numpy() <= calib_s]
        med = np.median(X[cal], axis=0)
        iqr = np.subtract(*np.percentile(X[cal], [75, 25], axis=0))
        Xn[idx] = (X[idx] - med) / np.where(iqr > 1e-6, iqr, 1.0)
    return Xn


def loso_probs(w: pd.DataFrame, X: np.ndarray, clf_kw: dict | None = None) -> np.ndarray:
    y = w["freeze"].to_numpy()
    subj = w["subject"].to_numpy()
    p = np.zeros(len(w))
    for s in np.unique(subj):
        tr, te = subj != s, subj == s
        if clf_kw and clf_kw.get("lr"):
            from sklearn.linear_model import LogisticRegression
            from sklearn.pipeline import make_pipeline
            from sklearn.preprocessing import StandardScaler
            clf = make_pipeline(StandardScaler(), LogisticRegression(C=clf_kw.get("C", 1.0), class_weight="balanced", max_iter=2000))
        else:
            clf = make_classifier()
            if clf_kw:
                clf.set_params(**clf_kw)
        p[te] = clf.fit(X[tr], y[tr]).predict_proba(X[te])[:, 1]
    return p


def smooth_probs(w: pd.DataFrame, p: np.ndarray, k: int) -> np.ndarray:
    """Causal mean of the last k window probabilities, per segment."""
    if k <= 1:
        return p
    out = np.empty_like(p)
    for _, seg in w.groupby(["subject", "run", "segment_start_s"], sort=False):
        idx = seg.index.to_numpy()
        c = np.cumsum(np.concatenate([[0.0], p[idx]]))
        hi = np.arange(1, len(idx) + 1)
        lo = np.maximum(hi - k, 0)
        out[idx] = (c[hi] - c[lo]) / (hi - lo)
    return out


def score(w: pd.DataFrame, p: np.ndarray, start_windows: int) -> dict:
    c = sweep(w, p, np.quantile(p, np.linspace(0.70, 0.999, 60)), start_windows)
    r = {}
    for t in TARGETS:
        row = c.iloc[(c["false_beats_per_h"] - t).abs().argmin()]
        r[f"caught@{t}"] = row["caught"]
        r[f"caught>=3s@{t}"] = row["caught_>=3s"]
        r[f"delay@{t}"] = row["median_delay_s"]
        r[f"fb@{t}"] = row["false_beats_per_h"]
    return r


VARIANTS = {
    "A base 2s": dict(base=FEATURE_NAMES, ctx=[], lags=(), roll=0),
    "B base 2s + hist 1-2s (current)": dict(base=FEATURE_NAMES, ctx=KEY, lags=(1.0, 2.0), roll=0),
    "C 2s + 4s windows": dict(base=FEATURE_NAMES + LONG_FEATURE_NAMES, ctx=[], lags=(), roll=0),
    "D 2s + 4s + hist 1/2/4s + roll 4s": dict(base=FEATURE_NAMES + LONG_FEATURE_NAMES, ctx=KEY, lags=(1.0, 2.0, 4.0), roll=4.0),
    "E base 2s + personal norm": dict(base=FEATURE_NAMES, ctx=[], lags=(), roll=0, norm=True),
    "F base 2s, simple model": dict(base=FEATURE_NAMES, ctx=[], lags=(), roll=0,
                                    clf=dict(max_depth=3, max_leaf_nodes=8, min_samples_leaf=300, max_iter=150)),
    "G personal norm + simple model": dict(base=FEATURE_NAMES, ctx=[], lags=(), roll=0, norm=True,
                                           clf=dict(max_depth=3, max_leaf_nodes=8, min_samples_leaf=300, max_iter=150)),
    "I base 2s, simpler model": dict(base=FEATURE_NAMES, ctx=[], lags=(), roll=0,
                                     clf=dict(max_depth=2, max_leaf_nodes=4, min_samples_leaf=500, max_iter=100)),
    "J base 2s, logistic regression": dict(base=FEATURE_NAMES, ctx=[], lags=(), roll=0, clf=dict(lr=True, C=0.1)),
    "K 2s + 4s, simple model": dict(base=FEATURE_NAMES + LONG_FEATURE_NAMES, ctx=[], lags=(), roll=0,
                                    clf=dict(max_depth=3, max_leaf_nodes=8, min_samples_leaf=300, max_iter=150)),
    "H personal norm + 2s/4s + simple": dict(base=FEATURE_NAMES + LONG_FEATURE_NAMES, ctx=[], lags=(), roll=0, norm=True,
                                             clf=dict(max_depth=3, max_leaf_nodes=8, min_samples_leaf=300, max_iter=150)),
}


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--sensor", default="ankle")
    ap.add_argument("--only", nargs="*", help="variant letters to run, e.g. A D")
    a = ap.parse_args()
    w = load_windows(a.sensor).reset_index(drop=True)
    rows = []
    for name, v in VARIANTS.items():
        if a.only and name.split()[0] not in a.only:
            continue
        t0 = time.time()
        X = build_X(w, v["base"], v["ctx"], v["lags"], v["roll"])
        if v.get("norm"):
            X = personal_normalize(w, X)
        p = loso_probs(w, X, v.get("clf"))
        for k, sw in [(1, 2), (3, 1), (3, 2), (5, 1)]:
            r = score(w, smooth_probs(w, p, k), sw)
            rows.append({"variant": name, "n_feat": X.shape[1], "smooth_k": k, "start_w": sw, **r})
        print(f"[exp] {name}: {X.shape[1]} features, {time.time() - t0:.0f} s", flush=True)
    df = pd.DataFrame(rows)
    pd.set_option("display.width", 250)
    cols = ["variant", "n_feat", "smooth_k", "start_w", "caught@10", "caught>=3s@10", "delay@10", "fb@10",
            "caught@25", "caught>=3s@25", "delay@25", "fb@25"]
    print(f"\n== {a.sensor} ==")
    print(df[cols].round(3).to_string(index=False))
    tag = "_".join(a.only) if a.only else "all"
    df.to_csv(f"data/experiments_{a.sensor}_{tag}.csv", index=False)

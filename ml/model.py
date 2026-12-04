"""ML detector: gradient boosting on window features plus short history.

History (context) = the same features 1 s and 2 s earlier, and the change since
then, so the model can see "was walking, now trembling in place" (a freeze) vs
"was walking, now still" (a normal stop). Built per continuous segment offline,
and from a rolling buffer of feature rows live (same function).
"""

from __future__ import annotations

import numpy as np
import pandas as pd
from sklearn.ensemble import HistGradientBoostingClassifier
from sklearn.model_selection import GroupKFold

from ml.evaluate import best_threshold
from ml.features import FEATURE_NAMES, STEP_S

CONTEXT_S = (1.0, 2.0)   # look back this far
CONTEXT_LAGS = tuple(int(round(s / STEP_S)) for s in CONTEXT_S)   # in windows
CONTEXT_COLS = ["mag_fi", "mag_loco_pow", "mag_frz_pow", "mag_total_pow", "vert_loco_pow", "horiz_loco_pow", "mag_std"]


def context_names() -> list[str]:
    names = []
    for lag_s in CONTEXT_S:
        names += [f"{c}_lag{lag_s:g}s" for c in CONTEXT_COLS]
        names += [f"{c}_delta{lag_s:g}s" for c in CONTEXT_COLS]
    return names


MODEL_FEATURES = FEATURE_NAMES + context_names()


def add_context(F: np.ndarray) -> np.ndarray:
    """(M, len(FEATURE_NAMES)) consecutive windows of ONE segment -> (M, len(MODEL_FEATURES)).

    Live: pass the last max(CONTEXT_LAGS)+1 feature rows and take the last output row.
    The first windows of a segment use their own values as history (no peeking ahead).
    """
    idx = [FEATURE_NAMES.index(c) for c in CONTEXT_COLS]
    cur = F[:, idx]
    extra = []
    for lag in CONTEXT_LAGS:
        prev = np.vstack([np.repeat(cur[:1], min(lag, len(cur)), axis=0), cur[:-lag]]) if len(cur) > lag else np.repeat(cur[:1], len(cur), axis=0)
        extra += [prev, cur - prev]
    return np.hstack([F] + extra)


def model_matrix(w: pd.DataFrame) -> np.ndarray:
    """Feature matrix with context, built segment by segment (history never crosses a gap)."""
    out = np.empty((len(w), len(MODEL_FEATURES)))
    pos = {k: i for i, k in enumerate(w.index)}
    for _, seg in w.groupby(["subject", "run", "segment_start_s"], sort=False):
        rows = [pos[k] for k in seg.index]
        out[rows] = add_context(seg[FEATURE_NAMES].to_numpy())
    return out


def make_classifier() -> HistGradientBoostingClassifier:
    return HistGradientBoostingClassifier(
        max_iter=300, learning_rate=0.05, max_leaf_nodes=31, min_samples_leaf=40,
        l2_regularization=1.0, class_weight="balanced", random_state=0,
    )


# ---------- chosen model (2026-12-04, ml/experiments.py variant F) ----------
# Patient-independent generalisation is the bottleneck: more features / history / 4 s
# windows / personal normalisation all scored WORSE in LOSO; small regularised trees on
# the 21 basic 2 s features scored best (ankle: ~38% caught @ ~10 false beats/h, ~54% @ ~25/h).
FINAL_FEATURES = FEATURE_NAMES
FINAL_PARAMS = dict(max_depth=3, max_leaf_nodes=8, min_samples_leaf=300, max_iter=150)


def make_final_classifier() -> HistGradientBoostingClassifier:
    return make_classifier().set_params(**FINAL_PARAMS)


def identity_X(rows: np.ndarray) -> np.ndarray:
    """Live feature rows -> model input (the final model uses no history)."""
    return rows


def final_loso_probs(w: pd.DataFrame) -> np.ndarray:
    """Each window scored by the final model trained without its patient."""
    X = w[FINAL_FEATURES].to_numpy()
    y = w["freeze"].to_numpy()
    subj = w["subject"].to_numpy()
    p = np.zeros(len(w))
    for s in np.unique(subj):
        tr, te = subj != s, subj == s
        p[te] = make_final_classifier().fit(X[tr], y[tr]).predict_proba(X[te])[:, 1]
    return p


def fit_model(train: pd.DataFrame) -> tuple[HistGradientBoostingClassifier, float]:
    """Fit on train; pick the decision threshold from out-of-fold predictions (by patient)."""
    X = model_matrix(train)
    y = train["freeze"].to_numpy()
    groups = train["subject"].to_numpy()
    oof = np.zeros(len(y))
    n_groups = len(np.unique(groups))
    for tr, va in GroupKFold(n_splits=min(4, n_groups)).split(X, y, groups):
        clf = make_classifier().fit(X[tr], y[tr])
        oof[va] = clf.predict_proba(X[va])[:, 1]
    th = best_threshold(oof, y, grid=np.linspace(0.05, 0.95, 91))
    clf = make_classifier().fit(X, y)
    return clf, th


def model_detector(train: pd.DataFrame):
    clf, th = fit_model(train)

    def predict(w: pd.DataFrame) -> tuple[np.ndarray, np.ndarray]:
        p = clf.predict_proba(model_matrix(w))[:, 1]
        return (p >= th).astype(np.int8), p

    predict.params = {"threshold": th}  # type: ignore[attr-defined]
    return predict

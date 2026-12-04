"""Baseline detector: the freeze-index rule (Bächlin et al. 2010).

Freeze if the freeze index (3-8 Hz power / 0.5-3 Hz power, on |a|) is above a
threshold AND there is enough movement (so standing still is not a freeze).
Both thresholds are tuned on the training patients only.

This is the fallback detector (golden rule 2): simple, explainable, no training data needed live.
"""

from __future__ import annotations

import numpy as np
import pandas as pd

from ml.evaluate import best_threshold


def baseline_detector(train: pd.DataFrame):
    """Fit thresholds on train windows; return predict(windows) -> (decisions, scores)."""
    y = train["freeze"].to_numpy()
    power = train["mag_total_pow"].to_numpy()
    best = (-np.inf, 0.0, -1.0)  # (power_min, fi_threshold, f1)
    for pmin in np.quantile(power, [0.0, 0.05, 0.1, 0.2, 0.3, 0.4]):
        moving = power >= pmin
        fi = np.where(moving, train["mag_fi"].to_numpy(), -np.inf)
        th = best_threshold(fi, y, grid=np.quantile(train["mag_fi"], np.linspace(0.5, 0.995, 120)))
        d = fi >= th
        tp, fp, fn = (d & (y == 1)).sum(), (d & (y == 0)).sum(), (~d & (y == 1)).sum()
        f1 = 2 * tp / (2 * tp + fp + fn) if tp else 0.0
        if f1 > best[2]:
            best = (float(pmin), float(th), f1)
    pmin, th, _ = best

    def predict(w: pd.DataFrame) -> tuple[np.ndarray, np.ndarray]:
        score = np.where(w["mag_total_pow"].to_numpy() >= pmin, w["mag_fi"].to_numpy(), -np.inf)
        return (score >= th).astype(np.int8), score

    predict.params = {"power_min": pmin, "fi_threshold": th}  # type: ignore[attr-defined]
    return predict

"""Real-life test on the Twente patients: does the gyroscope help? Leave-one-patient-out.

    python -m ml.twente_exp

Metrics on held-out patients (windows, not continuous -> no false beats/h here):
  - ROC AUC
  - freeze windows caught when only 1% / 3% of non-freeze windows are flagged
  - false flags per activity (sitting / standing / walking) at the 1% operating point
"""

from __future__ import annotations

import numpy as np
import pandas as pd
from sklearn.metrics import roc_auc_score

from ml.features import BP_FEATURE_NAMES, GYRO_FEATURE_NAMES
from ml.model import make_final_classifier
from ml.twente import load_twente_windows


def loso(t: pd.DataFrame, cols: list[str]) -> np.ndarray:
    X, y, s = t[cols].to_numpy(), t["freeze"].to_numpy(), t["subject"].to_numpy()
    out = np.zeros(len(t))
    for p in np.unique(s):
        clf = make_final_classifier().fit(X[s != p], y[s != p])
        out[s == p] = clf.predict_proba(X[s == p])[:, 1]
    return out


def summarize(name: str, t: pd.DataFrame, p: np.ndarray) -> dict:
    y = t["freeze"].to_numpy()
    r = {"features": name, "AUC": roc_auc_score(y, p)}
    for fpr in (0.01, 0.03):
        th = np.quantile(p[y == 0], 1 - fpr)
        r[f"caught @{fpr:.0%} false"] = (p[y == 1] >= th).mean()
        if fpr == 0.01:
            for act in ("Sitting", "Standing", "Walking"):
                m = (t["activity"] == act).to_numpy() & (y == 0)
                r[f"false {act}"] = (p[m] >= th).mean()
    per = [roc_auc_score(y[t.subject == s], p[t.subject == s]) for s in t.subject.unique()
           if 0 < y[t.subject == s].sum() < (t.subject == s).sum()]
    r["median patient AUC"] = float(np.median(per))
    return r


if __name__ == "__main__":
    t = load_twente_windows().reset_index(drop=True)
    t.to_parquet("data/twente_windows.parquet")
    print(f"{t.subject.nunique()} patients, {len(t):,} windows, {int(t.freeze.sum()):,} freeze")
    rows = [summarize("acc only", t, loso(t, BP_FEATURE_NAMES)),
            summarize("acc + gyro", t, loso(t, BP_FEATURE_NAMES + GYRO_FEATURE_NAMES)),
            summarize("gyro only", t, loso(t, GYRO_FEATURE_NAMES))]
    pd.set_option("display.width", 200)
    print(pd.DataFrame(rows).set_index("features").T.round(3).to_string())

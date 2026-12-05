"""Does adding the Twente patients help? Same gravity-free features, honest leave-one-patient-out.

    python -m ml.combo

For every patient P (Daphnet 1-10 and Twente 101+): train without P, score P.
  A  train on Daphnet only        (BP features)
  B  train on Daphnet + Twente    (BP features)
Reported:
  - Daphnet event metrics (freezes caught at ~10/~25 false beats/h, delay): continuous data.
  - Twente window metrics: ROC AUC, and the share of windows flagged as freeze per activity
    (sitting / standing / walking = the "traffic light" false alarms) at the threshold that gives
    ~25 false beats/h on Daphnet.
Synthetic/augmented data: none (all windows are original recordings).
"""

from __future__ import annotations

import numpy as np
import pandas as pd
from sklearn.metrics import roc_auc_score

from ml.dataset import load_windows
from ml.evaluate import sweep
from ml.features import BP_FEATURE_NAMES
from ml.model import make_final_classifier


def loso(train_pool: pd.DataFrame, test: pd.DataFrame) -> np.ndarray:
    """Score each test window with a model trained on train_pool minus that window's patient."""
    X, y, s = train_pool[BP_FEATURE_NAMES].to_numpy(), train_pool["freeze"].to_numpy(), train_pool["subject"].to_numpy()
    out = np.zeros(len(test))
    for p in np.unique(test["subject"]):
        m = test["subject"].to_numpy() == p
        clf = make_final_classifier().fit(X[s != p], y[s != p])
        out[m] = clf.predict_proba(test.loc[m, BP_FEATURE_NAMES].to_numpy())[:, 1]
    return out


def report(name: str, d: pd.DataFrame, pd_: np.ndarray, t: pd.DataFrame, pt: np.ndarray) -> dict:
    c = sweep(d, pd_, np.quantile(pd_, np.linspace(0.70, 0.999, 80)))
    r = {"variant": name}
    for b in (10, 25):
        row = c.iloc[(c["false_beats_per_h"] - b).abs().argmin()]
        r[f"D caught@{b}"] = row["caught"]
        r[f"D >=3s@{b}"] = row["caught_>=3s"]
        r[f"D delay@{b}"] = row["median_delay_s"]
        if b == 25:
            th = row["threshold"]
    r["T AUC"] = roc_auc_score(t["freeze"], pt)
    flag = pt >= th
    r["T freeze flagged"] = flag[t["freeze"].to_numpy() == 1].mean()
    for act in ("Sitting", "Standing", "Walking"):
        m = (t["activity"] == act).to_numpy() & (t["freeze"].to_numpy() == 0)
        r[f"T false {act}"] = flag[m].mean()
    return r


if __name__ == "__main__":
    d = load_windows("ankle").reset_index(drop=True)
    d = d.assign(source="daphnet")
    t = pd.read_parquet("data/twente_windows.parquet").reset_index(drop=True)
    print(f"Daphnet: {d['subject'].nunique()} patients, Twente: {t['subject'].nunique()} patients")
    both = pd.concat([d[["subject", "freeze"] + BP_FEATURE_NAMES], t[["subject", "freeze"] + BP_FEATURE_NAMES]], ignore_index=True)

    rows = []
    print("[combo] A: Daphnet only ...", flush=True)
    rows.append(report("A Daphnet only", d, loso(d, d), t, loso(d, t)))
    print("[combo] B: Daphnet + Twente ...", flush=True)
    rows.append(report("B Daphnet + Twente", d, loso(both, d), t, loso(both, t)))
    r = pd.DataFrame(rows).set_index("variant").T
    pd.set_option("display.width", 200)
    print(r.round(3).to_string())

"""Train the final model on ALL patients and export it for the live server.

    python -m ml.train --sensor ankle

Writes models/fog_<sensor>.joblib, which ml/live.py loads automatically. The decision
threshold is taken from the honest LOSO operating curve (each window scored by a model
that never saw its patient) at the chosen false-beat budget, default ~25 per hour.
"""

from __future__ import annotations

import argparse
from pathlib import Path

import joblib
import numpy as np
import pandas as pd

from ml.dataset import load_windows
from ml.evaluate import sweep
from ml.model import FINAL_FEATURES, FINAL_PARAMS, identity_X, make_final_classifier
from ml.sweep import oof_scores

MODELS = Path(__file__).resolve().parent.parent / "models"
BUDGETS = (10, 25, 50)   # false beats per hour


def _with_extra(X, y, extra_X, weight):
    """Training arrays with the team's 'not a freeze' windows appended (sample-weighted)."""
    if extra_X is None:
        return X, y, None
    return (np.vstack([X, extra_X]), np.concatenate([y, np.zeros(len(extra_X))]),
            np.concatenate([np.ones(len(X)), np.full(len(extra_X), weight)]))


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--sensor", default="ankle")
    ap.add_argument("--budget", type=int, default=25, choices=BUDGETS, help="false beats per hour for the default threshold")
    ap.add_argument("--team-sessions", nargs="*", default=[],
                    help="team everyday-movement sessions (ml.record_session names) added as 'not a freeze'")
    ap.add_argument("--team-weight", type=float, default=5.0)
    a = ap.parse_args()

    extra_X = None
    if a.team_sessions:
        from ml.live_sessions import load_raw, session_samples, sessions, training_windows
        raw = load_raw()
        parts = [training_windows(session_samples(raw, s), subject=900 + i)
                 for i, s in enumerate(sessions()) if s["session"] in a.team_sessions]
        extra = pd.concat(parts, ignore_index=True)
        extra_X = extra[FINAL_FEATURES].to_numpy()
        print(f"[train] + {len(extra_X)} team 'not a freeze' windows from sessions {a.team_sessions} (weight {a.team_weight})")

    if extra_X is None:
        w, oof = oof_scores(a.sensor, "model")
    else:   # LOSO over patients; team windows are always in training (they are never patients)
        w = load_windows(a.sensor).reset_index(drop=True)
        Xw, yw, sw_ = w[FINAL_FEATURES].to_numpy(), w["freeze"].to_numpy(), w["subject"].to_numpy()
        oof = np.zeros(len(w))
        for p in np.unique(sw_):
            tr = sw_ != p
            clf = make_final_classifier().fit(*_with_extra(Xw[tr], yw[tr], extra_X, a.team_weight))
            oof[sw_ == p] = clf.predict_proba(Xw[sw_ == p])[:, 1]
    curve = sweep(w, oof, np.linspace(0.30, 0.995, 140))
    thresholds, points = {}, {}
    for b in BUDGETS:
        r = curve.iloc[(curve["false_beats_per_h"] - b).abs().argmin()]
        thresholds[b] = float(r["threshold"])
        points[b] = {k: float(r[k]) for k in ("false_beats_per_h", "caught", "caught_>=3s", "median_delay_s")}
        print(f"[train] budget ~{b}/h: threshold {r['threshold']:.3f} -> caught {r['caught']:.0%} "
              f"(>=3 s {r['caught_>=3s']:.0%}), delay {r['median_delay_s']:.2f} s, {r['false_beats_per_h']:.1f} false beats/h")

    X = w[FINAL_FEATURES].to_numpy()
    y = w["freeze"].to_numpy()
    clf = make_final_classifier().fit(*_with_extra(X, y, extra_X, a.team_weight))
    # Replay honesty (golden rule 3): one model per patient trained WITHOUT that patient,
    # so replaying patient S is always scored by a model that never saw S.
    subj = w["subject"].to_numpy()
    held_out = {int(s): make_final_classifier().fit(*_with_extra(X[subj != s], y[subj != s], extra_X, a.team_weight))
                for s in np.unique(subj)}
    MODELS.mkdir(exist_ok=True)
    path = MODELS / f"fog_{a.sensor}.joblib"
    joblib.dump({
        "sensor": a.sensor,
        "classifier": clf,
        "held_out_classifiers": held_out,
        "features": FINAL_FEATURES,
        "params": FINAL_PARAMS,
        "make_X": identity_X,
        "history_rows": 1,
        "threshold": thresholds[a.budget],
        "thresholds_by_budget": thresholds,
        "loso_operating_points": points,
        "note": "Gradient boosting (small trees) on 21 basic 2 s features, trained on all 10 Daphnet patients "
                "(board-degraded). Thresholds from LOSO out-of-patient scores.",
        "team_sessions": a.team_sessions, "team_weight": a.team_weight if a.team_sessions else 0,
    }, path)
    print(f"[train] wrote {path} (default threshold for ~{a.budget} false beats/h)")


if __name__ == "__main__":
    main()

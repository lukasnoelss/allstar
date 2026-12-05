"""Turn Daphnet recordings into labelled feature windows.

By default each recording first goes through what the board does to a signal:
resampled to ~50 Hz (the board's real rate) and clipped to ±2 g, then back to
64 Hz by the same ml/features.py functions the live server uses.

    python -m ml.dataset            # builds and caches data/windows_<sensor>.parquet
"""

from __future__ import annotations

import argparse
from pathlib import Path

import numpy as np
import pandas as pd

from ml.data import FS, load_daphnet
from ml.features import (BP_FEATURE_NAMES, FEATURE_NAMES, LONG_FEATURE_NAMES, STEP, WIN, bandpass,
                         bp_features_from_windows, features_from_xyz, long_features_aligned,
                         resample_uniform, windows_of)

CACHE_DIR = Path(__file__).resolve().parent.parent / "data"
BOARD_HZ = 50.0          # measured live rate (PLAN.md, Phase 1)
FREEZE_FRACTION = 0.5    # a window is "freeze" if >= 50% of its samples are


def segments(df: pd.DataFrame):
    """Yield (subject, run, segment DataFrame), split wherever time jumps (label-0 gaps)."""
    for (subj, run), r in df.groupby(["subject", "run"], sort=True):
        t = r["t_s"].to_numpy()
        seg_id = np.cumsum(np.diff(t, prepend=t[0]) > 0.5)
        for _, seg in r.groupby(seg_id):
            if len(seg) >= WIN:
                yield int(subj), int(run), seg


def simulate_board(t_s: np.ndarray, xyz: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Daphnet 64 Hz -> board-like ~50 Hz -> back to uniform 64 Hz (as the live server does)."""
    t50 = np.arange(t_s[0], t_s[-1], 1.0 / BOARD_HZ)
    xyz50 = np.column_stack([np.interp(t50, t_s, xyz[:, k]) for k in range(3)])
    return resample_uniform(t50, xyz50, fs=FS)


def make_windows(df: pd.DataFrame, sensor: str = "trunk", board_like: bool = True) -> pd.DataFrame:
    """One row per 2 s window: meta columns + FEATURE_NAMES + label `freeze`."""
    cols = [f"{sensor}_fwd", f"{sensor}_vert", f"{sensor}_lat"]
    out = []
    for subj, run, seg in segments(df):
        t = seg["t_s"].to_numpy()
        xyz = seg[cols].to_numpy()
        lab = seg["freeze"].to_numpy().astype(float)
        if board_like:
            t_u, xyz_u = simulate_board(t, xyz)
        else:
            t_u, xyz_u = resample_uniform(t, xyz, fs=FS)
        lab_u = np.interp(t_u, t, lab)
        X = features_from_xyz(xyz_u)
        if len(X) == 0:
            continue
        ends = np.arange(len(X)) * STEP + WIN - 1            # index of each window's last sample
        frac = np.array([lab_u[e - WIN + 1:e + 1].mean() for e in ends])
        XL = long_features_aligned(xyz_u, len(X))
        XB = bp_features_from_windows(windows_of(bandpass(xyz_u))[:len(X)])   # gravity-free (Twente-compatible)
        w = pd.DataFrame(np.hstack([X, XL, XB]), columns=FEATURE_NAMES + LONG_FEATURE_NAMES + BP_FEATURE_NAMES)
        w.insert(0, "subject", subj)
        w.insert(1, "run", run)
        w.insert(2, "segment_start_s", float(t[0]))
        w.insert(3, "t_end_s", t_u[ends])
        w["freeze_frac"] = frac
        w["freeze_now"] = (lab_u[ends] > 0.5).astype(np.int8)   # label at the window's last sample
        w["freeze"] = (frac >= FREEZE_FRACTION).astype(np.int8)
        out.append(w)
    return pd.concat(out, ignore_index=True)


def load_windows(sensor: str = "trunk", board_like: bool = True, rebuild: bool = False) -> pd.DataFrame:
    """Cached make_windows (building takes ~a minute)."""
    path = CACHE_DIR / f"windows_v3_{sensor}{'_board' if board_like else ''}.parquet"
    if path.exists() and not rebuild:
        return pd.read_parquet(path)
    print(f"[dataset] building windows for {sensor} (board_like={board_like}) ...")
    w = make_windows(load_daphnet(), sensor, board_like)
    try:
        w.to_parquet(path)
        print(f"[dataset] cached {len(w):,} windows -> {path}")
    except ImportError:
        print("[dataset] (pyarrow not installed: not cached)")
    return w


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--sensor", default="trunk", choices=["trunk", "ankle", "thigh"])
    ap.add_argument("--rebuild", action="store_true")
    a = ap.parse_args()
    w = load_windows(a.sensor, rebuild=a.rebuild)
    print(w.groupby("subject")["freeze"].agg(["count", "mean"]).rename(columns={"count": "windows", "mean": "freeze_share"}).round(3).to_string())
    print(f"\n{len(w):,} windows, {len(FEATURE_NAMES)} features, freeze share {w['freeze'].mean():.3f}")

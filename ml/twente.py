"""Twente ankle FoG dataset (4TU.ResearchData, CC0) as feature windows.

Delgado-Terán, J.D. (2025). Ankle Sensor Data from Parkinson's Disease Patients in Semi-Free
Living Conditions for Freezing of Gait Detection. 4TU.ResearchData.
doi:10.4121/40e06061-f441-43b5-9235-006829206509.v1  (licence CC0)

21 patients, right ankle, Movisens Move 4, 60 Hz, pre-cut 2 s windows (120 samples), acc band-
passed 0.3-15 Hz in m/s^2 (gravity removed), gyro in deg/s, video-annotated FoG (Gilat 2019).
Files: data/twente/PD0XX_AllActivities_FOG.npz with xTensor (N,120,6), yTensor (N,), Metadata.
Each file is one person; all windows are original recordings (checked 2026-12-05).
Loaded with allow_pickle=False (data only).

Only training and window-level tests use this set: windows are not continuous, so the event
metrics (freezes caught, false beats/h) still come from Daphnet.
"""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pandas as pd

from ml.features import (BP_FEATURE_NAMES, FS, G, GYRO_FEATURE_NAMES, WIN, bp_features_from_windows,
                         gyro_features_from_windows)

DIR = Path(__file__).resolve().parent.parent / "data" / "twente"
TWENTE_FS = 60.0


def _resample_windows(x: np.ndarray, n_out: int = WIN) -> np.ndarray:
    """(M, 120, 3) at 60 Hz -> (M, 128, 3) at 64 Hz (linear interpolation, same 2 s span)."""
    t_in = np.arange(x.shape[1]) / TWENTE_FS
    t_out = np.arange(n_out) / FS
    t_out = t_out * (t_in[-1] / t_out[-1])
    out = np.empty((x.shape[0], n_out, x.shape[2]))
    for k in range(x.shape[2]):
        out[:, :, k] = np.array([np.interp(t_out, t_in, row) for row in x[:, :, k]])
    return out


def load_twente_windows(files: list[Path] | None = None) -> pd.DataFrame:
    """One row per window: patient id (100 + file number), activity, fog type, BP features, label."""
    files = files or sorted(DIR.glob("PD0*_AllActivities_FOG.npz"))
    rows = []
    for f in files:
        z = np.load(f, allow_pickle=False)
        X, y, meta = z["xTensor"], z["yTensor"], z["Metadata"]
        acc_g = _resample_windows(X[:, :, :3] / G)
        gyro = _resample_windows(X[:, :, 3:6])
        F = np.hstack([bp_features_from_windows(acc_g), gyro_features_from_windows(gyro)])
        parts = [m.split(" | ") for m in meta]
        df = pd.DataFrame(F, columns=BP_FEATURE_NAMES + GYRO_FEATURE_NAMES)
        df.insert(0, "subject", 100 + int(f.name[2:5]))        # 101..121: never collides with Daphnet 1..10
        df.insert(1, "activity", [p[2].split("(")[0] for p in parts])
        df["freeze"] = y.astype(np.int8)
        df["source"] = "twente"
        rows.append(df)
        print(f"[twente] {f.name}: {len(df)} windows, {int(y.sum())} freeze")
    return pd.concat(rows, ignore_index=True)

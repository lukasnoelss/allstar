"""Load the Daphnet freezing-of-gait dataset into one tidy DataFrame.

Daphnet (UCI id 245): 10 Parkinson's patients, 3 accelerometers (ankle, thigh,
trunk/hip) at 64 Hz, in mg. Labels: 0 = not part of the experiment (dropped here),
1 = no freeze, 2 = freeze. Patients 4 and 10 never froze.

Download once (data/ is gitignored):
    mkdir -p data/daphnet && cd data/daphnet
    curl -L -o daphnet.zip "https://archive.ics.uci.edu/static/public/245/daphnet+freezing+of+gait.zip"
    unzip daphnet.zip

Run `python -m ml.data` for a per-patient summary.

Citation (required by the dataset licence): Bächlin et al., "Wearable Assistant for
Parkinson's Disease Patients With the Freezing of Gait Symptom", IEEE TITB 14(2), 2010.
"""

from __future__ import annotations

import re
from pathlib import Path

import numpy as np
import pandas as pd

DATA_DIR = Path(__file__).resolve().parent.parent / "data" / "daphnet" / "dataset_fog_release" / "dataset"
FS = 64  # Hz
SENSORS = ("ankle", "thigh", "trunk")
# Axis order in the files: horizontal forward, vertical, horizontal lateral
AXES = ("fwd", "vert", "lat")
COLUMNS = ["t_ms"] + [f"{s}_{a}" for s in SENSORS for a in AXES] + ["annotation"]


def load_daphnet(data_dir: Path = DATA_DIR) -> pd.DataFrame:
    """All runs of all patients, label-0 rows dropped, acceleration in g.

    Columns: subject (int), run (int), t_s (seconds within the run),
    ankle_fwd/vert/lat, thigh_..., trunk_... (g), freeze (0/1).
    """
    files = sorted(data_dir.glob("S*R*.txt"))
    if not files:
        raise FileNotFoundError(f"No Daphnet files in {data_dir}. See the download steps in ml/data.py.")
    parts = []
    for f in files:
        m = re.fullmatch(r"S(\d+)R(\d+)\.txt", f.name)
        if m is None:
            continue
        arr = np.loadtxt(f)
        df = pd.DataFrame(arr, columns=COLUMNS)
        df = df[df["annotation"] != 0]
        df.insert(0, "subject", int(m.group(1)))
        df.insert(1, "run", int(m.group(2)))
        df["t_s"] = df["t_ms"] / 1000.0
        for c in COLUMNS[1:-1]:
            df[c] = df[c] / 1000.0  # mg -> g
        df["freeze"] = (df["annotation"] == 2).astype(np.int8)
        parts.append(df.drop(columns=["t_ms", "annotation"]))
    out = pd.concat(parts, ignore_index=True)
    return out[["subject", "run", "t_s", *COLUMNS[1:-1], "freeze"]]


def freeze_episodes(freeze: np.ndarray, t_s: np.ndarray) -> list[tuple[float, float]]:
    """(start_s, end_s) of each contiguous freeze run in one recording."""
    f = np.asarray(freeze, dtype=np.int8)
    edges = np.diff(np.concatenate([[0], f, [0]]))
    starts = np.flatnonzero(edges == 1)
    ends = np.flatnonzero(edges == -1) - 1
    return [(float(t_s[s]), float(t_s[e])) for s, e in zip(starts, ends)]


def summary(df: pd.DataFrame) -> pd.DataFrame:
    """Per patient: minutes recorded, % freezing, number and length of freeze episodes."""
    rows = []
    for subj, g in df.groupby("subject"):
        eps = []
        for _, r in g.groupby("run"):
            # Split on time gaps (label-0 rows were removed inside runs)
            seg_id = np.cumsum(np.diff(r["t_s"].to_numpy(), prepend=r["t_s"].iloc[0]) > 0.5)
            for _, seg in r.groupby(seg_id):
                eps += freeze_episodes(seg["freeze"].to_numpy(), seg["t_s"].to_numpy())
        durs = [e - s for s, e in eps]
        trunk_mag = np.sqrt(g["trunk_fwd"] ** 2 + g["trunk_vert"] ** 2 + g["trunk_lat"] ** 2)
        rows.append({
            "subject": subj,
            "minutes": len(g) / FS / 60,
            "freeze_%": 100 * g["freeze"].mean(),
            "episodes": len(eps),
            "median_episode_s": float(np.median(durs)) if durs else 0.0,
            "max_episode_s": float(np.max(durs)) if durs else 0.0,
            "trunk_|a|>2g_%": 100 * float((trunk_mag > 2.0).mean()),
        })
    return pd.DataFrame(rows).set_index("subject")


if __name__ == "__main__":
    print(f"Loading Daphnet from {DATA_DIR} ...")
    df = load_daphnet()
    print(f"{len(df):,} samples ({len(df) / FS / 3600:.2f} h) from {df['subject'].nunique()} patients\n")
    s = summary(df)
    pd.set_option("display.float_format", lambda v: f"{v:.1f}")
    print(s)
    print(f"\nTotal freeze episodes: {s['episodes'].sum()}, overall freeze share {100 * df['freeze'].mean():.1f}%")

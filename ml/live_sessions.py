"""Team everyday-movement sessions (not patients): false beats per activity, and training windows.

    python -m ml.live_sessions                 # false beats per activity for every session

A session = data/live_tests/session_<name>_<time>.json (step times, from ml.record_session)
+ the raw board batches recorded by the server (data/live_tests/raw_*.jsonl, STEPBEAT_RECORD_DIR).
Nobody froze: every beat here is a false beat. These recordings are healthy team members,
never patient data; they may be added to training as "not a freeze" and are reported separately.
"""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pandas as pd

from ml.features import FEATURE_NAMES, STEP, WIN, features_from_xyz, resample_uniform
from ml.live import LiveDetector

DIR = Path(__file__).resolve().parent.parent / "data" / "live_tests"


def load_raw() -> pd.DataFrame:
    """All recorded live batches: wall-clock time per sample + acceleration (g)."""
    rows = []
    for f in sorted(DIR.glob("raw_*.jsonl")):
        for line in f.read_text().splitlines():
            b = json.loads(line)
            n = len(b["t"])
            # wall time of each sample: batch arrival minus its offset from the batch's last sample
            t_last = b["t"][-1]
            for t, x, y, z in zip(b["t"], b["ax"], b["ay"], b["az"]):
                rows.append((b["wall"] - (t_last - t) / 1000.0, t / 1000.0, x, y, z))
    return pd.DataFrame(rows, columns=["wall", "t_s", "ax", "ay", "az"]).drop_duplicates("t_s")


def sessions() -> list[dict]:
    return [json.loads(f.read_text()) | {"file": f.name} for f in sorted(DIR.glob("session_*.json"))]


def session_samples(raw: pd.DataFrame, s: dict) -> pd.DataFrame:
    """Samples of one session, labelled with the activity step they fall in."""
    out = []
    for st in s["steps"]:
        m = (raw["wall"] >= st["start"]) & (raw["wall"] < st["end"])
        out.append(raw[m].assign(activity=st["activity"]))
    return pd.concat(out, ignore_index=True)


def false_beats(samples: pd.DataFrame, budget: int | None = None) -> pd.DataFrame:
    """Replay the samples through a fresh LiveDetector; count beat starts per activity."""
    det = LiveDetector(budget=budget)
    rows = []
    for act, g in samples.groupby("activity", sort=False):
        det.reset()
        starts, n_dec, beat_s = 0, 0, 0.0
        t = g["t_s"].to_numpy() * 1000
        for i in range(0, len(g), 5):
            sl = slice(i, i + 5)
            for d in det.add_batch(t[sl], g["ax"].to_numpy()[sl], g["ay"].to_numpy()[sl], g["az"].to_numpy()[sl]):
                n_dec += 1
                starts += d["cue_changed"] and d["cue"]
                beat_s += 0.25 * d["cue"]
        minutes = (g["t_s"].max() - g["t_s"].min()) / 60
        rows.append({"activity": act, "minutes": round(minutes, 2), "false_beats": starts,
                     "beat_seconds": beat_s, "per_hour": starts / minutes * 60 if minutes else np.nan})
    return pd.DataFrame(rows)


def training_windows(samples: pd.DataFrame, subject: int) -> pd.DataFrame:
    """Feature windows (same functions as live/training) labelled freeze=0, one subject id per session."""
    parts = []
    for act, g in samples.groupby("activity", sort=False):
        if len(g) < 60:
            continue
        _, u = resample_uniform(g["t_s"].to_numpy(), g[["ax", "ay", "az"]].to_numpy())
        F = features_from_xyz(u)
        if len(F):
            parts.append(pd.DataFrame(F, columns=FEATURE_NAMES).assign(subject=subject, activity=act, freeze=0))
    return pd.concat(parts, ignore_index=True)


if __name__ == "__main__":
    raw = load_raw()
    for s in sessions():
        smp = session_samples(raw, s)
        print(f"\n== session {s['session']} ({s['file']}): {len(smp)} samples ==")
        for budget in (25, 10):
            fb = false_beats(smp, budget)
            tot_min = fb["minutes"].sum()
            print(f"-- threshold for ~{budget} false beats/h (patients): {fb['false_beats'].sum()} false beats "
                  f"in {tot_min:.1f} min = {fb['false_beats'].sum() / tot_min * 60:.0f}/h")
            print(fb.round(1).to_string(index=False))

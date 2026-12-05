"""Honest evaluation: leave-one-patient-out (LOSO) on Daphnet.

For every patient P: fit on the other patients (including picking thresholds),
predict P, never look at P's labels. Then measure what a wearer would feel:

  - window sensitivity / specificity / F1 (raw detector, per 2 s window)
  - after the live smoothing (beat starts after START_WINDOWS positive windows in
    a row, stops after STOP_S of negatives, same as the server):
      * freezes caught: share of freeze episodes during which the beat came on
      * delay: seconds from freeze onset to beat on (median over caught episodes)
      * false beats per hour: beat starts with no freeze within GRACE_S

    python -m ml.evaluate --sensor trunk           # baseline vs model -> docs/results.md
"""

from __future__ import annotations

import argparse
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import pandas as pd

from ml.features import STEP_S

START_WINDOWS = 2        # consecutive positive windows to start the beat
STOP_S = 2.0             # seconds of negatives to stop it
GRACE_S = 2.0            # a beat starting up to 2 s before a freeze counts as early, not false
MIN_EPISODE_S = 1.0      # shorter labelled freezes are ignored in episode stats
LONG_EPISODE_S = 3.0     # "freezes long enough to help": reported separately

RESULTS = Path(__file__).resolve().parent.parent / "docs" / "results.md"

# A detector = fit(train_windows) -> predict(test_windows) -> 0/1 per window (+ score)
Fitted = Callable[[pd.DataFrame], tuple[np.ndarray, np.ndarray]]
Detector = Callable[[pd.DataFrame], Fitted]


def smooth(decisions: np.ndarray, start_windows: int = START_WINDOWS, stop_s: float = STOP_S,
           keep: np.ndarray | None = None, allow_start: np.ndarray | None = None) -> np.ndarray:
    """Live cue logic on one continuous segment: 1 while the beat is playing.

    Starts after `start_windows` positive windows in a row. Hysteresis: once on, a window
    counts as "still freezing" if `keep` is true (score >= a LOWER keep threshold), so the
    beat doesn't drop out while the score wobbles around the start threshold. Stops after
    `stop_s` of windows that are not kept. keep=None -> keep = decisions (no hysteresis).
    """
    stop_windows = int(round(stop_s / STEP_S))
    keep = decisions if keep is None else keep
    cue = np.zeros(len(decisions), dtype=np.int8)
    on, run_pos, run_neg = False, 0, 0
    for i in range(len(decisions)):
        run_pos = run_pos + 1 if decisions[i] else 0
        if on:
            run_neg = 0 if keep[i] else run_neg + 1
            if run_neg >= stop_windows:
                on, run_neg = False, 0
        elif run_pos >= start_windows and (allow_start is None or allow_start[i]):
            on, run_neg = True, 0
        cue[i] = on
    return cue


def _runs(x: np.ndarray) -> list[tuple[int, int]]:
    """(start, end_inclusive) index pairs of runs of 1s."""
    e = np.diff(np.concatenate([[0], x.astype(np.int8), [0]]))
    return list(zip(np.flatnonzero(e == 1), np.flatnonzero(e == -1) - 1))


@dataclass
class EventStats:
    episodes: int = 0
    caught: int = 0              # a beat STARTED for this freeze (from GRACE_S before onset to its end)
    long_episodes: int = 0
    long_caught: int = 0
    already_on: int = 0          # beat was already playing (from an earlier alarm): not counted as caught
    delays: list | None = None
    false_beats: int = 0         # beat starts with no freeze in [start, start + GRACE_S]
    nonfreeze_hours: float = 0.0
    beat_nonfreeze_hours: float = 0.0   # beat playing while not freezing
    dropouts: int = 0            # freeze episodes during which the beat stopped and restarted

    def __post_init__(self) -> None:
        self.delays = [] if self.delays is None else self.delays

    def add(self, o: "EventStats") -> None:
        for k in ("episodes", "caught", "long_episodes", "long_caught", "already_on", "false_beats",
                  "nonfreeze_hours", "beat_nonfreeze_hours", "dropouts"):
            setattr(self, k, getattr(self, k) + getattr(o, k))
        self.delays += o.delays


def event_stats(w: pd.DataFrame, decisions: np.ndarray, start_windows: int = START_WINDOWS,
                keep: np.ndarray | None = None, allow_start: np.ndarray | None = None) -> EventStats:
    """Episode-level stats for windows w (any patients) given raw 0/1 decisions (+ optional keep / start gate)."""
    s = EventStats()
    w = w.assign(_d=decisions, _k=decisions if keep is None else keep,
                 _a=np.ones(len(w), dtype=bool) if allow_start is None else allow_start)
    for _, seg in w.groupby(["subject", "run", "segment_start_s"], sort=False):
        t = seg["t_end_s"].to_numpy()
        truth = seg["freeze_now"].to_numpy()
        cue = smooth(seg["_d"].to_numpy(), start_windows=start_windows, keep=seg["_k"].to_numpy(),
                     allow_start=seg["_a"].to_numpy())
        s.dropouts += sum(1 for a, b in _runs(truth) for x, y in [(a, b)]
                          if len(_runs(cue[x:y + 1])) > 1) if len(cue) else 0
        s.nonfreeze_hours += (1 - truth).sum() * STEP_S / 3600
        s.beat_nonfreeze_hours += ((1 - truth) & cue).sum() * STEP_S / 3600
        starts = np.array([a for a, _ in _runs(cue)], dtype=int)
        eps = [(a, b) for a, b in _runs(truth) if (t[b] - t[a] + STEP_S) >= MIN_EPISODE_S]
        for a, b in eps:
            dur = t[b] - t[a] + STEP_S
            long_ = dur >= LONG_EPISODE_S
            s.episodes += 1
            s.long_episodes += long_
            st = starts[(t[starts] >= t[a] - GRACE_S) & (starts <= b)] if len(starts) else starts
            if len(st):
                s.caught += 1
                s.long_caught += long_
                s.delays.append(max(0.0, float(t[st[0]] - t[a])))
            elif cue[a]:
                s.already_on += 1
        for a in starts:
            near = (t >= t[a]) & (t <= t[a] + GRACE_S)
            if not truth[near].any():
                s.false_beats += 1
    return s


def sweep(w: pd.DataFrame, scores: np.ndarray, thresholds: np.ndarray, start_windows: int = START_WINDOWS) -> pd.DataFrame:
    """Operating curve: for each threshold, freezes caught vs false beats per hour."""
    rows = []
    for th in thresholds:
        e = event_stats(w, (scores >= th).astype(np.int8), start_windows)
        rows.append({
            "threshold": th,
            "caught": e.caught / max(e.episodes, 1),
            "caught_>=3s": e.long_caught / max(e.long_episodes, 1),
            "median_delay_s": float(np.median(e.delays)) if e.delays else np.nan,
            "false_beats_per_h": e.false_beats / max(e.nonfreeze_hours, 1e-9),
            "beat_while_walking_%": 100 * e.beat_nonfreeze_hours / max(e.nonfreeze_hours, 1e-9),
        })
    return pd.DataFrame(rows)


def loso(windows: pd.DataFrame, detector: Detector, name: str, verbose: bool = True) -> tuple[pd.DataFrame, pd.Series]:
    """Run LOSO. Returns per-patient table and the pooled row (with .oof_scores: each window scored by a
    detector that never saw its patient)."""
    rows = []
    pooled = EventStats()
    tp = fp = tn = fn = 0
    windows = windows.reset_index(drop=True)
    oof_scores = np.full(len(windows), np.nan)
    for p in sorted(windows["subject"].unique()):
        train = windows[windows["subject"] != p]
        test = windows[windows["subject"] == p]
        predict = detector(train)
        dec, _score = predict(test)
        y = test["freeze"].to_numpy()
        ptp, pfp = int(((dec == 1) & (y == 1)).sum()), int(((dec == 1) & (y == 0)).sum())
        ptn, pfn = int(((dec == 0) & (y == 0)).sum()), int(((dec == 0) & (y == 1)).sum())
        tp, fp, tn, fn = tp + ptp, fp + pfp, tn + ptn, fn + pfn
        ev = event_stats(test, dec)
        pooled.add(ev)
        oof_scores[test.index.to_numpy()] = _score
        rows.append({
            "patient": p,
            "sens": ptp / (ptp + pfn) if ptp + pfn else np.nan,
            "spec": ptn / (ptn + pfp) if ptn + pfp else np.nan,
            "episodes": ev.episodes,
            "caught": ev.caught,
            "long_caught": f"{ev.long_caught}/{ev.long_episodes}",
            "median_delay_s": float(np.median(ev.delays)) if ev.delays else np.nan,
            "false_beats_per_h": ev.false_beats / ev.nonfreeze_hours if ev.nonfreeze_hours else np.nan,
        })
        if verbose:
            r = rows[-1]
            print(f"  [{name}] patient {p:2d}: sens {r['sens']:.2f} spec {r['spec']:.2f} | "
                  f"caught {ev.caught}/{ev.episodes} (>=3 s: {r['long_caught']}) | "
                  f"delay {r['median_delay_s']:.1f} s | false beats {r['false_beats_per_h']:.1f}/h")
    per = pd.DataFrame(rows).set_index("patient")
    sens = tp / (tp + fn)
    prec = tp / (tp + fp) if tp + fp else 0.0
    summary = pd.Series({
        "detector": name,
        "window_sens": sens,
        "window_spec": tn / (tn + fp),
        "window_F1": 2 * prec * sens / (prec + sens) if prec + sens else 0.0,
        "freezes_caught": pooled.caught / pooled.episodes,
        "freezes_caught_>=3s": pooled.long_caught / pooled.long_episodes,
        "median_delay_s": float(np.median(pooled.delays)) if pooled.delays else np.nan,
        "false_beats_per_h": pooled.false_beats / pooled.nonfreeze_hours,
        "beat_while_walking_%": 100 * pooled.beat_nonfreeze_hours / pooled.nonfreeze_hours,
        "already_on": pooled.already_on,
        "episodes": pooled.episodes,
    })
    summary.oof_scores = oof_scores  # type: ignore[attr-defined]
    return per, summary


def best_threshold(scores: np.ndarray, y: np.ndarray, grid: np.ndarray | None = None) -> float:
    """Threshold that maximises window F1 on training data."""
    if grid is None:
        grid = np.quantile(scores, np.linspace(0.5, 0.995, 200))
    best, best_f1 = grid[0], -1.0
    for th in grid:
        d = scores >= th
        tp = (d & (y == 1)).sum()
        fp = (d & (y == 0)).sum()
        fn = (~d & (y == 1)).sum()
        f1 = 2 * tp / (2 * tp + fp + fn) if tp else 0.0
        if f1 > best_f1:
            best, best_f1 = th, f1
    return float(best)


def write_results(sensor: str, summaries: list[pd.Series], per_patient: dict[str, pd.DataFrame], notes: list[str]) -> None:
    """Write docs/results.md (overwrites the section for this sensor run)."""
    RESULTS.parent.mkdir(exist_ok=True)
    s = pd.DataFrame(summaries).set_index("detector")
    fmt = s.copy()
    for c in ("window_sens", "window_spec", "window_F1", "freezes_caught", "freezes_caught_>=3s"):
        fmt[c] = (100 * s[c].astype(float)).map(lambda v: f"{v:.0f}%")
    fmt["median_delay_s"] = s["median_delay_s"].astype(float).map(lambda v: f"{v:.1f} s")
    fmt["false_beats_per_h"] = s["false_beats_per_h"].astype(float).map(lambda v: f"{v:.1f}")
    fmt["episodes"] = s["episodes"].astype(int)
    lines = [
        f"# Results: freeze detection, {sensor} sensor",
        "",
        "Leave-one-patient-out on Daphnet (10 patients; 4 and 10 never froze). Every number is on a patient the "
        "detector never saw, thresholds included. Data degraded to what our board delivers (~50 Hz, ±2 g) before "
        f"features. Beat logic: starts after {START_WINDOWS} positive windows in a row ({STEP_S:.2f} s apart), stops "
        f"after {STOP_S:.0f} s without freeze. Freeze episodes shorter than {MIN_EPISODE_S:.0f} s are ignored.",
        "",
        "## Summary",
        "",
        fmt.to_markdown(),
        "",
    ]
    for name, per in per_patient.items():
        lines += [f"## Per patient: {name}", "", per.round(2).to_markdown(), ""]
    lines += ["## Notes", ""] + [f"- {n}" for n in notes] + [""]
    RESULTS.write_text("\n".join(lines))
    print(f"\n[evaluate] wrote {RESULTS}")


if __name__ == "__main__":
    from ml.baseline import baseline_detector
    from ml.dataset import load_windows
    from ml.model import model_detector

    ap = argparse.ArgumentParser()
    ap.add_argument("--sensor", default="trunk", choices=["trunk", "ankle", "thigh"])
    a = ap.parse_args()
    w = load_windows(a.sensor)
    summaries, per = [], {}
    for name, det in [("baseline (freeze index)", baseline_detector), ("model (gradient boosting)", model_detector)]:
        print(f"\n== {name} ==")
        p, s = loso(w, det, name)
        summaries.append(s)
        per[name] = p
    print("\n" + pd.DataFrame(summaries).set_index("detector").round(3).to_string())
    write_results(a.sensor, summaries, per, notes=[])

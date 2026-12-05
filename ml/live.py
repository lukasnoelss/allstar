"""The ONE interface between the ML side and the server (Phase 3 codes against this).

    from ml.live import LiveDetector, daphnet_batches

    det = LiveDetector()                       # trained model (models/fog_ankle.joblib), else baseline
    det = LiveDetector(holdout_subject=5)      # REPLAY of Daphnet patient 5: model trained without patient 5
    for msg in board_messages:                 # {"type":"imu","t":[ms],"ax":[g],...} from BoardLink
        for d in det.add_batch(msg["t"], msg["ax"], msg["ay"], msg["az"]):
            d["cue"]          # True while the beat should play (live beat logic)
            d["cue_changed"]  # True on the step the beat starts/stops -> send cue_on/cue_off
            d["score"], d["threshold"], d["keep_threshold"], d["freeze_raw"], d["features"], d["t"]
    det.spectrum()                             # (freqs_hz, power) of |a| over the last 2 s -> dashboard

A decision comes every 0.25 s once 2 s of data are buffered. Preprocessing is exactly
ml/features.py (resample to 64 Hz, ±2 g, 2 s windows), same as training (golden rule 4).
The beat logic is ml/evaluate.smooth's rule, step by step, so live behaves like the results.

Replay (the main freeze demo, labelled "real patient recording"):
    for msg in daphnet_batches(subject=5, start_s=..., duration_s=30):
        ...  # same dict shape as the board sends, plus "label_freeze" (expert label) per batch
"""

from __future__ import annotations

import json
import os
import time
from collections import deque
from collections.abc import Iterator
from functools import lru_cache
from pathlib import Path

import numpy as np

from ml.evaluate import START_WINDOWS, STOP_S
from ml.features import (FEATURE_NAMES, FS, NFFT, STEP_S, WIN, WIN_S, clip_range, features_from_windows,
                         resample_uniform)

MODELS = Path(__file__).resolve().parent.parent / "models"
# Hysteresis (2026-12-04): once the beat is on, it stays on while the score is above a LOWER
# keep threshold. Model: start 0.885 / keep 0.80 cut beat dropouts mid-freeze 39 -> 15 of 230
# freezes and false beats 25.8 -> 21.3/h (LOSO, ankle); freezes with a beat playing 63% -> 64%.
MODEL_KEEP_MARGIN = 0.085      # keep = start threshold - margin (model probability)
BASELINE_KEEP_FACTOR = 0.8     # keep = 0.8 x freeze-index threshold
SENSOR = "thigh"          # 2026-12-05: worn in the trouser SIDE POCKET -> Daphnet thigh sensor (was ankle on 12-04)
BUFFER_S = 6.0


class CueLogic:
    """Beat on after START_WINDOWS positive steps in a row, off after STOP_S of negatives."""

    def __init__(self, start_windows: int = START_WINDOWS, stop_s: float = STOP_S) -> None:
        self.start_windows = start_windows
        self.stop_windows = int(round(stop_s / STEP_S))
        self.on = False
        self.run_pos = 0
        self.run_neg = 0

    def step(self, positive: bool, keep: bool | None = None) -> tuple[bool, bool]:
        """Returns (cue_on, changed). Same rule as ml.evaluate.smooth (incl. hysteresis):
        start after start_windows positives in a row; once on, `keep` (score >= the lower keep
        threshold) counts as still freezing; stop after stop_s of not-kept windows."""
        keep = positive if keep is None else keep
        self.run_pos = self.run_pos + 1 if positive else 0
        before = self.on
        if self.on:
            self.run_neg = 0 if keep else self.run_neg + 1
            if self.run_neg >= self.stop_windows:
                self.on, self.run_neg = False, 0
        elif self.run_pos >= self.start_windows:
            self.on, self.run_neg = True, 0
        return self.on, self.on != before

    def reset(self) -> None:
        self.on, self.run_pos, self.run_neg = False, 0, 0


class LiveDetector:
    """Streaming freeze detector: board batches in, a decision every 0.25 s out."""

    def __init__(self, sensor: str = SENSOR, kind: str = "auto", holdout_subject: int | None = None,
                 budget: int | None = None) -> None:
        """kind: "auto" (model if exported, else baseline) | "model" | "baseline".
        holdout_subject: for REPLAY of Daphnet patient S, pass S: the model used was trained without S
        (golden rule 3: never score a patient the model trained on). Live board data: leave None.
        budget: false beats per hour for the threshold (10, 25 or 50; default = the bundle's, ~25).
        """
        self.sensor = sensor
        self.holdout_subject = holdout_subject
        model_path = MODELS / f"fog_{sensor}.joblib"
        if kind == "model" or (kind == "auto" and model_path.exists()):
            import joblib
            bundle = joblib.load(model_path)
            self.kind = "model"
            held = bundle.get("held_out_classifiers", {})
            if holdout_subject is not None and holdout_subject not in held:
                raise ValueError(f"no held-out model for patient {holdout_subject}; retrain with ml.train")
            self._clf = held[holdout_subject] if holdout_subject is not None else bundle["classifier"]
            by_budget = bundle.get("thresholds_by_budget", {})
            self._threshold = float(by_budget[budget]) if budget in by_budget else float(bundle["threshold"])
            self._make_X = bundle["make_X"]          # callable(feature_rows: np.ndarray (n, F)) -> X for the last row
            self._history_rows = int(bundle.get("history_rows", 1))
            self._keep = self._threshold - MODEL_KEEP_MARGIN
        else:
            cfg = json.loads((MODELS / f"baseline_{sensor}.json").read_text())
            self.kind = "baseline"
            self._power_min = float(cfg["power_min"])
            self._threshold = float(cfg["fi_threshold"])
            self._history_rows = 1
            self._keep = self._threshold * BASELINE_KEEP_FACTOR
        self.cue = CueLogic()
        # Raw recording of LIVE board data (never replay) when STEPBEAT_RECORD_DIR is set:
        # one JSON line per batch {wall, t, ax, ay, az} -> data/live_tests/raw_<start>.jsonl.
        # Used to add the team's own everyday movement as "not a freeze" training data.
        self._rec = None
        rec_dir = os.environ.get("STEPBEAT_RECORD_DIR")
        if rec_dir and holdout_subject is None:
            Path(rec_dir).mkdir(parents=True, exist_ok=True)
            self._rec = open(Path(rec_dir) / f"raw_{time.strftime('%Y%m%d_%H%M%S')}.jsonl", "a")
        self._t: deque[float] = deque()
        self._xyz: deque[tuple[float, float, float]] = deque()
        self._rows: deque[np.ndarray] = deque(maxlen=max(self._history_rows, 1))
        self._next_t: float | None = None

    @property
    def threshold(self) -> float:
        return self._threshold

    def reset(self) -> None:
        """Call when switching source (live <-> replay) or after a long gap."""
        self._t.clear(); self._xyz.clear(); self._rows.clear()
        self._next_t = None
        self.cue.reset()

    def add_batch(self, t_ms, ax, ay, az) -> list[dict]:
        if self._rec is not None:
            self._rec.write(json.dumps({"wall": time.time(), "t": list(t_ms), "ax": list(ax), "ay": list(ay),
                                        "az": list(az)}) + "\n")
            self._rec.flush()
        for t, x, y, z in zip(t_ms, ax, ay, az):
            ts = t / 1000.0
            if self._t and ts <= self._t[-1]:
                continue                                   # out of order / duplicate
            if self._t and ts - self._t[-1] > 1.0:
                self.reset()                               # gap: don't window across it
            self._t.append(ts)
            self._xyz.append((x, y, z))
        while self._t and self._t[-1] - self._t[0] > BUFFER_S:
            self._t.popleft(); self._xyz.popleft()
        out = []
        if not self._t or self._t[-1] - self._t[0] < WIN_S:
            return out
        if self._next_t is None:
            self._next_t = self._t[0] + WIN_S
        while self._next_t <= self._t[-1]:
            d = self._decide(self._next_t)
            if d is not None:
                out.append(d)
            self._next_t += STEP_S
        return out

    def _window_ending(self, t_end: float) -> np.ndarray | None:
        t = np.fromiter(self._t, float)
        xyz = np.array(self._xyz, dtype=float)
        sel = (t >= t_end - WIN_S - 0.1) & (t <= t_end + 1e-9)
        if sel.sum() < 4:
            return None
        _, u = resample_uniform(t[sel], xyz[sel])
        return u[-WIN:] if len(u) >= WIN else None

    def _decide(self, t_end: float) -> dict | None:
        w = self._window_ending(t_end)
        if w is None:
            return None
        f = features_from_windows(w[None, ...])[0]
        feats = dict(zip(FEATURE_NAMES, f.tolist()))
        if self.kind == "baseline":
            score = feats["mag_fi"] if feats["mag_total_pow"] >= self._power_min else float("-inf")
        else:
            self._rows.append(f)
            X = self._make_X(np.array(self._rows))
            score = float(self._clf.predict_proba(X[-1:])[0, 1])
        raw = score >= self._threshold
        cue, changed = self.cue.step(raw, keep=score >= self._keep)
        return {"t": t_end, "score": score, "threshold": self._threshold, "keep_threshold": self._keep,
                "freeze_raw": bool(raw),
                "cue": cue, "cue_changed": changed, "detector": self.kind, "features": feats}

    def spectrum(self, max_hz: float = 12.0) -> tuple[np.ndarray, np.ndarray] | None:
        """Power spectrum of |a| (moving part) over the last 2 s, 0..max_hz, for the dashboard."""
        if not self._t:
            return None
        w = self._window_ending(self._t[-1])
        if w is None:
            return None
        mag = np.linalg.norm(clip_range(w), axis=1)
        mag -= mag.mean()
        spec = np.abs(np.fft.rfft(mag * np.hanning(len(mag)), n=NFFT)) ** 2 / len(mag)
        f = np.fft.rfftfreq(NFFT, 1.0 / FS)
        keep = f <= max_hz
        return f[keep], spec[keep]


@lru_cache(maxsize=1)
def _daphnet():
    from ml.data import load_daphnet  # heavy (~5 s), loaded once per process
    return load_daphnet()


def daphnet_batches(subject: int, start_s: float, duration_s: float, run: int | None = None,
                    sensor: str = SENSOR, batch: int = 5, rate_hz: float = 50.0) -> Iterator[dict]:
    """Real Daphnet recording as board-like messages (~50 Hz, batches of 5), for the replay demo.

    Yields {"type":"imu","seq","t":[ms],"ax","ay","az","label_freeze":[0/1], "source":"replay",
    "subject":S}. t starts at 0 for the clip. The caller paces it in real time (sleep batch/rate_hz).
    """
    df = _daphnet()
    d = df[df["subject"] == subject]
    if run is not None:
        d = d[d["run"] == run]
    d = d[(d["t_s"] >= start_s) & (d["t_s"] < start_s + duration_s)]
    if d.empty:
        raise ValueError(f"no Daphnet data for subject {subject} at {start_s}-{start_s + duration_s} s")
    t = d["t_s"].to_numpy()
    xyz = d[[f"{sensor}_fwd", f"{sensor}_vert", f"{sensor}_lat"]].to_numpy()
    lab = d["freeze"].to_numpy().astype(float)
    tb = np.arange(t[0], t[-1], 1.0 / rate_hz)
    xb = np.column_stack([np.interp(tb, t, xyz[:, k]) for k in range(3)])
    lb = np.interp(tb, t, lab) > 0.5
    for seq, i in enumerate(range(0, len(tb) - batch + 1, batch)):
        sl = slice(i, i + batch)
        yield {"type": "imu", "seq": seq, "rate_hz": rate_hz,
               "t": [int(round((x - tb[0]) * 1000)) for x in tb[sl]],
               "ax": xb[sl, 0].tolist(), "ay": xb[sl, 1].tolist(), "az": xb[sl, 2].tolist(),
               "label_freeze": lb[sl].astype(int).tolist(), "source": "replay", "subject": subject}


def find_freeze_clips(sensor: str = SENSOR, before_s: float = 10.0, after_s: float = 10.0,
                      min_freeze_s: float = 4.0) -> list[dict]:
    """Candidate demo clips: walking -> real freeze (>= min_freeze_s) -> walking."""
    from ml.data import freeze_episodes
    df = _daphnet()
    clips = []
    for (s, r), g in df.groupby(["subject", "run"]):
        for a, b in freeze_episodes(g["freeze"].to_numpy(), g["t_s"].to_numpy()):
            if b - a >= min_freeze_s:
                clips.append({"subject": int(s), "run": int(r), "start_s": round(a - before_s, 2),
                              "freeze_start_s": round(a, 2), "freeze_s": round(b - a, 1),
                              "duration_s": round(b - a + before_s + after_s, 1)})
    return clips

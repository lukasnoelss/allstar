"""Replay a real Daphnet patient recording through the live pipeline (the freeze demo).

The data come from ml.live.daphnet_batches (real patient, ankle sensor, degraded to the
board's ~50 Hz / ±2 g) and go through the SAME LiveDetector as the board's data. Every
message is tagged source="replay" and shown as "Replay: real patient recording".

Library use (server/main.py):
    clip = pick_clip(subject=8)
    async for msg in paced_batches(clip): ...

CLI (asks the running server to start a replay, so the board and dashboard react):
    python -m server.replay --subject S08            # a demo clip of patient S08
    python -m server.replay --list                   # all real freeze clips
    python -m server.replay --subject S08 --offline  # no server: print decisions only
"""

from __future__ import annotations

import argparse
import asyncio
import json
import time
import urllib.request
from collections.abc import AsyncIterator
from functools import lru_cache
from typing import Any

from ml.live import LiveDetector, daphnet_batches, find_freeze_clips

# Demo clips: from docs/demo_clips.md (ML session, 2026-12-05, side-pocket / thigh sensor).
# Real walk -> freeze -> walk episodes, scored by LiveDetector(holdout_subject=S) (never trained
# on S): caught quickly, no false beat before the freeze. 70/106 freezes >= 6 s are caught overall;
# the results slide shows the overall numbers (docs/results.md), not these clips.
# Each clip: 10 s walking, the freeze, 10 s after (duration = freeze + 20 s).
DEMO_CLIPS: dict[str, dict[str, Any]] = {
    "freeze": {"subject": 3, "run": 1, "start_s": 880.98, "freeze_start_s": 890.98,
               "freeze_s": 8.1, "duration_s": 28.1},
    # Not S09 @865.61 from the doc: its beat drops out after 2.75 s. S03 @1261.5 keeps the beat
    # on for 19 of 20.7 s (start 1.75 s after onset) -> shows the countdown with escalate < ~18 s.
    "long_freeze": {"subject": 3, "run": 1, "start_s": 1261.5, "freeze_start_s": 1271.5,
                    "freeze_s": 20.7, "duration_s": 40.7},
}
CAUGHT_NOTE = "a clip the detector catches; it misses many others (typical results: docs/results.md)"


@lru_cache(maxsize=1)
def all_clips() -> list[dict[str, Any]]:
    """Every real walk -> freeze -> walk clip in Daphnet (cached; ~1 s first call)."""
    return find_freeze_clips()


def parse_subject(s: str | int) -> int:
    """'S08', 's8', '8' or 8 -> 8."""
    return int(str(s).upper().lstrip("S"))


def pick_clip(subject: int | str | None = None, kind: str = "freeze", index: int | None = None) -> dict[str, Any]:
    """A demo clip: the curated one for `kind`, or the longest freeze of `subject`."""
    if index is not None:
        return dict(all_clips()[index])
    if subject is None or subject == "":
        return dict(DEMO_CLIPS[kind])
    subject = parse_subject(subject)
    for c in DEMO_CLIPS.values():
        if c["subject"] == subject:
            return dict(c)
    mine = [c for c in all_clips() if c["subject"] == subject]
    if not mine:
        raise ValueError(f"no freeze clips for subject S{subject:02d}")
    return dict(max(mine, key=lambda c: c["freeze_s"]))


def clip_label(clip: dict[str, Any]) -> str:
    return f"Replay: real patient recording S{clip['subject']:02d}"


async def paced_batches(clip: dict[str, Any], speed: float = 1.0) -> AsyncIterator[dict[str, Any]]:
    """Yield the clip's board-like batches in real time (one ~100 ms batch per 100 ms)."""
    msgs = await asyncio.to_thread(lambda: list(daphnet_batches(
        clip["subject"], clip["start_s"], clip["duration_s"], run=clip.get("run"))))
    t0 = time.monotonic()
    for msg in msgs:
        due = t0 + msg["t"][-1] / 1000.0 / speed
        delay = due - time.monotonic()
        if delay > 0:
            await asyncio.sleep(delay)
        yield msg


def held_out_detector(subject: int) -> LiveDetector:
    """Detector for replaying patient `subject`: a model trained without that patient (golden rule 3),
    else the freeze-index baseline. Never the all-patients model."""
    try:
        return LiveDetector(holdout_subject=subject)
    except (ValueError, TypeError):
        return LiveDetector(kind="baseline")


def _offline(clip: dict[str, Any]) -> None:
    det = held_out_detector(clip["subject"])
    print(f"{clip_label(clip)} run {clip.get('run')} from {clip['start_s']} s; expert freeze at "
          f"{clip['freeze_start_s'] - clip['start_s']:.1f} s for {clip['freeze_s']} s; detector: {det.kind}")
    labels: dict[int, int] = {}
    for msg in daphnet_batches(clip["subject"], clip["start_s"], clip["duration_s"], run=clip.get("run")):
        labels.update({t: l for t, l in zip(msg["t"], msg["label_freeze"])})
        for d in det.add_batch(msg["t"], msg["ax"], msg["ay"], msg["az"]):
            if d["cue_changed"]:
                near = min(labels, key=lambda t: abs(t / 1000 - d["t"]))
                print(f"  t={d['t']:6.2f} s  beat {'ON ' if d['cue'] else 'OFF'}  score={d['score']:.2f}  "
                      f"expert label: {'FREEZE' if labels[near] else 'no freeze'}")


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--subject", help="Daphnet patient, e.g. S08 (default: the curated demo clip)")
    p.add_argument("--kind", default="freeze", choices=sorted(DEMO_CLIPS), help="curated clip")
    p.add_argument("--clip", type=int, help="index into --list")
    p.add_argument("--list", action="store_true", help="list all real freeze clips")
    p.add_argument("--offline", action="store_true", help="no server: run the detector and print decisions")
    p.add_argument("--server", default="http://localhost:8000")
    a = p.parse_args()
    if a.list:
        for i, c in enumerate(all_clips()):
            print(f"{i:3d}  S{c['subject']:02d} run {c['run']}  start {c['start_s']:8.2f} s  freeze {c['freeze_s']:5.1f} s")
        return
    clip = pick_clip(parse_subject(a.subject) if a.subject else None, a.kind, a.clip)
    if a.offline:
        _offline(clip)
        return
    req = urllib.request.Request(f"{a.server}/api/replay", data=json.dumps({"clip": clip}).encode(),
                                 headers={"Content-Type": "application/json"}, method="POST")
    with urllib.request.urlopen(req, timeout=10) as r:
        print(f"server: {r.read().decode()}  (watch the dashboard at {a.server}/)")


if __name__ == "__main__":
    main()

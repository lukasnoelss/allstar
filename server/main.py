"""Stepbeat server: board <-> detector <-> dashboard (Phase 3).

    uvicorn server.main:app --host 0.0.0.0 --port 8000     # then open http://localhost:8000/

- Connects to the board with BoardLink (ws://atech-58b0d8.local:81), feeds every IMU batch
  into ml.live.LiveDetector (the only detector; no features or thresholds here), sends
  cue_on/cue_off/state/mode/alert back to the board, and pushes everything to the
  dashboard over /ws/dashboard.
- Replay: a real Daphnet patient freeze through the SAME LiveDetector, in real time,
  labelled "Replay: real patient recording" (board gets mode: sim). Expert label shown.
- Safety (PLAN.md "Safety button and demo trigger"): freeze > ESCALATE_S or fall ->
  15 s countdown -> alert; SOS long press -> alert now; tap / walking again -> cancel.
  An alert NEVER dials a number. Only live data can send a real caregiver push, and only
  if STEPBEAT_NTFY_TOPIC is set. Simulated data always ends in the mock.

Env vars: STEPBEAT_BOARD_URL, STEPBEAT_NO_BOARD=1 (replay only), STEPBEAT_NTFY_TOPIC,
STEPBEAT_ESCALATE_S (default 30), STEPBEAT_PAUSE_S (default 6).

Button tap while an automatic beat plays = "no freeze": the beat stops, automatic cues pause
for PAUSE_S, and the moment is saved to data/feedback.jsonl as a false-alarm label.
"""

from __future__ import annotations

import asyncio
import bisect
import contextlib
import json
import math
import os
import time
import urllib.request
from collections import deque
from datetime import datetime
from pathlib import Path
from typing import Any

from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from fastapi.staticfiles import StaticFiles

from ml.live import LiveDetector
from server.board_link import DEFAULT_URL, BoardLink
from server.replay import (CAUGHT_NOTE, DEMO_CLIPS, all_clips, clip_label, held_out_detector, paced_batches,
                           pick_clip)

ROOT = Path(__file__).resolve().parent.parent
DASHBOARD = ROOT / "dashboard"
ALERT_LOG = ROOT / "data" / "alerts.jsonl"
FEEDBACK_LOG = ROOT / "data" / "feedback.jsonl"   # wearer stopped the beat = false-alarm label

BOARD_URL = os.environ.get("STEPBEAT_BOARD_URL", DEFAULT_URL)
NO_BOARD = os.environ.get("STEPBEAT_NO_BOARD") == "1"
NTFY_TOPIC = os.environ.get("STEPBEAT_NTFY_TOPIC", "")
ESCALATE_S = float(os.environ.get("STEPBEAT_ESCALATE_S", "30"))
PAUSE_S = float(os.environ.get("STEPBEAT_PAUSE_S", "6"))   # tap during an automatic beat pauses auto cues
COUNTDOWN_S = 15
EPISODE_GAP_S = 5.0        # beat off for less than this = same freeze episode (the beat flickers)
DEFAULT_BPM = 100
MOCK_CALL = "Would call 112 here (prototype: not dialled)"

# Fall detector (live board data only): impact, then a big tilt change, then stillness.
FALL_IMPACT_G = 1.9          # the board's accelerometer clips at ±2 g
FALL_TILT_DEG = 60.0
FALL_STILL_STD_G = 0.06
FALL_STILL_S = 2.0
FALL_COOLDOWN_S = 30.0


def _num(x: float) -> float | None:
    """JSON-safe float (inf/nan -> None)."""
    return float(x) if x is not None and math.isfinite(x) else None


def _clock() -> str:
    return datetime.now().strftime("%H:%M:%S")


class FallDetector:
    """Impact >= ~2 g, tilt changed > 60° vs. before the impact, then 2 s of stillness."""

    def __init__(self) -> None:
        self.tilt: deque[tuple[float, float]] = deque()      # (time, tilt deg)
        self.mag: deque[tuple[float, float]] = deque()       # (time, |a| g)
        self.impact_t: float | None = None
        self.tilt_before: float | None = None
        self.last_fall = -1e9

    def add(self, now: float, mags: list[float], tilt: float | None) -> bool:
        for m in mags:
            self.mag.append((now, m))
        if tilt is not None:
            self.tilt.append((now, tilt))
        while self.mag and now - self.mag[0][0] > 6:
            self.mag.popleft()
        while self.tilt and now - self.tilt[0][0] > 10:
            self.tilt.popleft()
        if max(mags, default=0) >= FALL_IMPACT_G:         # (re)arm on every impact
            self.impact_t = now
            old = [v for t, v in self.tilt if t < now - 1.0]
            self.tilt_before = old[len(old) // 2] if old else None
        if self.impact_t is None:
            return False
        if now - self.impact_t > 8:
            self.impact_t = None
            return False
        if self.tilt_before is None or tilt is None or now - self.impact_t < FALL_STILL_S:
            return False
        recent = [m for t, m in self.mag if now - t <= FALL_STILL_S]
        if (len(recent) > 20 and _std(recent) < FALL_STILL_STD_G and abs(tilt - self.tilt_before) > FALL_TILT_DEG
                and now - self.last_fall > FALL_COOLDOWN_S):
            self.last_fall = now
            self.impact_t = None
            return True
        return False


def _std(xs: list[float]) -> float:
    mu = sum(xs) / len(xs)
    return math.sqrt(sum((x - mu) ** 2 for x in xs) / len(xs))


class Hub:
    """All server state; the single place where decisions turn into commands."""

    def __init__(self) -> None:
        self.link = BoardLink(BOARD_URL)
        self.live_detector = LiveDetector()          # live board data: the deployed model
        self.detector = self.live_detector            # replay swaps in a held-out model (see start_sim)
        self.dashboards: set[WebSocket] = set()
        # pipeline source
        self.source = "live"                 # "live" | "replay"
        self.clip: dict[str, Any] | None = None
        self.sim_origin = ""
        self.sim_task: asyncio.Task | None = None
        self.labels_t: list[float] = []      # replay expert labels (clip time s, 0/1)
        self.labels_v: list[int] = []
        # settings
        self.demo_mode = False
        self.bpm = DEFAULT_BPM
        self.speaker = False
        self.escalate_s = ESCALATE_S
        self.pause_s = PAUSE_S
        self.paused_until: float | None = None   # automatic cues paused by the wearer until
        # cue / state
        self.det_cue = False
        self.manual_cue = False
        self.cue_out = False
        self.cue_since: float | None = None      # start of the current freeze episode
        self.cue_off_since: float | None = None  # beat off since (episode ends after EPISODE_GAP_S)
        self.board_state = "walking"
        self.last_decision: dict[str, Any] | None = None
        self._last_spectrum = 0.0
        # safety
        self.alert: dict[str, Any] = {"state": "none"}
        self.alert_seq = 0
        self.fall = FallDetector()
        # board stats
        self.last_packet: float | None = None
        self.last_seq: int | None = None
        self.lost = 0
        self.board_rate = 0.0
        self.twin: dict[str, Any] = {}
        self.log: deque[dict[str, Any]] = deque(maxlen=300)

    # ---------- outputs ----------
    async def broadcast(self, msg: dict[str, Any]) -> None:
        if not self.dashboards:
            return
        text = json.dumps(msg)
        dead = []
        for ws in list(self.dashboards):
            try:
                await ws.send_text(text)
            except Exception:
                dead.append(ws)
        for ws in dead:
            self.dashboards.discard(ws)

    async def board(self, msg: dict[str, Any]) -> None:
        await self.link.send(msg)

    async def note(self, kind: str, text: str, **extra: Any) -> None:
        """One row in the decisions log (also printed)."""
        row = {"time": _clock(), "kind": kind, "text": text, "source": self.source_tag(), **extra}
        self.log.append(row)
        print(f"[{row['time']}] {kind:8s} {row['source']:4s} {text}", flush=True)
        await self.broadcast({"type": "log", "row": row})

    def source_tag(self) -> str:
        return "sim" if self.source == "replay" else "live"

    def source_info(self) -> dict[str, Any]:
        if self.source == "replay" and self.clip:
            c = self.clip
            return {"source": "replay", "label": clip_label(c), "subject": c["subject"], "run": c.get("run"),
                    "freeze_at_s": round(c["freeze_start_s"] - c["start_s"], 1), "freeze_s": c["freeze_s"],
                    "duration_s": c["duration_s"], "origin": self.sim_origin,
                    "detector": self.detector.kind, "held_out": self.detector is not self.live_detector,
                    "note": CAUGHT_NOTE if c in DEMO_CLIPS.values() else ""}
        return {"source": "live", "label": "Live: board on the body"}

    def snapshot(self) -> dict[str, Any]:
        return {"type": "hello", "source": self.source_info(), "detector": self.detector.kind,
                "threshold": _num(self.detector.threshold), "demo_mode": self.demo_mode, "bpm": self.bpm,
                "speaker": self.speaker, "escalate_s": self.escalate_s, "pause_s": self.pause_s,
                "pause_left": self.pause_left(), "countdown_s": COUNTDOWN_S,
                "cue": self.cue_out, "manual_cue": self.manual_cue, "state": self.board_state,
                "alert": self.alert, "log": list(self.log), "push_configured": bool(NTFY_TOPIC),
                "mock_call": MOCK_CALL, "demo_clips": DEMO_CLIPS, "status": self.status()}

    def status(self) -> dict[str, Any]:
        ago = None if self.last_packet is None else round((time.monotonic() - self.last_packet) * 1000)
        return {"board_connected": self.link.connected.is_set(), "board_url": BOARD_URL, "no_board": NO_BOARD,
                "last_packet_ms": ago, "rate_hz": self.board_rate, "lost": self.lost}

    # ---------- inputs ----------
    async def on_board_imu(self, msg: dict[str, Any]) -> None:
        now = time.monotonic()
        self.last_packet = now
        seq = msg.get("seq")
        if seq is not None and self.last_seq is not None and seq > self.last_seq + 1:
            self.lost += seq - self.last_seq - 1
        self.last_seq = seq
        self.board_rate = msg.get("rate_hz", 0.0)
        self.twin = {"pitch": msg.get("pitch"), "roll": msg.get("roll"), "tilt": msg.get("tilt")}
        await self.broadcast({"type": "twin", **self.twin})
        if self.source != "live":
            return                         # during a replay the board's own data don't drive the beat
        mags = [math.sqrt(x * x + y * y + z * z) for x, y, z in zip(msg["ax"], msg["ay"], msg["az"])]
        if self.fall.add(now, mags, msg.get("tilt")):
            await self.note("fall", "Fall detected: impact, tilt change, then stillness")
            await self.start_countdown("fall detected", "live")
        await self.process(msg, mags)

    async def on_board_event(self, event: str, origin: str = "board") -> None:
        await self.note("button", f"{'Board button' if origin == 'board' else 'Dashboard test tap'}: {event}")
        if event in ("manual_cue", "manual_cue_off"):
            # A tap means (in this order): stop an automatic beat (false alarm), end a simulation,
            # or toggle the manual beat. (A tap during the SOS countdown arrives as sos_cancel.)
            if self.det_cue and self.cue_out and not self.paused():
                await self.wearer_stop()
                return
            if self.source == "replay":
                await self.stop_sim("wearer tapped the button")
                return
            self.manual_cue = not self.manual_cue     # each tap toggles (board's own flag can drift)
            await self.note("cue", f"Manual beat {'ON' if self.manual_cue else 'OFF'} (button tap)")
            await self.update_cue()
        elif event == "sos":
            await self.send_alert("SOS button (long press)", "live")
        elif event == "sos_cancel":
            await self.cancel_alert("wearer tapped \"I'm OK\"")
        elif event == "demo_freeze":
            if self.demo_mode:
                await self.start_sim(dict(DEMO_CLIPS["freeze"]), "button triple tap")
            else:
                await self.note("button", "Triple tap ignored: demo mode is off")

    def paused(self) -> bool:
        return self.paused_until is not None and time.monotonic() < self.paused_until

    def pause_left(self) -> float:
        return max(0.0, round(self.paused_until - time.monotonic(), 1)) if self.paused() else 0.0

    async def wearer_stop(self) -> None:
        """Wearer tapped while an automatic beat played: stop it, pause auto cues, save as false alarm."""
        now = time.monotonic()
        beat_s = round(now - self.cue_since, 1) if self.cue_since is not None else None
        self.paused_until = now + self.pause_s
        self.manual_cue = False
        self.cue_since = self.cue_off_since = None          # no escalation from a beat the wearer stopped
        await self.update_cue()
        await self.set_state("walking")
        await self.note("feedback", f"Wearer stopped the beat (marked as false alarm); automatic cues "
                                    f"paused {self.pause_s:.0f} s")
        await self.broadcast({"type": "pause", "on": True, "seconds": self.pause_s, "left": self.pause_left()})
        d = self.last_decision or {}
        row = {"time": datetime.now().isoformat(timespec="seconds"), "event": "wearer_stopped_beat",
               "label": "false_alarm", "source": self.source_tag(), "detector": self.detector.kind,
               "sensor": self.detector.sensor, "score": d.get("score"), "threshold": d.get("threshold"),
               "expert": d.get("expert"), "beat_s": beat_s, "pause_s": self.pause_s}
        if self.source == "replay" and self.clip:
            row.update(subject=self.clip["subject"], run=self.clip.get("run"), clip_t=d.get("t"))
        try:
            FEEDBACK_LOG.parent.mkdir(exist_ok=True)
            with FEEDBACK_LOG.open("a") as f:
                f.write(json.dumps(row) + "\n")
        except OSError:
            pass

    async def end_pause(self, why: str) -> None:
        if self.paused_until is None:
            return
        self.paused_until = None
        await self.broadcast({"type": "pause", "on": False})
        await self.note("cue", f"Automatic cues resumed ({why})")
        if self.det_cue:
            self.cue_since = time.monotonic()               # still freezing: new episode, beat back on
        await self.update_cue()

    async def process(self, msg: dict[str, Any], mags: list[float] | None = None) -> None:
        """One batch (board or replay) through the detector."""
        if mags is None:
            mags = [math.sqrt(x * x + y * y + z * z) for x, y, z in zip(msg["ax"], msg["ay"], msg["az"])]
        labels = msg.get("label_freeze")
        if labels is not None:
            self.labels_t.extend(t / 1000.0 for t in msg["t"])
            self.labels_v.extend(labels)
        await self.broadcast({"type": "signal", "mag": [round(m, 4) for m in mags], "label": labels,
                              "source": self.source})
        for d in self.detector.add_batch(msg["t"], msg["ax"], msg["ay"], msg["az"]):
            await self.on_decision(d)
        now = time.monotonic()
        if now - self._last_spectrum >= 0.25:
            self._last_spectrum = now
            spec = self.detector.spectrum()
            if spec is not None:
                f, p = spec
                await self.broadcast({"type": "spectrum", "f": [round(float(x), 3) for x in f],
                                      "p": [float(x) for x in p]})

    def expert_label(self, t: float) -> int | None:
        if self.source != "replay" or not self.labels_t:
            return None
        i = bisect.bisect_right(self.labels_t, t) - 1
        return self.labels_v[max(i, 0)]

    async def on_decision(self, d: dict[str, Any]) -> None:
        expert = self.expert_label(d["t"])
        prev = self.last_decision
        out = {"type": "decision", "t": round(d["t"], 2), "score": _num(d["score"]),
               "threshold": _num(d["threshold"]), "freeze_raw": d["freeze_raw"], "cue": d["cue"],
               "detector": d["detector"], "expert": expert, "source": self.source,
               "features": {k: _num(v) for k, v in d["features"].items()}}
        self.last_decision = out
        await self.broadcast(out)
        score = "-" if out["score"] is None else f"{out['score']:.2f}"
        exp = "" if expert is None else f" (expert label: {'FREEZE' if expert else 'no freeze'})"
        if prev is None or prev["freeze_raw"] != d["freeze_raw"]:
            if d["freeze_raw"]:
                await self.note("detect", f"Freeze-like window: score {score} >= {d['threshold']:.2f}{exp}")
        if d["cue_changed"]:
            self.det_cue = d["cue"]
            if d["cue"] and self.paused():
                await self.note("cue", f"Freeze detected but automatic cues are paused by the wearer{exp}")
            elif d["cue"]:
                if self.cue_since is None:
                    self.cue_since = time.monotonic()           # new episode (else: same one continues)
                self.cue_off_since = None
                await self.note("cue", f"Beat ON: freeze detected (score {score}, 2 windows in a row){exp}")
            else:
                self.cue_off_since = time.monotonic()
                await self.note("cue", f"Beat OFF: no freeze-like windows for 2 s{exp}")
            await self.update_cue()
        if self.paused() and not self.cue_out:
            await self.set_state("walking")                  # wearer said "no freeze": keep the board calm
        else:
            await self.set_state("cue" if self.cue_out else "freeze" if d["freeze_raw"] else "walking")

    async def set_state(self, state: str) -> None:
        if state != self.board_state:
            self.board_state = state
            await self.board({"cmd": "state", "value": state})
            await self.broadcast({"type": "state", "value": state})

    async def update_cue(self) -> None:
        want = (self.det_cue and not self.paused()) or self.manual_cue
        if want == self.cue_out:
            return
        self.cue_out = want
        await self.board({"cmd": "cue_on", "bpm": self.bpm} if want else {"cmd": "cue_off"})
        await self.broadcast({"type": "cue", "on": want, "bpm": self.bpm, "manual": self.manual_cue})
        if want:
            await self.set_state("cue")

    # ---------- replay / simulation ----------
    async def start_sim(self, clip: dict[str, Any], origin: str) -> None:
        if self.sim_task and not self.sim_task.done():
            self.sim_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self.sim_task
        self.source = "replay"
        self.clip = clip
        self.sim_origin = origin
        self.labels_t, self.labels_v = [], []
        self.det_cue = False
        self.cue_since = self.cue_off_since = None
        self.last_decision = None
        if self.paused_until is not None:
            self.paused_until = None
            await self.broadcast({"type": "pause", "on": False})
        await self.update_cue()
        await self.board({"cmd": "mode", "value": "sim"})
        # Golden rule 3: replaying patient S uses a model trained WITHOUT patient S.
        self.detector = await asyncio.to_thread(held_out_detector, clip["subject"])
        if self.detector.kind != "model":
            await self.note("sim", "No held-out model for this patient; using the freeze-index baseline")
        self.detector.reset()
        await self.broadcast({"type": "source", **self.source_info()})
        await self.note("sim", f"{clip_label(clip)} started ({origin}); expert-labelled freeze at "
                               f"{clip['freeze_start_s'] - clip['start_s']:.0f} s for {clip['freeze_s']} s")
        self.sim_task = asyncio.create_task(self._run_sim(clip))

    async def _run_sim(self, clip: dict[str, Any]) -> None:
        try:
            async for msg in paced_batches(clip):
                await self.process(msg)
        except asyncio.CancelledError:
            raise
        except Exception as e:                                    # never kill the server
            await self.note("error", f"Replay failed: {type(e).__name__}: {e}")
        await self.end_sim("clip finished")

    async def stop_sim(self, reason: str) -> None:
        if self.sim_task and not self.sim_task.done():
            self.sim_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self.sim_task
        if self.source == "replay":
            await self.end_sim(reason)

    async def end_sim(self, reason: str) -> None:
        self.source = "live"
        self.clip = None
        self.detector = self.live_detector
        self.detector.reset()
        self.det_cue = False
        self.cue_since = self.cue_off_since = None
        self.last_decision = None
        if self.paused_until is not None:
            self.paused_until = None
            await self.broadcast({"type": "pause", "on": False})
        await self.update_cue()
        await self.set_state("cue" if self.cue_out else "walking")
        if self.alert["state"] == "countdown" and self.alert.get("source") == "sim":
            await self.cancel_alert("simulation ended")
        if self.alert["state"] in ("none", "cancelled") or self.alert.get("source") != "sim":
            await self.board({"cmd": "mode", "value": "live"})
        await self.broadcast({"type": "source", **self.source_info()})
        await self.note("sim", f"Simulation ended ({reason}); back to live board data")

    # ---------- safety ladder ----------
    def _new_alert(self, state: str, reason: str, source: str) -> dict[str, Any]:
        self.alert_seq += 1
        return {"id": self.alert_seq, "state": state, "reason": reason, "source": source,
                "started": _clock(), "started_mono": time.monotonic(), "deadline": None,
                "real_push": False, "push_note": "", "mock_call": MOCK_CALL}

    async def _publish_alert(self) -> None:
        a = {k: v for k, v in self.alert.items() if k not in ("started_mono", "deadline")}
        if self.alert.get("deadline"):
            a["seconds_left"] = max(0, round(self.alert["deadline"] - time.monotonic()))
        await self.broadcast({"type": "alert", **a})

    async def start_countdown(self, reason: str, source: str) -> None:
        if self.alert["state"] in ("countdown", "sent"):
            return
        if self.source == "replay":
            source = "sim"
        self.alert = self._new_alert("countdown", reason, source)
        self.alert["deadline"] = time.monotonic() + COUNTDOWN_S
        await self.board({"cmd": "mode", "value": "sim"} if source == "sim" else {"cmd": "mode", "value": "live"})
        await self.board({"cmd": "alert", "value": "countdown", "seconds": COUNTDOWN_S})
        await self.note("alert", f"Countdown {COUNTDOWN_S} s: {reason}. Tap = I'm OK", alert_source=source)
        await self._publish_alert()

    async def send_alert(self, reason: str, source: str) -> None:
        if self.alert["state"] == "sent":
            return
        prev_id = self.alert.get("id") if self.alert["state"] == "countdown" else None
        self.alert = self._new_alert("sent", reason, source)
        if prev_id:
            self.alert["id"] = prev_id
        # Golden safety rule: only live data may send a real push; never dial anything.
        real_ok = source == "live" and bool(NTFY_TOPIC)
        if source == "sim":
            self.alert["push_note"] = "Simulated: no real alert sent"
        elif not NTFY_TOPIC:
            self.alert["push_note"] = "No caregiver push configured (STEPBEAT_NTFY_TOPIC)"
        else:
            self.alert["push_note"] = "Sending caregiver push..."
        await self.board({"cmd": "alert", "value": "sent"})
        await self.note("alert", f"ALERT: {reason}. {MOCK_CALL}. {self.alert['push_note']}", alert_source=source)
        await self._publish_alert()
        self._log_alert("sent")
        if real_ok:
            asyncio.create_task(self._push(reason))

    async def _push(self, reason: str) -> None:
        body = f"Stepbeat prototype: help requested ({reason}) at {_clock()}. Not a medical device."
        req = urllib.request.Request(f"https://ntfy.sh/{NTFY_TOPIC}", data=body.encode(), method="POST",
                                     headers={"Title": "Stepbeat: help requested", "Priority": "high"})
        try:
            await asyncio.to_thread(lambda: urllib.request.urlopen(req, timeout=10).read())
            note, ok = "Caregiver push sent (ntfy)", True
        except Exception as e:
            note, ok = f"Caregiver push FAILED: {type(e).__name__}", False
        self.alert["push_note"] = note
        self.alert["real_push"] = ok
        await self.note("alert", note)
        await self._publish_alert()

    async def cancel_alert(self, by: str) -> None:
        if self.alert["state"] != "countdown":
            return
        self.alert["state"] = "cancelled"
        self.alert["cancelled_by"] = by
        self.alert["deadline"] = None
        await self.board({"cmd": "alert", "value": "cancelled"})
        await self.note("alert", f"Alert cancelled: {by}", alert_source=self.alert["source"])
        await self._publish_alert()
        self._log_alert("cancelled")
        self.cue_since = time.monotonic() if self.cue_since is not None else None   # restart the clock
        asyncio.create_task(self._clear_later(self.alert["id"], 3))

    async def _clear_later(self, alert_id: int, delay: float) -> None:
        await asyncio.sleep(delay)
        if self.alert.get("id") == alert_id and self.alert["state"] == "cancelled":
            await self.clear_alert()

    async def clear_alert(self) -> None:
        was = self.alert["state"]
        self.alert = {"state": "none"}
        await self.board({"cmd": "alert", "value": "none"})
        if self.source == "live":
            await self.board({"cmd": "mode", "value": "live"})
        if was == "sent":
            await self.note("alert", "Alert resolved (dashboard)")
        await self._publish_alert()

    def _log_alert(self, outcome: str) -> None:
        row = {k: v for k, v in self.alert.items() if k not in ("started_mono", "deadline")}
        row.update(outcome=outcome, logged=datetime.now().isoformat(timespec="seconds"))
        try:
            ALERT_LOG.parent.mkdir(exist_ok=True)
            with ALERT_LOG.open("a") as f:
                f.write(json.dumps(row) + "\n")
        except OSError:
            pass

    # ---------- background loops ----------
    async def tick(self) -> None:
        """Escalation timer + status, every 0.5 s."""
        n = 0
        while True:
            await asyncio.sleep(0.5)
            now = time.monotonic()
            if self.paused_until is not None and now >= self.paused_until:
                await self.end_pause(f"{self.pause_s:.0f} s pause over")
            if self.cue_off_since is not None and now - self.cue_off_since > EPISODE_GAP_S:
                self.cue_since = self.cue_off_since = None              # freeze episode over
                if self.alert["state"] == "countdown" and self.alert.get("reason", "").startswith("freeze"):
                    await self.cancel_alert("walking again")
            if self.cue_since is not None and self.det_cue and self.alert["state"] == "none":
                lasted = now - self.cue_since
                if lasted > self.escalate_s:
                    await self.start_countdown(f"freeze lasting {lasted:.0f} s", self.source_tag())
            if self.alert["state"] == "countdown":
                if now >= self.alert["deadline"]:
                    await self.send_alert(self.alert["reason"], self.alert["source"])
                else:
                    await self._publish_alert()
            n += 1
            if n % 2 == 0:
                await self.broadcast({"type": "status", **self.status(), "source": self.source})

    async def board_sync(self) -> None:
        """When the board (re)connects, tell it the current mode/speaker/cue/state/alert."""
        while True:
            await self.link.connected.wait()
            await self.note("board", f"Board connected ({BOARD_URL})")
            self.last_seq = None
            await self.board({"cmd": "speaker", "enabled": self.speaker})
            sim = self.source == "replay" or self.alert.get("source") == "sim"
            await self.board({"cmd": "mode", "value": "sim" if sim else "live"})
            await self.board({"cmd": "state", "value": self.board_state})
            if self.cue_out:
                await self.board({"cmd": "cue_on", "bpm": self.bpm})
            if self.alert["state"] in ("countdown", "sent"):
                left = max(1, round((self.alert.get("deadline") or 0) - time.monotonic()))
                await self.board({"cmd": "alert", "value": self.alert["state"], "seconds": left})
            while self.link.connected.is_set():
                await asyncio.sleep(0.5)
            await self.note("board", "Board disconnected; reconnecting")
            if self.source == "live":
                self.detector.reset()

    # ---------- dashboard commands ----------
    async def on_dashboard(self, msg: dict[str, Any]) -> None:
        cmd = msg.get("cmd")
        if cmd == "replay":
            clip = msg.get("clip") or pick_clip(msg.get("subject"), msg.get("kind", "freeze"), msg.get("index"))
            await self.start_sim(clip, "dashboard")
        elif cmd == "stop_sim":
            await self.stop_sim("stopped on the dashboard")
        elif cmd == "demo_mode":
            self.demo_mode = bool(msg.get("on"))
            await self.note("demo", f"Demo mode {'ON: triple tap injects a real patient freeze' if self.demo_mode else 'OFF'}")
            await self.broadcast({"type": "settings", "demo_mode": self.demo_mode})
        elif cmd == "speaker":
            self.speaker = bool(msg.get("on"))
            await self.board({"cmd": "speaker", "enabled": self.speaker})
            await self.broadcast({"type": "settings", "speaker": self.speaker})
        elif cmd == "bpm":
            self.bpm = int(min(140, max(60, int(msg.get("value", DEFAULT_BPM)))))
            if self.cue_out:
                await self.board({"cmd": "cue_on", "bpm": self.bpm})
            await self.broadcast({"type": "settings", "bpm": self.bpm})
        elif cmd == "escalate_s":
            self.escalate_s = float(min(120, max(5, float(msg.get("value", ESCALATE_S)))))
            await self.note("demo", f"Escalate after a freeze of {self.escalate_s:.0f} s")
            await self.broadcast({"type": "settings", "escalate_s": self.escalate_s})
        elif cmd == "pause_s":
            self.pause_s = float(min(120, max(2, float(msg.get("value", PAUSE_S)))))
            await self.note("demo", f"Wearer tap pauses automatic cues for {self.pause_s:.0f} s")
            await self.broadcast({"type": "settings", "pause_s": self.pause_s})
        elif cmd == "wearer_tap":
            await self.on_board_event("manual_cue", origin="dashboard")
        elif cmd == "manual_cue":
            self.manual_cue = bool(msg.get("on"))
            await self.note("cue", f"Manual beat {'ON' if self.manual_cue else 'OFF'} (dashboard)")
            await self.update_cue()
        elif cmd == "simulate_fall":
            await self.note("fall", "Simulated fall (dashboard button, no sensor data)")
            await self.start_countdown("fall (simulated)", "sim")
        elif cmd == "sos":
            src = "sim" if msg.get("sim", True) else "live"
            await self.send_alert("SOS (dashboard test button)", src)
        elif cmd == "cancel_alert":
            await self.cancel_alert("cancelled on the dashboard")
        elif cmd == "clear_alert":
            await self.clear_alert()


hub = Hub()


@contextlib.asynccontextmanager
async def lifespan(_: FastAPI):
    tasks = [asyncio.create_task(hub.tick())]
    if NO_BOARD:
        print("[server] STEPBEAT_NO_BOARD=1: not connecting to the board (replay only)")
    else:
        tasks.append(asyncio.create_task(hub.link.run(hub.on_board_imu, hub.on_board_event)))
        tasks.append(asyncio.create_task(hub.board_sync()))
    print(f"[server] detector: {hub.detector.kind} (threshold {hub.detector.threshold}); "
          f"push: {'ntfy configured' if NTFY_TOPIC else 'off'}; dashboard: http://localhost:8000/", flush=True)
    yield
    for t in tasks:
        t.cancel()


# Telemetry off: FastAPI 0.165 + the opentelemetry-api the Atech SDK pulls in crash on every request.
app = FastAPI(title="Stepbeat", lifespan=lifespan, telemetry={"tracing": False, "metrics": False, "logs": False})


@app.websocket("/ws/dashboard")
async def ws_dashboard(ws: WebSocket) -> None:
    await ws.accept()
    hub.dashboards.add(ws)
    await ws.send_text(json.dumps(hub.snapshot()))
    try:
        while True:
            msg = json.loads(await ws.receive_text())
            await hub.on_dashboard(msg)
    except WebSocketDisconnect:
        pass
    finally:
        hub.dashboards.discard(ws)


@app.post("/api/replay")
async def api_replay(body: dict[str, Any]) -> dict[str, Any]:
    """Start a replay (used by `python -m server.replay`)."""
    clip = body.get("clip") or pick_clip(body.get("subject"), body.get("kind", "freeze"), body.get("index"))
    await hub.start_sim(clip, "CLI")
    return {"ok": True, "label": clip_label(clip), "clip": clip}


@app.get("/api/clips")
async def api_clips() -> list[dict[str, Any]]:
    """All real walk -> freeze -> walk clips in Daphnet."""
    return await asyncio.to_thread(all_clips)


@app.get("/api/state")
async def api_state() -> dict[str, Any]:
    return hub.snapshot()


app.mount("/", StaticFiles(directory=DASHBOARD, html=True), name="dashboard")

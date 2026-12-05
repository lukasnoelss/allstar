# CLAUDE.md: Stepbeat

Fixathon hackathon project (24h, Track 2: Atech). Read PLAN.md before doing anything and work milestone by milestone.

## What we're building
A wearable that detects **freezing of gait** in people with Parkinson's and plays a **rhythmic beat** (in the user's AirPods, with the Atech speaker as fallback) until they walk again.

Atech IMU on a lower-back belt clip → WiFi → laptop runs the detection model → beat plays.
**Update 2026-12-04: the device is worn on the ANKLE, not the belt** (ankle detects ~2.5x more freezes; see docs/results.md). Train and run on Daphnet's ankle sensor.
**Update 2026-12-05: the device goes in the trouser SIDE POCKET** (team decision). Model = Daphnet **thigh** sensor (`models/fog_thigh.joblib`, `ml/live.py` `SENSOR = "thigh"`): at ~25 false beats/h a beat starts for 51% of freezes (playing during 63%), about as good as the ankle and far better than the belt; weaker at ~10/h. Button and screen are within hand reach. Twente data is ankle-only, so it does not train the pocket model.

## Two Claude sessions work in parallel (2026-12-04)
- **ML session** owns `ml/`, `models/`, `docs/results.md`, `firmware/`.
- **Server/dashboard session (Phase 3)** owns `server/` (except `server/board_link.py`, shared: don't change its API), `dashboard/`.
- **The only interface between them is `ml/live.py`** (`LiveDetector`, `daphnet_batches`, `find_freeze_clips`). The server imports it and never re-implements features or thresholds. Ask the user before changing its API.
- `PLAN.md` / `CLAUDE.md`: append only, small edits, re-read right before editing (the other session may have changed them).
- Commit only your own paths (`git add <your paths>`), never `git add -A`; pull/rebase before pushing.
- **`ml/live.py` additions (ML session, backward compatible):** the trained model `models/fog_ankle.joblib` now exists and `LiveDetector()` loads it automatically. **For REPLAY of Daphnet patient S use `LiveDetector(holdout_subject=S)`**: scored by a model trained without S (golden rule 3). `budget=10|25|50` picks the false-beats-per-hour threshold (default ~25).

## Golden rules
1. **The demo loop must always work.** IMU → detection → beat. Never break the main branch; commit only when the loop still runs.
2. **Baseline first, model second.** The freeze-index rule (`ml/baseline.py`) is the fallback detector. The ML model must beat it on the same evaluation before it replaces it.
3. **Honest evaluation only.** Evaluate leave-one-subject-out on Daphnet. Never report numbers from windows of a subject that was in the training set. Never present simulated or acted data as patient data.
4. **Same preprocessing everywhere.** Training (Daphnet) and live (Atech) data go through the *same* functions in `ml/features.py`: resample to 64 Hz, units in g, 2 s windows. If live and training preprocessing differ, the model is wrong.
5. **Orientation-robust features.** The Atech board won't be mounted exactly like the Daphnet sensor. Prefer acceleration magnitude and orientation-invariant features over raw axes.
6. **Not a medical device.** No UI text or README claims diagnosis or treatment. Use "prototype" and "assistive".
7. **Secrets** only via env vars, never committed.

## Demo modes
- **Live:** board on the body → server → detector → beat. Used to show walking and normal stops with no false beat.
- **Replay (main freeze demo):** `server/replay.py` plays a real Daphnet patient freeze through the *same* pipeline. The real Atech board and the AirPods still react. The dashboard must clearly label it "Replay: real patient recording".

## Device ↔ server protocol (JSON, do not change without updating firmware)
- Board → server: `{"type":"imu","rate_hz":N,"t":[...],"ax":[...],"ay":[...],"az":[...]}` every ~100 ms
- Board → server: `{"type":"event","event":"manual_cue"}` / `"manual_cue_off"`
- Server → board: `{"cmd":"cue_on","bpm":100}`, `{"cmd":"cue_off"}`, `{"cmd":"speaker","enabled":true|false}`, `{"cmd":"state","value":"walking"|"freeze"|"cue"}`
- Board → server (safety/demo, added 2026-12-04): `{"type":"event","event":"sos"}`, `"sos_cancel"`, `"demo_freeze"`
- Server → board (safety/demo): `{"cmd":"alert","value":"countdown"|"sent"|"cancelled"|"none","seconds":N}`, `{"cmd":"mode","value":"live"|"sim"}`
- Safety: never dial a real emergency number; simulated data (`source = sim`) can never send a real alert. See PLAN.md "Safety button and demo trigger".
- **As built (2026-12-04, firmware/stepbeat):** IMU message is `{"type":"imu","seq":N,"rate_hz":~50,"dropped":N,"t":[ms x5],"ax":[g x5],"ay":[...],"az":[...],"gz":[deg/s x5],"pitch":deg,"roll":deg,"tilt":deg}`, ~every 100 ms, only NEW readings (~50 Hz; the IMU driver refreshes every ~20 ms). Use `seq` to detect lost batches.
- **Transport as built:** the **board serves** the WebSocket at `ws://atech-58b0d8.local:81` and the laptop connects as a client (`server/board_link.py`, `BoardLink`); this replaces the `ws://<laptop>:8000/ws/device` line below. The laptop's dashboard WebSocket stays on the laptop.
- Transport: WebSocket `ws://<laptop>:8000/ws/device`, USB serial (same JSON, one message per line) as fallback.

## Repo layout
```
firmware/   Atech board code (IMU stream, speaker, button, LEDs, microSD log)
ml/         Daphnet loading, features, baseline, model training, evaluation
server/     FastAPI + WebSocket: receives IMU, runs detector, sends cue, serves dashboard
dashboard/  Static HTML/JS: live signal, freeze log, Web Audio metronome (AirPods)
data/       Downloaded datasets and recordings (gitignored, except small samples)
models/     Trained model files (small ones committed)
docs/       Results, figures, pitch material
```

## Stack
- **Hardware:** Atech ESP32-S3 motherboard, Orientation Sensor (6-axis IMU), Speaker, Button, LED Grid, microSD. Use the Atech MCP / docs (https://atech.dev/docs, https://atech.dev/mcp) for module APIs. Don't guess APIs; look them up.
- **ML:** Python 3.11, numpy, scipy, pandas, scikit-learn (HistGradientBoosting), optional PyTorch for a small 1D CNN, `ucimlrepo` for Daphnet.
- **Server:** FastAPI, uvicorn, websockets, joblib.
- **Dashboard:** plain HTML + JS, canvas for the live plot, Web Audio API for the beat.

## Commands (keep up to date)
- Setup: `python -m venv .venv && source .venv/bin/activate && pip install -r requirements.txt`
- Train and evaluate: `python -m ml.train --sensor trunk` / `python -m ml.evaluate --sensor trunk`
- Server: `uvicorn server.main:app --host 0.0.0.0 --port 8000`
- Dashboard: open `http://localhost:8000/`
- Replay Daphnet through the live pipeline (no hardware): `python -m server.replay --subject S01`
- Server without the board (replay only): `STEPBEAT_NO_BOARD=1 uvicorn server.main:app --port 8000`; replay from the dashboard or `python -m server.replay` (`--list`, `--offline`). Env: `STEPBEAT_BOARD_URL`, `STEPBEAT_NTFY_TOPIC` (caregiver push, live data only), `STEPBEAT_ESCALATE_S` (default 30).

## Style
- Small, readable modules; type hints; docstrings on public functions.
- Every script prints what it's doing and where it wrote output.
- Put result numbers and plots in `docs/results.md` as soon as you have them; the pitch needs them.

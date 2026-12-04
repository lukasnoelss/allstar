# CLAUDE.md: Stepbeat

Fixathon hackathon project (24h, Track 2: Atech). Read PLAN.md before doing anything and work milestone by milestone.

## What we're building
A wearable that detects **freezing of gait** in people with Parkinson's and plays a **rhythmic beat** (in the user's AirPods, with the Atech speaker as fallback) until they walk again.

Atech IMU on a lower-back belt clip → WiFi → laptop runs the detection model → beat plays.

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

## Style
- Small, readable modules; type hints; docstrings on public functions.
- Every script prints what it's doing and where it wrote output.
- Put result numbers and plots in `docs/results.md` as soon as you have them; the pitch needs them.

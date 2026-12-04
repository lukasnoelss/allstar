# PLAN.md: Stepbeat implementation plan

> For Claude Code and the team. Work top to bottom. Every milestone ends with a check that must pass before moving on.

## 0. Goal and demo
**One sentence:** a lower-back motion sensor detects a Parkinson's freeze and starts a beat in the user's earbuds until they walk again.

**The demo the jury sees (in the video), in three parts:**
1. **Live (≈15 s):** a teammate wears the belt clip, walks, then stops normally (traffic light, queue). The real sensor signal shows on the dashboard, and **no beat plays**. This proves the hardware works and shows the stop-vs-freeze case.
2. **Simulated freeze on the computer (≈30 s):** the laptop replays a **real patient freeze from Daphnet** through the exact live pipeline. The model detects it, and the **real hardware reacts**: beat in the AirPods or Atech speaker, LEDs change, and the freeze is logged. Nobody has to act out a freeze.
3. **Results slide:** freezes caught on unseen patients (leave-one-subject-out), median detection delay, model vs. baseline, and false beats in our everyday-stop tests.

Say it plainly in the video: "The freeze is a real patient recording, played through our live system."

## 1. Architecture
```
[Atech board on belt clip]
  IMU ~50–100 Hz ──WiFi WebSocket──▶ [server/ on laptop]
  Speaker  ◀── "cue_on/cue_off" ───   resample → window → features → detector
  LEDs     ◀── state                   │
  Button ──▶ manual cue                ├─▶ dashboard (browser): live plot, log, Web Audio beat → AirPods
  microSD: local freeze log            └─▶ freeze log (CSV)
```
- **Fallback transport:** USB serial, if WiFi is unreliable at the venue.
- **Fallback detector:** the baseline rule, if the model misbehaves live.
- **Fallback audio:** the Atech speaker, if AirPods are unavailable.

## 2. Data: Daphnet freezing of gait
- **Source:** UCI ML repository, dataset id 245 (`from ucimlrepo import fetch_ucirepo`), or download the zip from the UCI page. If UCI is slow, download once and keep it in `data/daphnet/`.
- **Contents:** 10 Parkinson's patients, 3 accelerometers (ankle/shank, thigh, trunk/lower back), 64 Hz, units in mg.
- **Labels:** 0 = not part of the experiment (drop these), 1 = no freeze, 2 = freeze.
- **Our sensor:** **trunk** (matches the lower-back clip). Also train **ankle** for the placement comparison.
- **Note:** some subjects have no freezes. Handle them in leave-one-subject-out evaluation: report them separately or skip them, and document which.

## 3. Milestones

### M0: Repo and setup (≈30 min)
- [x] Python virtualenv at `.venv` (Homebrew Python blocks system-wide `pip install` under PEP 668, and there is no bare `pip` on the Mac; always use the venv).
  - Everyone, once: `python3 -m venv .venv && source .venv/bin/activate`
  - Every new terminal: `source .venv/bin/activate`
- [x] Install the **Atech SDK**: `pip install atech` → v1.0.0a16 (**alpha**). It's the Python SDK for Atech motherboards: component catalog, codegen, build, flash and runtime control. Pulls in PlatformIO (firmware build/flash), pyserial (USB serial fallback), pydantic, pyyaml, jinja2.
- [ ] Pin it in `requirements.txt` as `atech==1.0.0a16` so the whole team gets the same alpha build (an alpha can change its API between releases).
- [ ] Smoke test: `python -c "import atech"` works, and the board shows up over USB.
- [ ] Create the layout from CLAUDE.md, `requirements.txt`, `.gitignore` (data/, .venv/), README with run commands.
  - [x] `.gitignore` done: venv/caches, secrets (`.env`, `firmware/**/secrets.h`), `data/*` except `data/samples/`, model scratch, PlatformIO/firmware build output, OS/editor files.
- [ ] `ml/data.py`: load Daphnet into a tidy DataFrame (`subject, t, ankle_xyz, thigh_xyz, trunk_xyz, label`), drop label 0, convert mg → g.
- **Check:** script prints rows per subject and freeze percentage per subject.

### M1: Features and baseline (≈1.5 h)
- [ ] `ml/features.py`
  - `resample(signal, fs_in, fs_out=64)`
  - `windows(x, fs=64, win_s=2.0, step_s=0.25)` → window array plus label = freeze if ≥50% of samples are freezes.
  - Features per window, computed on acceleration **magnitude** (and per-axis as extras): mean, std, energy, dominant frequency, band power 0.5–3 Hz ("locomotion band"), band power 3–8 Hz ("freeze band"), **freeze index** = freeze-band power / locomotion-band power, cadence estimate.
- [ ] `ml/baseline.py`: freeze if freeze index > threshold and total power > min power (so standing still isn't a freeze). Tune the threshold on training subjects only.
- **Check:** baseline sensitivity and specificity for the trunk sensor, printed per subject.

### M2: Model and honest evaluation (≈2.5 h)
- [ ] `ml/train.py`: HistGradientBoostingClassifier on the window features, with class weights (freezes are rare). Save to `models/fog_<sensor>.joblib` with the feature list and threshold.
- [ ] `ml/evaluate.py`: leave-one-subject-out. Metrics per subject and overall:
  - sensitivity (freezes caught), specificity
  - F1
  - **detection delay** (time from freeze onset to first positive window)
  - **false alarms per hour** of walking
- [ ] Post-processing: require 2 consecutive positive windows to start a cue; stop after 2 s of no freeze (smoothing reduces false beats).
- [ ] Compare **model vs. baseline** and **trunk vs. ankle**. Write a table and one plot to `docs/results.md`.
- [ ] Stretch: small 1D CNN on raw windows (PyTorch); keep it only if it beats gradient boosting.
- **Check:** `docs/results.md` contains the comparison table. These numbers go in the pitch.

### M3: Firmware: Atech IMU stream (in parallel with M1–M2, ≈2 h)
- [ ] Look up the Orientation Sensor, Speaker, Button, LED Grid and microSD APIs in the Atech docs/MCP.
- [x] **Connection test passed (hardware confirmed by eye and ear):** `firmware/hello_board/` on the 14-port board, LED Grid in port 1, Speaker in ports 13+14, USB at `/dev/cu.usbmodem101`. `atech upload firmware/hello_board` then `python firmware/hello_board/test_board.py`: LEDs red→green→blue and a 4-note melody, all actions confirmed. ESP32 toolchain is downloaded (first build ≈90 s; later builds are seconds). Always `source .venv/bin/activate` first, or `atech build` can't find PlatformIO.
- [ ] Use the `atech` SDK (installed in M0) for the board workflow: catalog lookup of the components above → codegen → build → flash (PlatformIO underneath). Note the exact commands in the README so anyone on the team can reflash.
- [ ] Read the IMU at the highest stable rate (target ≥50 Hz). **Measure the actual rate** and report it.
- [ ] Send batched samples over WiFi WebSocket to the server: `{"t":[...], "ax":[...], "ay":[...], "az":[...]}` every ~100 ms. USB serial as fallback.
- [ ] Receive `{"cmd":"cue_on","bpm":100}` / `{"cmd":"cue_off"}` → speaker metronome (when the fallback is enabled) and LED state (green walking, red freeze, blue cue).
- [ ] Button press → send `{"event":"manual_cue"}`.
- [ ] Log freeze events to microSD.
- **Check:** the server prints incoming samples with the measured rate; the speaker beeps on command.

### M4: Server and live pipeline (≈2 h)
- [ ] `server/main.py`: FastAPI with `/ws/device` (board), `/ws/dashboard` (browser) and static dashboard files.
- [ ] Ring buffer → resample to 64 Hz → the **same** `ml/features.py` → detector (model, or baseline via a flag) → smoothing → state machine `WALKING → FREEZE → CUE → WALKING`.
- [ ] Cue logic: start the beat on freeze; stop after 2 s of walking or a 30 s max; tempo = the user's recent cadence if known, else 100 BPM (configurable).
- [ ] `server/replay.py`: **the computer-simulated freeze for the demo.** Streams a Daphnet recording (chosen subject, sensor and start time) through the exact live pipeline in real time, as if it came from the board.
  - Same path as live data: resample → features → detector → state machine → cue.
  - **The real hardware still reacts:** cue commands go to the connected Atech board (speaker/LEDs) and to the dashboard (AirPods beat).
  - Dashboard shows a "Replay: Daphnet S0X (real patient recording)" badge and the expert label next to the detector, so the jury sees detection vs. ground truth.
  - `--clip` option: cut short demo clips (about 10 s walking → freeze → walking) and save a list of good clips in `docs/demo_clips.md`.
- [ ] Log events to `data/log.csv` (start, end, duration, detector, cued, source = live/replay).
- **Check:** replaying a subject triggers cues around labelled freezes, and the Atech board beeps/lights during replay.

### M5: Dashboard and AirPods beat (≈1.5 h)
- [ ] `dashboard/index.html`: live acceleration plot, detector score with threshold line, state badge, freeze log table, "Start" button (unlocks audio; needed on iPhone/Safari).
- [ ] Web Audio metronome (short click at the BPM) through the laptop's audio output → AirPods. Volume slider.
- [ ] Toggles: detector (model/baseline), audio output (AirPods/Atech speaker), BPM.
- [ ] Measure audio latency roughly and note it.
- **Check:** with the board on your body, an acted freeze starts the beat in the AirPods.

### M5b: Everyday-stop test, the "traffic light" problem (≈1 h, needs M3 + M4)
Goal: prove the device doesn't play the beat when someone simply stops.
- [ ] `server/record.py`: record labelled sessions from the Atech board to `data/negatives/<activity>_<n>.csv`.
- [ ] Record with the belt clip on (healthy teammates, so every recording should give **zero** beats), about 5 each:
  - stopping at a pretend traffic light (10–20 s)
  - standing in a queue, shifting weight
  - turning around on the spot
  - sitting down and standing up
  - bending down (tying a shoe)
  - walking normally for 2 min (false alarms per hour)
- [ ] `ml/eval_negatives.py`: run detector + smoothing on all recordings; report false beats per activity and per hour of walking. Write to `docs/results.md`.
- [ ] If an activity causes false beats, tune the minimum-energy threshold and smoothing, then re-check the Daphnet results so detection doesn't drop.
- [ ] Note in results: akinetic freezes (completely still) can't be told apart from standing by motion alone. That's covered by the manual button.
- **Check:** a table "activity → recordings → false beats" in `docs/results.md`.

### M6: Hardware polish (≈1 h, stretch)
- [ ] Belt clip case (Atech Atelier or tape and velcro). Fixed orientation, battery attached.
- [ ] Stretch: baseline rule running on the board itself → offline mode for the speaker cue.

### M7: Video and pitch (start filming early; ≈3 h total)
- [ ] Problem: freezing explained in 20 s, with a source on screen.
- [ ] Science: "internal drummer" explanation, one simple graphic.
- [ ] Demo, part 1 (live): teammate walks and stops at a "traffic light", no beat. Film from two angles plus a screen recording.
- [ ] Demo, part 2 (computer-simulated freeze): screen recording of the replay with the "real patient recording" badge, plus a camera shot of the Atech board and AirPods reacting at the same moment.
- [ ] Results: freezes caught on unseen patients, median delay, model vs. baseline, trunk vs. ankle, and the everyday-stop false-beat table.
- [ ] Impact and path forward: discreet, cheap, earbuds people already own, assistive-device funding, vibration option, clinical pilot.
- [ ] Letter of intent (Parkinsonförbundet or a rehab clinic), if received.
- [ ] Caveats said out loud: prototype; the freeze in the demo is a replayed patient recording; numbers from Daphnet; completely still freezes need the button.

## 4. 24-hour schedule (adjust to team size)
| Hours | Person A (ML) | Person B (hardware) | Person C (server/dashboard) | Person D (story/video) |
|---|---|---|---|---|
| 0–2 | M0, M1 | M3 start: IMU read | M4 skeleton, replay | Outreach, shot list, problem shots |
| 2–6 | M1, M2 | M3: WiFi stream, speaker | M4 pipeline with baseline | Science graphic, B-roll |
| 6–10 | M2 eval, results | M3 done, M6 case | M5 dashboard + audio | Script, slides |
| 10–14 | Integrate model into M4 | End-to-end test on body, record M5b stops | Replay demo mode, end-to-end test | Film live part (take 1) |
| 14–18 | Tune threshold/smoothing | Robustness, battery | Bug fixes, logs | Results slide, edit |
| 18–22 | Freeze code | Backup demo setup | Freeze code | Film final demo, edit |
| 22–24 | Help video | Help video | Help video | Export and submit |

**Hard rule:** feature freeze at hour 18. After that, only bug fixes and the video.

## 5. Risks and fallbacks
| Risk | Fallback |
|---|---|
| Atech IMU rate too low or unstable | Resample; if under ~30 Hz, raise the window to 3 s and note it |
| WiFi at the venue | USB serial; laptop hotspot |
| Model worse than baseline live | Flag to baseline; present the model results from Daphnet |
| Mounting differs from Daphnet | Magnitude/orientation-invariant features; a quick calibration walk |
| AirPods latency or pairing issues | Atech speaker |
| Daphnet download blocked | Download beforehand; keep a copy on a USB stick |
| `atech` SDK is alpha (1.0.0a16): breaking changes or bugs | Pin the version; flash a known-good firmware early and keep the build output; PlatformIO directly as a backup build/flash path |
| First PlatformIO build is slow (downloads toolchains) | Run one build/flash in M0 so toolchains are cached before the clock matters; do it on venue WiFi early or at home |

## 6. Done means
- [ ] Live on a body: walking and normal stops show on the dashboard with no false beat.
- [ ] Replay of a real Daphnet freeze triggers the beat in the AirPods and on the Atech board within about 1 s.
- [ ] `docs/results.md` has the honest leave-one-subject-out results (model vs. baseline, trunk vs. ankle) and the everyday-stop false-beat table.
- [ ] Video submitted, covering every judging criterion.

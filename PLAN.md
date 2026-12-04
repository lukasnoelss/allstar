# PLAN.md: Stepbeat (simplified, the one we execute)

> The full detailed plan (every milestone, schedule, M5b test protocol) is kept in `docs/PLAN_detailed.md`. This page is the short version: what we build, in what order, and what we cut if time runs out.

## The pitch in one line
A small wearable on the lower back detects a Parkinson's **freeze of gait** and plays a **beat in the user's AirPods** until they walk again, with a live dashboard showing exactly what the device sees and decides.

## How we win
1. **It works live on a person**: battery-powered, no cable, walking across the room.
2. **Real science, honest numbers**: model trained on real patient data (Daphnet), tested on patients it never saw.
3. **The dashboard makes it visible**: judges watch the gait frequency, the freeze score, each decision, and the beat going to the AirPods, in real time.
4. **Polished hardware**: small board, screen, LEDs, clipped to a belt.

## Hardware

| Part | Job |
|---|---|
| Atech small board (ESP32-S3, WiFi) | reads sensor, streams over WiFi, shows state |
| **Orientation sensor** (`icm40608`, accel + gyro, 100 Hz) | the gait signal |
| **Screen** (`st7735_tft`, 160×80) | on-body status: WALKING / FREEZE / CUE, BPM, WiFi ok |
| **LED grid** (`neopixel`) | glanceable state: green walking, red freeze, blue cue |
| **Speaker** (`speaker`) | backup beat if AirPods fail |
| Power bank (USB-C) | makes it wearable |
| **AirPods** paired to the laptop (or a phone) | primary beat |

| **Button** (`button`, V2 has an RGB light) | safety (SOS), manual cue, demo trigger: see "Safety button" below |
| **USB-C module** (power from the power bank) | sits in **port 10**, which the SDK reserves for it; no `project.yaml` entry |

### 10-port layout (proposed, 7 module slots + USB-C)
| Port | Module | Face | Why |
|---|---|---|---|
| 1+2 | Screen | front (outward) | wearer and judges can read it |
| 3 | Button | front | reachable by the wearer's hand |
| 4+5 | Speaker | front | sound not muffled by the body |
| 6 | LED grid | front | visible |
| 7 | Orientation sensor | back (toward the body) | doesn't need to be seen; magnitude features don't care about orientation |
| 8, 9 | free | back | spare |
| 10 | USB-C module | — | power bank in |
- [x] **Layout confirmed on hardware (2026-12-04):** `firmware/stepbeat/project.yaml` flashed with the SDK's default feedback. Sensor answered on port 7 (`atech check`), and screen, button, speaker and LED grid confirmed by eye and ear. Board on USB at `/dev/cu.usbmodem1101`.

_(Earlier note, before the button was added:)_ **Slots: screen 2 + speaker 2 + sensor 1 + LEDs 1 = 6.** That fits the 8-port (40×40 mm) or the 10-port front face.
- [ ] Confirm which board we have and which port each module is in (don't guess; run `atech view` and compare).

**Facts that shape the design (checked in the SDK):**
- The ESP32-S3 has **no classic Bluetooth**, so it **cannot** stream audio to AirPods. The AirPods pair with the laptop (or a phone) and the dashboard plays the beat with Web Audio. The board only sends data.
- The SDK's sensor is a **6-axis IMU** (accelerometer ±2 g, gyroscope, read 100 times a second); there's no 9-axis/magnetometer driver. That's fine: Daphnet is accelerometer-only, and we use acceleration magnitude.
- The SDK only talks over USB. **WiFi streaming is our own code** (`WiFi.h` + a WebSocket library in `project.yaml` `libraries:`).
- Bluetooth range: the wearer stays within ~10 m of whatever the AirPods are paired to. For the demo, that's the laptop. Stretch: a phone in the wearer's pocket opens the dashboard's listen page and plays the beat itself.

## Safety button and demo trigger (designed 2026-12-04)

**Key idea: a freeze is not an emergency.** People with Parkinson's can freeze many times a day, so calling 112/911 on every freeze would be wrong and would get the device switched off. We escalate only when something looks really wrong, always give the wearer a chance to cancel, and **never dial a real emergency number in a prototype**.

### Button presses (one button, presses that can't be confused)
| Press | Action | Why this press |
|---|---|---|
| **Single tap** | Manual beat on/off (`manual_cue` / `manual_cue_off`) | Most common action; covers completely still freezes, which motion can't detect |
| **Long press (2 s)** | **SOS**: ask for help now | Hard to trigger by accident (tremor makes short presses, not 2 s holds) |
| **Tap during a countdown** | Cancel the alert ("I'm OK") | One simple, obvious action |
| **Triple tap** | **Demo trigger** (only in demo mode, see below) | Deliberate, and does nothing in normal use |

### Escalation ladder (automatic)
1. **Freeze detected** → beat in the AirPods, screen "FREEZE: beat on", LEDs blue. No alert.
2. **Freeze lasts > 30 s, or a fall is detected** (impact > ~2 g plus a big tilt change, then stillness) → **countdown 15 s**: screen "Need help? Tap = I'm OK", button flashes red, speaker chirps every second.
3. **No tap before it ends, or SOS long press** → **alert sent**: dashboard full-screen red alert ("Help requested: freeze 34 s / fall, time, last state"), plus a push notification to a caregiver's phone (e.g. ntfy.sh, free and quick to set up). Screen "Help is being contacted", button solid red.
4. **In the prototype the "call 112/911" step is a mock**: the dashboard shows "Would call 112 here (prototype: not dialled)". A real product would go through a certified alarm service or the paired phone. Say this plainly in the pitch.

### Demo trigger: "what happens live" (the simulation safeguard)
Goal: a teammate wears the belt, stands still, presses the button, and the **whole real system** reacts as if a real patient froze: board screen, LEDs, AirPods beat, dashboard, decision log. No acting.
- **Triple tap** → server injects a **real Daphnet patient freeze clip** into the live pipeline in place of the sensor data for ~20 s, then switches back to live automatically.
- **Safeguards:**
  - Works **only when demo mode is on** (a dashboard toggle, off by default). In normal mode a triple tap does nothing.
  - **Always labelled**: screen shows "SIMULATION", dashboard shows the badge "Simulated: real patient recording S0X", log rows get `source = sim`. (Golden rule 3: never present simulated data as live.)
  - **Simulated freezes can never send a real alert.** The escalation ladder runs, so judges can see the countdown, but the final step is always the mock, even if caregiver push is set up.
  - **Escape hatch**: a single tap, or the dashboard "Stop simulation" button, ends it at once.
  - Optional second demo clip: "freeze lasting 35 s" to show the full ladder up to the alert.
- Also on the dashboard: buttons "Simulate freeze" and "Simulate fall", same pipeline, same labels, for when no one is wearing the device.

## Atech SDK features we should use (researched in the SDK source, 1.0.0a16)

| Feature | What it gives us | How |
|---|---|---|
| **Saved WiFi + OTA** (`ota: [wifi]` or `ota: true`) | The board joins WiFi from credentials saved on the board itself, so **no password in our code**. It reconnects on its own, gets a name (`atech-xxxxxx.local`), and **takes new firmware over WiFi/Bluetooth while it's on the belt**. Bad firmware rolls back automatically. | `atech net wifi <hotspot>` once over USB; our code just checks `WiFi.status()` and opens the WebSocket. `atech upload <dir> --ble` to reflash on the body. |
| **Board discovery** (mDNS) | Find the board on the network without typing IPs. | `atech net scan`; the server can resolve `atech-xxxxxx.local`. |
| **3D models of our exact hardware** (`.glb`: 10-port board, orientation sensor, screen, speaker, LED grid) | **Live 3D twin on the dashboard**: the board model tilts with the real sensor (pitch/roll). Strong visual for judges. | Copy from `.venv/.../atech/view/glb/` into `dashboard/`; three.js (the SDK's own viewer uses it). `atech sim-assets` exports more formats. |
| **IMU helpers** | `getPitch()`, `getRoll()`, `getTiltAngle()`, `getOrientationName()`, `wasShaken()`, `calibrateGyro()`, `setMountRotation()`. The chip samples at 416 Hz–1 kHz internally; the driver caches it at ~100 Hz. | Use tilt for **fall / "sat down" detection** (tilt jumps): fewer false beats. Gyro yaw rate = **turning detection** (turns are a big freeze trigger). |
| **Screen UI kit** (`atech_ui.h`) | `drawHeader`, `drawCard`, `drawProgressBar`, `drawValueRow`, `drawStatusBar`, ready colours (`ATECH_OK`, `ATECH_ALERT`…). | Quick, good-looking status screen: state card, BPM, freeze score bar, WiFi icon. |
| **Timing helpers** (`atech_helpers.h`) | `EveryTimer`, `RisingEdge`, `Debouncer`. | Non-blocking batching every 100 ms and beat timing on the board. |
| **Speaker extras** | RTTTL melodies, chords, and `speaker_play_pcm` (stream real audio, 16 kHz). | Distinct "cue start" / "cue stop" sounds; metronome on the board as backup. |
| **Boot health report** (`atech check`) | Which modules answered, why one failed. | First thing to run when something breaks at the venue. |
| **`MockTransport`** (Python) | Fake board for tests. | Server tests without hardware. |

**Board choice: use the 10-port if we have it, not the 8-port.** The SDK says the 8-port has **no OTA** (4 MB flash, no update slot), and its ports 3–7 are "not yet checked on a board". The 10-port has 8 MB flash, OTA, pin mapping confirmed on hardware, and a ready 3D model. Front face 1–6 fits our 6 slots.

**Honest limits:** the SDK's own protocol (`board.call`, `atech monitor`) runs over USB only. Our WiFi streaming code compiles but is "not checked on a board" by the SDK, so test it early. WiFi OTA was flaky once in their tests; Bluetooth OTA worked (≈170 s for 1.3 MB).

## Architecture
```
 ON THE BODY (power bank)                     LAPTOP                               
 ┌─────────────────────────┐   WiFi       ┌──────────────────────────────┐        
 │ IMU 100 Hz ──batch 100ms├─WebSocket──▶ │ server/ (FastAPI)             │        
 │ Screen: state, BPM      │              │  resample 64 Hz → 2 s windows │        
 │ LEDs:   state colour    │ ◀─cue/state──│  → features → model → decision│        
 │ Speaker: backup beat    │              └──────────┬───────────────────┘        
 └─────────────────────────┘                         │ WebSocket                  
                                          ┌──────────▼───────────────────┐  BT    
                                          │ dashboard/ (browser)          ├──────▶ AirPods
                                          │ live signal + frequency feed  │        
                                          │ freeze score + decisions log  │        
                                          │ "Now playing: beat 100 BPM"   │        
                                          └──────────────────────────────┘        
```
**Network:** use a phone or laptop hotspot, not venue WiFi (venue WiFi often blocks device-to-device traffic). Board and laptop join the same hotspot.

## Phases (do in order; each ends with a check)

### Phase 1: Board streams over WiFi (Hardware person, ≈3 h)
- [x] Laptop ↔ board over USB works (`firmware/hello_board/`: LEDs + speaker confirmed).
- [ ] `firmware/stepbeat/`: sensor + screen + LEDs + speaker in `project.yaml`.
- [ ] Join the hotspot (SSID/password from a gitignored `secrets.h`), connect to `ws://<laptop>:8000/ws/device`, send `{"type":"imu","rate_hz":N,"t":[...],"ax":[...],"ay":[...],"az":[...]}` every 100 ms.
  - Better: add `ota: true` and save the hotspot with `atech net wifi <ssid>` (stored on the board, no `secrets.h` needed, and we can reflash over Bluetooth while it's worn).
- [x] **WiFi streaming works (2026-12-04)**, `firmware/stepbeat/` + `python -m server.board_link [--test-commands]`, on the "Lukas iPhone" hotspot:
  - **~50 new IMU readings/s** (the SDK's IMU driver refreshes every ~20 ms; the board sends only new readings, true timestamps ±10 ms), batches of 5 every ~100 ms, **0 lost batches, 0 repeats**, delivery delay mostly 50–400 ms (peaks ~800 ms).
  - Board **serves** the WebSocket (`ws://atech-58b0d8.local:81`); the laptop connects by name, so a changing laptop IP doesn't matter. First handshake can take ~10 s on the hotspot.
  - **Bluetooth is off** (`ota: [wifi]`): with BLE on, the shared radio gave 2–4 s dropouts, and `WiFi.setSleep(false)` makes the ESP32 abort/reboot-loop. Reflash = USB or `atech upload firmware/stepbeat --wifi`. (The Bluetooth-reflash task above is dropped for this reason.)
  - Network runs in its own FreeRTOS task with queues: a WiFi stall delays data (buffered ~5 s) but never stops sampling.
  - iPhone hotspot: **Maximize Compatibility** on (ESP32 is 2.4 GHz only); Mac must be on the same hotspot.
- [x] All commands verified on the stream (state, cue_on/off, speaker, mode sim, alert countdown/sent). _Still to confirm by eye/ear and button presses: run `python -m server.board_link --test-commands` and tap / triple-tap / hold 2 s._
- [ ] Receive `cue_on` / `cue_off` / `state`: update screen + LEDs; speaker beat when backup audio is on.
- [ ] Screen shows WiFi status, so we can see a connection problem without a laptop.
- [ ] **SDK extras for Phase 1:**
  - [x] Board: **10-port** (`board: 10port`, "Atech 10-Port Double-Sided Medium Board": OTA, 8 MB, tested ports). Decided 2026-12-04.
  - [ ] Record which port each module is in (front face 1–6; doubles fit [1,2], [2,3], [4,5], [5,6], [7,8]; a double never bridges front and back).
  - [ ] `ota: true` in `project.yaml`; first upload over USB saves the OTA key and prints the board name (`atech-xxxxxx`).
  - [ ] `atech net wifi <hotspot>` once over USB; `atech net status` shows it connected with an IP.
  - [ ] Test a **Bluetooth reflash** with the board on the power bank: `atech upload firmware/stepbeat --ble`.
  - [ ] Status screen with `atech_ui.h`: `drawHeader` (Stepbeat + WiFi icon), `drawCard` (WALKING / FREEZE / CUE), `drawProgressBar` (freeze score), `drawValueRow` (BPM). Colours `ATECH_OK` / `ATECH_ALERT`.
  - [ ] `EveryTimer` for the 100 ms batches and screen redraw (never `delay()`).
  - [ ] Add to each batch: `pitch`, `roll`, `tilt` and gyro `gz` (turn rate), so the server can rule out sitting down/falling and detect turns.
  - [ ] `calibrateGyro()` in `setup()` while the board is still.
  - [ ] Speaker sounds: short rising motif = cue start, falling motif = cue stop, `playTone` click = backup metronome.
- [ ] **Button** (port 3): `button.getGesture()` → tap = `manual_cue` toggle, long press = `sos`, triple tap = `demo_freeze`; tap during countdown = `sos_cancel`. `button.setGestureTiming(400, 2000)` for a 2 s long press. Button light: off normally, flashing red during countdown, solid red when alert sent.
- [ ] Handle `{"cmd":"alert","value":"countdown"|"sent"|"cancelled"|"none","seconds":N}` → screen, LEDs, button light, chirp.
- [ ] Screen shows "SIMULATION" whenever the server says the data is simulated (`{"cmd":"mode","value":"live"|"sim"}`).
- **Check:** on the power bank, no cable, the laptop receives ~100 Hz and the screen/LEDs follow the laptop's commands.
  - [x] **Passed 2026-12-04** on the power bank, no cable (~50 new readings/s, see above). Commands, screen, LEDs, speaker and all button presses confirmed by the user.

### Phase 2: The model (ML person, ≈4 h, in parallel with Phase 1)
- [ ] Load Daphnet (trunk sensor = lower back), drop label 0, mg → g.
- [ ] `ml/features.py`: resample 64 Hz, 2 s windows every 0.25 s; features on acceleration magnitude: band power 0.5–3 Hz (walking), 3–8 Hz (freeze/trembling), **freeze index**, energy, dominant frequency.
- [ ] Baseline rule first (freeze index + minimum energy), then a gradient-boosting model. Keep whichever is better.
- [ ] Extra rules from the board's tilt and gyro (live only; Daphnet has no gyro): **no cue** if tilt jumped (sat down, bent over, fell); flag **turning** (high gyro `gz`) as a high-risk moment and lower the freeze threshold slightly. Measure the effect in the everyday-stop test.
- [ ] Leave-one-patient-out evaluation: freezes caught, false alarms per hour, detection delay. Results go to `docs/results.md`.
- **Check:** a results table we can put on a slide.
- [x] **Pipeline built (2026-12-04):** `ml/data.py` (Daphnet loader), `ml/features.py` (shared live/offline, 21 orientation-free features: |a|, gravity-vertical, horizontal; band powers, freeze index, dominant Hz), `ml/dataset.py` (Daphnet degraded to the board's ~50 Hz / ±2 g), `ml/baseline.py`, `ml/model.py` (gradient boosting + 1-2 s history), `ml/evaluate.py` (LOSO, event metrics with live beat logic), `ml/sweep.py` (operating curves → `docs/results.md`). Python 3.14 works; no rebuild needed.
- [x] **First honest results** (`docs/results.md`): at ~10 false beats/h the **ankle model catches 35% of freezes (44% of ≥3 s), 5x the freeze-index baseline**, median delay 1.75 s. Trunk is much weaker (14% at ~10/h). Many Daphnet freezes last only 2-7 s, so delay matters.
- [x] **Decision (2026-12-04): the device is worn on the ANKLE** (detects ~2.5x more freezes than the belt at the same false-beat rate). Consequences:
  - Hardware: ankle strap for board + sensor; power bank in a pocket/strap on a short cable. Screen and button are less reachable on the ankle: the dashboard + AirPods carry the feedback; for SOS consider a second button later (wrist/belt) or the phone.
  - All training/live code uses the ankle sensor (`ml/live.py`: `SENSOR = "ankle"`).
- [x] **`ml/live.py` = the interface for Phase 3**: `LiveDetector.add_batch(t, ax, ay, az)` → decision every 0.25 s with `cue`/`cue_changed`/`score`/`features`; `spectrum()` for the frequency feed; `daphnet_batches()` + `find_freeze_clips()` (142 real walk→freeze→walk clips) for the replay demo. Uses `models/baseline_ankle.json` now (threshold for ~25 false beats/h) and switches automatically to `models/fog_ankle.joblib` once the trained model is exported.
- [ ] Improve the model: longer history (4-5 s), personal calibration (fine-tune on the first minutes of a patient's own data, evaluated honestly on the rest), tune the beat-start rule.
- [ ] Pick the live operating point (false beats/h budget) and export `models/fog_<sensor>.joblib`.

### Phase 3: Server + dashboard (Software person, ≈4 h, in parallel)
- [x] `server/main.py`: receives board data, runs the **same** `ml/features.py` + model, smooths (2 positive windows to start a cue, 2 s of walking to stop), sends `cue_on/off` to the board and everything to the dashboard.
- [x] `server/replay.py`: plays a real Daphnet patient freeze through the same pipeline (the freeze demo), labelled "Replay: real patient recording".
- [ ] `dashboard/`, one page, four panels:
  1. **Live signal**: acceleration magnitude, scrolling.
  2. **Frequency feed**: live spectrum with the walking band (0.5–3 Hz) and freeze band (3–8 Hz) shaded, plus the freeze index over time with the threshold line.
  3. **Decisions**: big state badge (WALKING / FREEZE / CUE), confidence, a log of every decision with time and reason.
  4. **Audio to AirPods**: "Now playing: metronome 100 BPM", a pulsing beat indicator, output device, volume, mute, and a toggle for the board speaker as backup.
- [x] "Start" button to unlock audio (browsers block sound until a click).
- [ ] **Safety and demo logic in the server:**
  - [ ] Escalation ladder: freeze > 30 s or fall → 15 s countdown → alert; `sos` skips straight to alert; `sos_cancel` or walking again cancels.
  - [ ] Fall detector: impact spike + large tilt change + stillness (uses the board's `tilt` and acceleration).
  - [ ] Alert = dashboard full-screen alert + optional caregiver push (ntfy.sh topic in an env var). **Never dials a number**; shows "Would call 112 (prototype: not dialled)".
  - [ ] Demo mode toggle (off by default). `demo_freeze` from the button or "Simulate freeze/fall" on the dashboard → inject a real Daphnet clip, `source = sim`, send `mode: sim` to the board, auto-return to live. Simulated events can never send a real push.
  - [ ] Log every alert with source, reason, and whether it was cancelled.
- [ ] **SDK extras for Phase 3:**
  - [x] **Live 3D twin** panel: copy `motherboard-10port.glb`, `orientation-sensor.glb`, `screen.glb`, `speaker.glb`, `led-grid.glb` from `.venv/lib/python3.14/site-packages/atech/view/glb/` into `dashboard/models/`; render with three.js; rotate with live pitch/roll; tint red during a freeze.
  - [x] Find the board by name (`atech-xxxxxx.local`, mDNS) instead of a hardcoded IP; show "Board: connected / last packet N ms ago" on the dashboard.
  - [ ] Server tests without hardware using the SDK's `MockTransport` plus Daphnet replay.
- **Check:** the replay of a real freeze makes the dashboard go red, the beat plays in the AirPods, and the board lights up.
- [x] **Built (2026-12-04), tested without hardware** (replay + a fake board speaking the firmware protocol): `server/main.py`, `server/replay.py`, `dashboard/` (signal, frequency feed, decisions log + badge, AirPods metronome with Start button, demo & safety panel, full-screen alert, 3D twin). Board found by name (`ws://atech-58b0d8.local:81`), "last packet N ms ago" in the header.
  - Replay of patient S uses `LiveDetector(holdout_subject=S)` (model trained without S); the dashboard shows the expert label next to each decision. Demo clips are ones the model catches (it misses many; say so).
  - Escalation counts a freeze **episode** (beat gaps < 5 s don't reset the clock; "walking again" cancels after 5 s without a beat), because the live beat flickers on/off during long real freezes (STOP_S = 2 s). Escalation time is settable on the dashboard for the demo (default 30 s).
  - Still to do: check by eye/ear on the real board + AirPods (the Phase 3 check above).

### Phase 4: Integrate, test, film (everyone, last ≈8 h)
- [ ] Live on a teammate with the power bank: walking, stopping at a "traffic light", turning, sitting. **No false beats.** Log any that happen and tune.
- [ ] Belt clip: board + power bank, fixed orientation.
- [ ] Film the demo: (1) live walk and normal stop, no beat; (2) replayed real freeze, beat in the AirPods + board reacts; (3) results slide.
  - Better take for (2): wearer triple-taps in demo mode → "SIMULATION: real patient recording" on screen and dashboard → beat in AirPods → (long clip) countdown → tap "I'm OK" to cancel. Shows freeze help **and** safety in one shot.
  - Show the SOS long press → caregiver push arriving on a phone, with "Would call 112 (prototype)".
- [ ] Venue checklist, when something breaks: `atech check` (which modules answered) → `atech net status` (WiFi/IP) → dashboard "last packet" → reflash over Bluetooth if needed.
- [ ] Film the 3D twin moving with the wearer, side by side with the real person: a strong shot for the video.
- [ ] **Feature freeze at hour 18.** After that: bug fixes and the video only.

## Team split (4 people)
| Hardware | ML | Software | Story |
|---|---|---|---|
| Phase 1, belt clip | Phase 2 | Phase 3 | Problem research, shot list, slides, video edit |

## Cut list (drop from the top if behind)
0. Turning detection tweak (keep the tilt "sat down" rule, it's cheap).
1. Phone-as-receiver stretch.
1b. 3D twin panel (cut only if the other 3 dashboard panels aren't done; it's a big crowd-pleaser).
2. Gradient-boosting model (ship the baseline rule; it's honest and explainable).
3. Board speaker backup.
4. LED grid (the screen already shows state).
**Never cut:** WiFi streaming on battery, the replay demo, the dashboard, honest results.
**Safety cut order (if behind):** caregiver phone push → fall detector → 30 s auto-escalation. **Keep** the SOS long press + countdown + dashboard alert, and the demo trigger with its "SIMULATION" labels.

## Risks
| Risk | Fallback |
|---|---|
| WiFi drops on the hotspot | USB serial with a long cable for the filmed take; screen shows WiFi status |
| IMU gives ~50 new readings/s, not 100 (measured) | Fine for the 0.5–8 Hz gait bands; server resamples 50 → 64 Hz like Daphnet. Note it in results. |
| Delivery delay peaks ~800 ms on the iPhone hotspot | Keep detection + smoothing lean; measure end-to-end cue delay; a laptop hotspot may be faster |
| AirPods latency or pairing | Board speaker (already tested) |
| ±2 g sensor clips on hard steps | We use magnitude + frequency bands; clipping barely affects them. Note it. |
| Board mounted differently from Daphnet | Orientation-free features (magnitude), a short calibration walk |
| Model worse than baseline live | Switch to the baseline with one flag |
| Atech SDK is alpha | Pinned to 1.0.0a16; keep a known-good firmware build |

## Done means
- [ ] Wearable on a power bank streams over WiFi; screen and LEDs show state.
- [ ] A replayed real freeze triggers the beat in the AirPods within ~1 s, and the dashboard shows the frequency feed, the decision and the audio.
- [ ] Live walking and normal stops give no false beats.
- [ ] Results table + video submitted.

## Setup (done)
- `.venv` with `atech` 1.0.0a16. **Always `source .venv/bin/activate` first**, or `atech build` can't find PlatformIO.
- ESP32 compiler downloaded; builds take seconds.
- Test project: `firmware/hello_board/` (`atech upload firmware/hello_board`, then `python firmware/hello_board/test_board.py`).

## Status end of day 1 (2026-12-04) and plan for tomorrow
**Working:** board streams over WiFi on the power bank (~50 Hz, 0 lost); trained ankle model (54% of freezes caught at ~21-25 false beats/h, 1 s delay, LOSO); hysteresis stops the beat dropping out mid-freeze; server + dashboard; replay of a real patient freeze through the live pipeline with the beat in the AirPods, board shows SIMULATION (all confirmed by the user).

**Tomorrow, in order:**
1. **Board on the hotspot:** iPhone Settings → Personal Hotspot screen open, Maximize Compatibility on, replug the board. Mac on "Lukas iPhone" (turn off Auto-Join for the venue WiFi). Server: `uvicorn server.main:app --host 0.0.0.0 --port 8000`.
2. **Test 3 (most important missing number):** board on the ankle, 3 min of walking / traffic-light stops / turning / sitting; count false beats. Then Test 4 (button: tap, hold 2 s, demo-mode triple tap).
3. **3D twin (server/dashboard session):** use the real layout from `firmware/stepbeat/project.yaml` (screen 1+2, button 3, speaker 4+5, LED grid 6, sensor 7 on the back, USB-C 10) via the SDK's `atech view` placement code.
4. **Download the 21-patient ankle dataset on venue WiFi** (board not needed meanwhile), resuming the partial file:
   `cd data/twente && curl -L -C - -o twente.zip "https://data.4tu.nl/ndownloader/items/40e06061-f441-43b5-9235-006829206509/versions/1"`
   (CC0, 4TU.ResearchData, Delgado-Terán 2025, doi:10.4121/40e06061-f441-43b5-9235-006829206509.v1; 60 Hz right-ankle acc+gyro, pre-cut 2 s windows, gravity filtered out → needs gravity-free features; train on 31 patients, still report event metrics on Daphnet).
5. Synthetic augmentation (speed/amplitude/noise), training only; keep only if LOSO improves.
6. Optional: "Judge view" on the dashboard (big state badge + frequency feed + beat pulse); board speaker backup on by default.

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

**Slots: screen 2 + speaker 2 + sensor 1 + LEDs 1 = 6.** That fits the 8-port (40×40 mm) or the 10-port front face.
- [ ] Confirm which board we have and which port each module is in (don't guess; run `atech view` and compare).

**Facts that shape the design (checked in the SDK):**
- The ESP32-S3 has **no classic Bluetooth**, so it **cannot** stream audio to AirPods. The AirPods pair with the laptop (or a phone) and the dashboard plays the beat with Web Audio. The board only sends data.
- The SDK's sensor is a **6-axis IMU** (accelerometer ±2 g, gyroscope, read 100 times a second); there's no 9-axis/magnetometer driver. That's fine: Daphnet is accelerometer-only, and we use acceleration magnitude.
- The SDK only talks over USB. **WiFi streaming is our own code** (`WiFi.h` + a WebSocket library in `project.yaml` `libraries:`).
- Bluetooth range: the wearer stays within ~10 m of whatever the AirPods are paired to. For the demo, that's the laptop. Stretch: a phone in the wearer's pocket opens the dashboard's listen page and plays the beat itself.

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
- [ ] Receive `cue_on` / `cue_off` / `state`: update screen + LEDs; speaker beat when backup audio is on.
- [ ] Screen shows WiFi status, so we can see a connection problem without a laptop.
- **Check:** on the power bank, no cable, the laptop receives ~100 Hz and the screen/LEDs follow the laptop's commands.

### Phase 2: The model (ML person, ≈4 h, in parallel with Phase 1)
- [ ] Load Daphnet (trunk sensor = lower back), drop label 0, mg → g.
- [ ] `ml/features.py`: resample 64 Hz, 2 s windows every 0.25 s; features on acceleration magnitude: band power 0.5–3 Hz (walking), 3–8 Hz (freeze/trembling), **freeze index**, energy, dominant frequency.
- [ ] Baseline rule first (freeze index + minimum energy), then a gradient-boosting model. Keep whichever is better.
- [ ] Leave-one-patient-out evaluation: freezes caught, false alarms per hour, detection delay. Results go to `docs/results.md`.
- **Check:** a results table we can put on a slide.

### Phase 3: Server + dashboard (Software person, ≈4 h, in parallel)
- [ ] `server/main.py`: receives board data, runs the **same** `ml/features.py` + model, smooths (2 positive windows to start a cue, 2 s of walking to stop), sends `cue_on/off` to the board and everything to the dashboard.
- [ ] `server/replay.py`: plays a real Daphnet patient freeze through the same pipeline (the freeze demo), labelled "Replay: real patient recording".
- [ ] `dashboard/`, one page, four panels:
  1. **Live signal**: acceleration magnitude, scrolling.
  2. **Frequency feed**: live spectrum with the walking band (0.5–3 Hz) and freeze band (3–8 Hz) shaded, plus the freeze index over time with the threshold line.
  3. **Decisions**: big state badge (WALKING / FREEZE / CUE), confidence, a log of every decision with time and reason.
  4. **Audio to AirPods**: "Now playing: metronome 100 BPM", a pulsing beat indicator, output device, volume, mute, and a toggle for the board speaker as backup.
- [ ] "Start" button to unlock audio (browsers block sound until a click).
- **Check:** the replay of a real freeze makes the dashboard go red, the beat plays in the AirPods, and the board lights up.

### Phase 4: Integrate, test, film (everyone, last ≈8 h)
- [ ] Live on a teammate with the power bank: walking, stopping at a "traffic light", turning, sitting. **No false beats.** Log any that happen and tune.
- [ ] Belt clip: board + power bank, fixed orientation.
- [ ] Film the demo: (1) live walk and normal stop, no beat; (2) replayed real freeze, beat in the AirPods + board reacts; (3) results slide.
- [ ] **Feature freeze at hour 18.** After that: bug fixes and the video only.

## Team split (4 people)
| Hardware | ML | Software | Story |
|---|---|---|---|
| Phase 1, belt clip | Phase 2 | Phase 3 | Problem research, shot list, slides, video edit |

## Cut list (drop from the top if behind)
1. Phone-as-receiver stretch.
2. Gradient-boosting model (ship the baseline rule; it's honest and explainable).
3. Board speaker backup.
4. LED grid (the screen already shows state).
**Never cut:** WiFi streaming on battery, the replay demo, the dashboard, honest results.

## Risks
| Risk | Fallback |
|---|---|
| WiFi drops on the hotspot | USB serial with a long cable for the filmed take; screen shows WiFi status |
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

# Demo clips: real Daphnet freezes for the replay demo (pocket / thigh sensor)

Updated 2026-12-05 for the **side-pocket** placement (Daphnet thigh sensor, `models/fog_thigh.joblib`).
Each clip = 10 s walking → a real patient freeze → 10 s after. Scored through the live code path
(`ml.live.daphnet_batches` → `LiveDetector(holdout_subject=S)`), i.e. by a model that **never saw
that patient** (golden rule 3). Label it on screen: "Replay: real patient recording (Daphnet, patient S)".

Replay check over all 106 freezes ≥ 6 s: **70/106 caught (66%)** with held-out thigh models, default
threshold (~25 false beats/h, start 0.91 / keep 0.825). The clips below are caught quickly with no
false beat before the freeze. Showing a good clip is fine; the results slide must show the overall
numbers (docs/results.md).

| patient | run | start_s | freeze length | beat starts after onset | use for |
|---|---|---|---|---|---|
| 9 | 1 | 865.61 | **25.6 s** | 0.25 s | **long freeze** (shows the escalation countdown if escalate < 25 s) |
| 3 | 1 | 880.98 | 8.1 s | 0.0 s | short demo |
| 5 | 2 | 579.22 | 9.0 s | 0.0 s | short demo |
| 3 | 1 | 1221.19 | 9.5 s | 0.25 s | |
| 6 | 1 | 813.64 | 6.4 s | 0.25 s | |
| 7 | 1 | 1573.25 | 11.5 s | 0.5 s | |
| 9 | 1 | 707.62 | 9.0 s | 0.5 s | |
| 5 | 2 | 710.7 | 7.2 s | 0.75 s | |

Current dashboard clips (server/replay.py `DEMO_CLIPS`) still work with the thigh model:
S03 @1261.5 (20.7 s freeze): beat after 1.75 s; S05 @527.89 (28.6 s): beat 1.75 s **before** the
labelled onset (early, counts as caught). Suggested switch for "long freeze": S09 @865.61.

Use: `daphnet_batches(subject, start_s, duration_s=freeze_length + 20, run=run)` with
`LiveDetector(holdout_subject=subject)`. The freeze starts 10 s into the clip.

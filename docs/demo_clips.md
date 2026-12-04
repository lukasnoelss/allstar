# Demo clips: real Daphnet freezes for the replay demo

Each clip = 10 s walking → a real patient freeze → 10 s after. Scored through the live code path
(`ml.live.daphnet_batches` → `LiveDetector(holdout_subject=S)`), i.e. by a model that **never saw
that patient** (golden rule 3). Label it on screen: "Replay: real patient recording (Daphnet, patient S)".

Replay check over all 106 freezes ≥ 6 s: **68/106 caught (64%)** with held-out models, default
threshold (~25 false beats/h). The clips below are caught quickly with no false beat before the freeze.
Showing a good clip is fine; the results slide must show the overall numbers (docs/results.md).

| patient | run | start_s | freeze length | beat starts after onset |
|---|---|---|---|---|
| 9 | 1 | 1939.28 | 12.9 s | 0.0 s |
| 5 | 1 | 1570.45 | 11.8 s | 0.25 s |
| 9 | 1 | 1894.16 | 14.6 s | 0.25 s |
| 3 | 1 | 1261.5 | 20.7 s | 0.5 s |
| 7 | 1 | 1573.25 | 11.5 s | 0.5 s |
| 8 | 1 | 1029.84 | 20.4 s | 0.5 s |
| 8 | 1 | 1840.67 | 16.2 s | 0.5 s |
| 9 | 1 | 707.62 | 9.0 s | 0.5 s |

Use: `daphnet_batches(subject, start_s, duration_s=freeze_length + 20, run=run)` with
`LiveDetector(holdout_subject=subject)`. The freeze starts 10 s into the clip.

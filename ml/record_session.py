"""Voice-guided everyday-movement session: labelled "not a freeze" data from the team.

    python -m ml.record_session A        # session A (training), B (test), ...

The laptop speaks each step (macOS `say`); the wearer just follows. Writes the step times to
data/live_tests/session_<name>_<time>.json. The raw sensor data is written by the server
(LiveDetector with STEPBEAT_RECORD_DIR=data/live_tests). Nobody is freezing: every second here
is a true negative. These recordings never count as patient data and never enter patient metrics.
"""

from __future__ import annotations

import json
import subprocess
import sys
import time
from pathlib import Path

OUT = Path(__file__).resolve().parent.parent / "data" / "live_tests"

STEPS = [  # (activity, seconds, what to say)
    ("sitting", 45, "Sit down and sit normally. You can move your legs a little, like you usually do."),
    ("standing", 30, "Stand up and stand still, like waiting at a traffic light."),
    ("walking", 90, "Walk normally around the room or corridor."),
    ("stop_and_go", 60, "Walk, then stop for a few seconds, then walk again. Like traffic lights. Repeat."),
    ("turning", 30, "Turn around on the spot, a few times, both directions."),
    ("stairs", 60, "If there are stairs, walk up and down them. Otherwise walk fast."),
    ("dancing", 30, "Dance a little, like at a party."),
    ("standing_shift", 30, "Stand and shift your weight from foot to foot, like in a queue."),
    ("sitting_end", 30, "Sit down again and relax."),
]


def say(text: str) -> None:
    print(f"  >> {text}", flush=True)
    subprocess.run(["say", text], check=False)


def main() -> None:
    name = sys.argv[1] if len(sys.argv) > 1 else "A"
    OUT.mkdir(parents=True, exist_ok=True)
    log = {"session": name, "steps": []}
    total = sum(s for _, s, _ in STEPS)
    say(f"Stepbeat recording, session {name}. About {round(total / 60)} minutes. "
        "Put the board in your side pocket. Starting in 10 seconds.")
    time.sleep(10)
    for i, (act, secs, text) in enumerate(STEPS, 1):
        say(f"Step {i}. {text}")
        start = time.time()
        time.sleep(secs)
        log["steps"].append({"activity": act, "start": start, "end": time.time()})
        print(f"[{i}/{len(STEPS)}] {act}: {secs} s done", flush=True)
    say("Done. Thank you. You can take the board out of your pocket.")
    path = OUT / f"session_{name}_{time.strftime('%Y%m%d_%H%M%S')}.json"
    path.write_text(json.dumps(log, indent=2))
    print(f"[record] wrote {path}")


if __name__ == "__main__":
    main()

"""Laptop side of the WiFi link to the Stepbeat board.

The board serves a WebSocket on port 81 (firmware/stepbeat/project.yaml); the
laptop connects to ws://<board-name>.local:81. Messages follow CLAUDE.md
"Device <-> server protocol".

Run as a script for the Phase 1 check: prints the measured sample rate, the
latest reading and every button event, and (with --test-commands) cycles the
board's screen/LEDs/speaker through each state.

    python -m server.board_link                  # just listen
    python -m server.board_link --test-commands  # also drive the board
"""

from __future__ import annotations

import argparse
import asyncio
import json
import math
import time
from collections.abc import Awaitable, Callable
from typing import Any

import websockets

BOARD_NAME = "atech-58b0d8"
DEFAULT_URL = f"ws://{BOARD_NAME}.local:81"

ImuHandler = Callable[[dict[str, Any]], Awaitable[None] | None]
EventHandler = Callable[[str], Awaitable[None] | None]


async def _maybe_await(result: Awaitable[None] | None) -> None:
    if asyncio.iscoroutine(result):
        await result


class BoardLink:
    """Keeps a WebSocket connection to the board open, reconnecting when it drops."""

    def __init__(self, url: str = DEFAULT_URL) -> None:
        self.url = url
        self._ws: Any = None
        self.connected = asyncio.Event()

    async def send(self, msg: dict[str, Any]) -> bool:
        """Send one command (e.g. {"cmd": "cue_on", "bpm": 100}). False if not connected."""
        if self._ws is None:
            return False
        try:
            await self._ws.send(json.dumps(msg))
            return True
        except websockets.ConnectionClosed:
            return False

    async def run(self, on_imu: ImuHandler, on_event: EventHandler) -> None:
        """Connect, dispatch incoming messages, and reconnect forever."""
        while True:
            try:
                print(f"[board_link] connecting to {self.url} ...")
                # Generous timeouts: on a phone hotspot the board's handshake took 7-10 s
                # and pings up to 2 s (ESP32 WiFi modem sleep, required with Bluetooth on).
                async with websockets.connect(self.url, open_timeout=20, ping_interval=10, ping_timeout=20) as ws:
                    self._ws = ws
                    self.connected.set()
                    print("[board_link] connected")
                    async for raw in ws:
                        msg = json.loads(raw)
                        if msg.get("type") == "imu":
                            await _maybe_await(on_imu(msg))
                        elif msg.get("type") == "event":
                            await _maybe_await(on_event(msg.get("event", "")))
            except (OSError, asyncio.TimeoutError, websockets.WebSocketException) as e:
                print(f"[board_link] not connected ({type(e).__name__}: {e}); retrying in 2 s")
            finally:
                self._ws = None
                self.connected.clear()
            await asyncio.sleep(2)


async def _check(url: str, test_commands: bool) -> None:
    link = BoardLink(url)
    stats: dict[str, Any] = {"samples": 0, "batches": 0, "board_rate": 0.0, "last": None,
                             "lost": 0, "last_seq": None, "min_offset": None, "lag_max": 0.0}

    def on_imu(msg: dict[str, Any]) -> None:
        t = msg["t"]
        seq = msg.get("seq")
        if seq is not None and stats["last_seq"] is not None and seq > stats["last_seq"] + 1:
            stats["lost"] += seq - stats["last_seq"] - 1          # batches never received
        stats["last_seq"] = seq
        # Delivery delay: board clock vs laptop clock; the smallest offset seen ~ zero delay.
        offset = time.monotonic() * 1000 - t[-1]
        if stats["min_offset"] is None or offset < stats["min_offset"]:
            stats["min_offset"] = offset
        stats["lag_max"] = max(stats["lag_max"], offset - stats["min_offset"])
        stats["samples"] += len(t)
        stats["batches"] += 1
        stats["board_rate"] = msg.get("rate_hz", 0.0)
        stats["last"] = msg

    def on_event(event: str) -> None:
        print(f"\n*** button event: {event} ***\n")

    async def report() -> None:
        while True:
            await asyncio.sleep(1)
            m = stats["last"]
            if m is None:
                continue
            mag = math.sqrt(m["ax"][-1] ** 2 + m["ay"][-1] ** 2 + m["az"][-1] ** 2)
            print(
                f"received {stats['samples']:3d} samples/s in {stats['batches']:2d} batches | "
                f"board says {stats['board_rate']:.0f} Hz | |a| = {mag:.2f} g | "
                f"tilt {m['tilt']:5.1f} | max delay {stats['lag_max']:5.0f} ms | "
                f"lost {stats['lost']} | board dropped {m.get('dropped', 0)}"
            )
            stats["samples"] = stats["batches"] = 0
            stats["lag_max"] = 0.0

    async def drive() -> None:
        await link.connected.wait()
        steps: list[tuple[str, dict[str, Any], float]] = [
            ("state: walking (green)", {"cmd": "state", "value": "walking"}, 3),
            ("state: freeze (red)", {"cmd": "state", "value": "freeze"}, 3),
            ("speaker on + cue_on 100 BPM (blue, rising motif, clicks)", {"cmd": "speaker", "enabled": True}, 0),
            ("", {"cmd": "cue_on", "bpm": 100}, 4),
            ("cue_off (falling motif)", {"cmd": "cue_off"}, 2),
            ("mode: sim (SIMULATION badge)", {"cmd": "mode", "value": "sim"}, 3),
            ("alert countdown 10 s (red screen, flashing button, chirps)", {"cmd": "alert", "value": "countdown", "seconds": 10}, 5),
            ("alert sent", {"cmd": "alert", "value": "sent"}, 3),
            ("back to normal", {"cmd": "alert", "value": "none"}, 0),
            ("", {"cmd": "mode", "value": "live"}, 0),
            ("", {"cmd": "speaker", "enabled": False}, 0),
            ("", {"cmd": "state", "value": "walking"}, 0),
        ]
        for label, msg, wait in steps:
            if label:
                print(f"\n>>> {label}")
            ok = await link.send(msg)
            if not ok:
                print("    (not sent: board disconnected)")
            await asyncio.sleep(wait)
        print("\n>>> command test done. Now try the button: tap, triple tap, hold 2 s. Ctrl-C to stop.\n")

    tasks = [link.run(on_imu, on_event), report()]
    if test_commands:
        tasks.append(drive())
    await asyncio.gather(*tasks)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--url", default=DEFAULT_URL, help=f"board WebSocket URL (default {DEFAULT_URL})")
    parser.add_argument("--test-commands", action="store_true", help="cycle the board through every state")
    args = parser.parse_args()
    start = time.time()
    try:
        asyncio.run(_check(args.url, args.test_commands))
    except KeyboardInterrupt:
        print(f"\nstopped after {time.time() - start:.0f} s")


if __name__ == "__main__":
    main()

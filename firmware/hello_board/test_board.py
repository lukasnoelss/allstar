"""Connection test: laptop -> Atech board over USB.

Lights the LED grid red, green, blue and plays a short melody on the speaker,
waiting for the board to confirm each action.

Flash first:  atech upload firmware/hello_board
Then run:     python firmware/hello_board/test_board.py [--port /dev/cu.usbmodemXXXX]
"""

import argparse
import time

from atech import ActionRejected, Board, NoAcknowledgement, NoBoardFoundError

MELODY = "hello:d=8,o=5,b=160:c,e,g,4c6"


def step(board: Board, key: str, value: object = "") -> None:
    """Send one action and print whether the board confirmed it."""
    print(f"-> {key} {value}")
    board.call(key, value)
    print("   ok (board confirmed)")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", help="serial port, e.g. /dev/cu.usbmodem1101 (default: first Atech board)")
    args = parser.parse_args()

    try:
        board = Board.connect(port=args.port) if args.port else Board.connect()
    except NoBoardFoundError:
        raise SystemExit("No board found. Plug it in with a USB *data* cable, then run `atech ports`.")

    with board:
        print("Connected to the Atech board.")
        try:
            for name, rgb in [("red", (255, 0, 0)), ("green", (0, 255, 0)), ("blue", (0, 0, 255))]:
                print(f"LED grid: {name}")
                step(board, "led_fill", {"r": rgb[0], "g": rgb[1], "b": rgb[2]})
                time.sleep(0.6)

            step(board, "speaker_set_volume", 0.4)
            step(board, "speaker_play_rtttl", MELODY)
            time.sleep(1.5)

            step(board, "led_fill", {"r": 0, "g": 255, "b": 0})
        except ActionRejected as e:
            raise SystemExit(f"Board rejected an action: {e}")
        except NoAcknowledgement:
            raise SystemExit("Board did not answer. Is hello_board flashed? Try `atech check`.")

    print("\nAll actions confirmed by the board.")
    print("Now check with your eyes and ears: the grid should be green and you should have heard 4 notes.")


if __name__ == "__main__":
    main()

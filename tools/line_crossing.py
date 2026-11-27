"""Detect tracks that cross a vertical line.

It reads tracks (JSON Lines from centroid_tracker) from stdin. For each
frame with a crossing it writes one JSON line to stdout:

{"frame": 120, "line_x": 320, "crossings": [{"track_id": 5, "class": "rectangle", "direction": "left_to_right"}], "total": 3}

With --all-frames it writes a line for every frame, with an empty
"crossings" list when nothing crossed.

A crossing counts only when the whole bounding box passes the line:
the box was fully on one side of the line and later is fully on the
other side. Each track is counted at most once.

Example:

    python3 tools/bottle_gen.py | python3 tools/rect_detect.py \
        | python3 tools/centroid_tracker.py \
        | python3 tools/line_crossing.py --line-x 320
"""

import argparse
import json
import sys
from typing import Dict, List, Optional, Set, TextIO

from common.pipe_io import Detection, add_io_arguments, iter_records, \
    non_negative_int, open_stream, silence_stdout


DEFAULT_LINE_X = 320

LEFT = "left"
RIGHT = "right"
DIRECTIONS = {
    (LEFT, RIGHT): "left_to_right",
    (RIGHT, LEFT): "right_to_left",
}


def parse_args(argv: Optional[List[str]] = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "Detect tracks whose bounding box fully crosses a vertical line. "
            "Reads tracks as JSON Lines, writes one JSON line per frame "
            "with a crossing."
        )
    )
    parser.add_argument(
        "--line-x",
        type=non_negative_int,
        default=DEFAULT_LINE_X,
        help=f"x position of the vertical line in pixels "
             f"(default: {DEFAULT_LINE_X})",
    )
    parser.add_argument(
        "--all-frames",
        action="store_true",
        help="write a line for every frame, also without crossings",
    )
    add_io_arguments(parser, "input tracks file", "output crossings file")
    return parser.parse_args(argv)


def box_side(detection: Detection, line_x: int) -> Optional[str]:
    """Return the side of the line the box is fully on, or None."""
    x, _, w, _ = detection["bbox"]
    if x + w <= line_x:
        return LEFT
    if x > line_x:
        return RIGHT
    return None


class LineCrossingDetector:
    def __init__(self, line_x: int) -> None:
        self.line_x = line_x
        # Side where each track was first seen fully on one side.
        self.start_sides: Dict[int, str] = {}
        self.counted: Set[int] = set()

    def update(self, detections: List[Detection]) -> List[Dict[str, object]]:
        crossings: List[Dict[str, object]] = []
        for detection in detections:
            track_id = detection["track_id"]
            if track_id in self.counted:
                continue
            side = box_side(detection, self.line_x)
            if side is None:
                continue
            start = self.start_sides.setdefault(track_id, side)
            if side == start:
                continue
            self.counted.add(track_id)
            del self.start_sides[track_id]
            crossings.append({
                "track_id": track_id,
                "class": detection["class"],
                "direction": DIRECTIONS[(start, side)],
            })
        return crossings


def run(source: TextIO, sink: TextIO, line_x: int, all_frames: bool) -> int:
    detector = LineCrossingDetector(line_x)
    count = 0
    for record in iter_records(source):
        count += 1
        crossings = detector.update(record["detections"])
        if not crossings and not all_frames:
            continue
        output = {
            "frame": record["frame"],
            "line_x": line_x,
            "crossings": crossings,
            "total": len(detector.counted),
        }
        sink.write(json.dumps(output) + "\n")
        sink.flush()
    return count


def main(argv: Optional[List[str]] = None) -> int:
    args = parse_args(argv)
    try:
        with open_stream(args.input, "r") as source, \
                open_stream(args.output, "w") as sink:
            count = run(source, sink, args.line_x, args.all_frames)
    except BrokenPipeError:
        silence_stdout()
        return 0

    print(f"line_crossing: processed {count} frames", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())

"""Draw the counting line and the last crossing on raw BGR24 frames.

It reads frames from stdin and crossings (JSON Lines from line_crossing)
from a file or a named pipe. It writes the frames to stdout.

Next to the line it shows the frame number and the track ID of the
last crossing, and the total number of crossings. The line turns green
for a short time after each crossing.

The crossings stream may skip frames. The tool reads it in the
background and draws the last crossing it knows. It never waits for the
crossings, so the video does not stop. In a live pipeline a crossing
can appear a few frames late; the label still shows its real frame.

Example with named pipes (FIFO):

    mkfifo /tmp/cross.fifo
    python3 tools/bottle_gen.py \
        | tee >(python3 tools/rect_detect.py \
                | python3 tools/centroid_tracker.py \
                | python3 tools/line_crossing.py > /tmp/cross.fifo) \
        | python3 tools/draw_crossings.py --crossings /tmp/cross.fifo \
        | ffplay -autoexit -f rawvideo -pixel_format bgr24 \
            -video_size 640x480 -framerate 25 -i -
"""

import argparse
import sys
from typing import BinaryIO, List, Optional

import cv2
import numpy as np
from numpy.typing import NDArray

from common.drawing import draw_text_block
from common.pipe_io import Record, RecordFeed, add_io_arguments, \
    add_size_argument, non_negative_int, open_stream, read_frames, \
    silence_stdout


DEFAULT_LINE_X = 320

LINE_COLOR = (0, 220, 255)
FLASH_COLOR = (0, 255, 0)
LABEL_COLOR = (40, 40, 40)
LINE_THICKNESS = 2
FLASH_THICKNESS = 4
FLASH_FRAMES = 8
LABEL_GAP = 6
LABEL_TOP = 10


def parse_args(argv: Optional[List[str]] = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "Draw the counting line and the last crossing on raw BGR24 "
            "frames. Reads frames from stdin and crossings from "
            "--crossings, writes frames to stdout."
        )
    )
    add_size_argument(parser)
    parser.add_argument(
        "-c",
        "--crossings",
        required=True,
        help="crossings file or named pipe (JSON Lines from line_crossing)",
    )
    parser.add_argument(
        "--line-x",
        type=non_negative_int,
        default=DEFAULT_LINE_X,
        help=(
            "x position of the line before the first crossing arrives; "
            "after that the position comes from the crossings data "
            f"(default: {DEFAULT_LINE_X})"
        ),
    )
    add_io_arguments(parser, "input video file", "output video file")
    return parser.parse_args(argv)


class CrossingOverlay:
    """Remembers the last crossing and draws the line with a label."""

    def __init__(self, line_x: int) -> None:
        self.line_x = line_x
        self.last_frame: Optional[int] = None
        self.last_ids: List[int] = []
        self.total = 0
        # Video frame where the last crossing was first shown.
        self.shown_at: Optional[int] = None

    def update(self, records: List[Record], index: int) -> None:
        for record in records:
            self.line_x = record["line_x"]
            self.total = record["total"]
            if record["crossings"]:
                self.last_frame = record["frame"]
                self.last_ids = [c["track_id"] for c in record["crossings"]]
                self.shown_at = index

    def draw(self, frame: NDArray[np.uint8], index: int) -> None:
        height, width = frame.shape[:2]
        flash = (self.shown_at is not None
                 and index - self.shown_at < FLASH_FRAMES)
        color = FLASH_COLOR if flash else LINE_COLOR
        thickness = FLASH_THICKNESS if flash else LINE_THICKNESS
        cv2.line(frame, (self.line_x, 0), (self.line_x, height - 1), color,
                 thickness)

        if self.last_frame is None:
            lines = ["no crossings yet"]
        else:
            ids = ", ".join(str(track_id) for track_id in self.last_ids)
            lines = [f"last: id {ids}", f"frame {self.last_frame}"]
        lines.append(f"total: {self.total}")

        # Put the label right of the line, or left of it near the edge.
        align_right = self.line_x > width * 0.75
        gap = -LABEL_GAP if align_right else LABEL_GAP
        x = self.line_x + gap
        draw_text_block(frame, lines, x, LABEL_TOP, LABEL_COLOR,
                        align_right=align_right)


def run(source: BinaryIO, crossings_path: str, sink: BinaryIO, width: int,
        height: int, line_x: int) -> int:
    overlay = CrossingOverlay(line_x)
    feed = RecordFeed(crossings_path)
    count = 0
    for index, frame in enumerate(read_frames(source, width, height)):
        frame = frame.copy()
        overlay.update(feed.take_until(index), index)
        overlay.draw(frame, index)
        sink.write(frame.tobytes())
        count += 1
    sink.flush()
    return count


def main(argv: Optional[List[str]] = None) -> int:
    args = parse_args(argv)
    width, height = args.size
    try:
        with open_stream(args.input, "rb") as source, \
                open_stream(args.output, "wb") as sink:
            count = run(source, args.crossings, sink, width, height,
                        args.line_x)
    except BrokenPipeError:
        silence_stdout()
        return 0

    print(f"draw_crossings: drew {count} frames", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())

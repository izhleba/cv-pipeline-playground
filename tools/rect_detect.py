"""Mock detector: find colored rectangles in raw BGR24 frames.

It reads frames from stdin and writes one JSON line per frame to stdout.
Detection steps:

1. Make a mask of pixels inside a color range (HSV).
2. Clean the mask with a morphological opening. It removes thin noise,
   for example color fringes from video compression.
3. Find connected areas in the mask.
4. Report the bounding box of each area as class "rectangle".
   The probability "p" is random, from 0.7 to 0.99.

Example:

    python3 tools/bottle_gen.py | python3 tools/rect_detect.py
"""

import argparse
import sys
from typing import BinaryIO, List, Optional, TextIO, Tuple

import cv2
import numpy as np
from numpy.typing import NDArray

from common.pipe_io import Detection, add_io_arguments, add_size_argument, \
    make_detection, non_negative_int, open_stream, read_frames, \
    silence_stdout, write_detections


CLASS_NAME = "rectangle"
DEFAULT_HSV_LOWER = "0,80,50"
DEFAULT_HSV_UPPER = "180,255,255"
DEFAULT_MIN_AREA = 50
DEFAULT_OPEN_KERNEL = 3
DEFAULT_SEED = 0
P_MIN = 0.7
P_MAX = 0.99


def parse_hsv(value: str) -> Tuple[int, int, int]:
    """Parse an 'H,S,V' string. OpenCV ranges: H 0-180, S and V 0-255."""
    try:
        h, s, v = (int(part) for part in value.split(","))
    except ValueError:
        raise argparse.ArgumentTypeError(
            f"invalid HSV '{value}', expected H,S,V, e.g. 0,80,50"
        )
    if not (0 <= h <= 180 and 0 <= s <= 255 and 0 <= v <= 255):
        raise argparse.ArgumentTypeError(
            "HSV out of range: H must be 0-180, S and V must be 0-255"
        )
    return h, s, v


def parse_args(argv: Optional[List[str]] = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "Mock rectangle detector. Reads raw BGR24 frames, writes "
            "detections as JSON Lines (one line per frame)."
        )
    )
    add_size_argument(parser)
    parser.add_argument(
        "--hsv-lower",
        type=parse_hsv,
        default=parse_hsv(DEFAULT_HSV_LOWER),
        help=f"lower HSV bound of the mask (default: {DEFAULT_HSV_LOWER})",
    )
    parser.add_argument(
        "--hsv-upper",
        type=parse_hsv,
        default=parse_hsv(DEFAULT_HSV_UPPER),
        help=f"upper HSV bound of the mask (default: {DEFAULT_HSV_UPPER})",
    )
    parser.add_argument(
        "--min-area",
        type=non_negative_int,
        default=DEFAULT_MIN_AREA,
        help=(
            "ignore areas smaller than this many pixels "
            f"(default: {DEFAULT_MIN_AREA})"
        ),
    )
    parser.add_argument(
        "--open-kernel",
        type=non_negative_int,
        default=DEFAULT_OPEN_KERNEL,
        help=(
            "size in pixels of the square kernel for the morphological "
            "opening; it removes mask details thinner than this; 0 or 1 "
            f"turns it off (default: {DEFAULT_OPEN_KERNEL})"
        ),
    )
    parser.add_argument(
        "--seed",
        type=int,
        default=DEFAULT_SEED,
        help=(
            f"random seed for the mock probability (default: {DEFAULT_SEED})"
        ),
    )
    add_io_arguments(parser, "input video file", "output detections file")
    return parser.parse_args(argv)


class RectDetector:
    """Finds colored areas and returns their bounding boxes."""

    def __init__(self, hsv_lower: Tuple[int, int, int],
                 hsv_upper: Tuple[int, int, int], min_area: int,
                 open_kernel: int, seed: int) -> None:
        self.hsv_lower = np.array(hsv_lower, dtype=np.uint8)
        self.hsv_upper = np.array(hsv_upper, dtype=np.uint8)
        self.min_area = min_area
        self.kernel: Optional[NDArray[np.uint8]] = None
        if open_kernel > 1:
            self.kernel = np.ones((open_kernel, open_kernel), dtype=np.uint8)
        self.rng = np.random.default_rng(seed)

    def detect(self, frame: NDArray[np.uint8]) -> List[Detection]:
        hsv = cv2.cvtColor(frame, cv2.COLOR_BGR2HSV)
        mask = cv2.inRange(hsv, self.hsv_lower, self.hsv_upper)
        if self.kernel is not None:
            mask = cv2.morphologyEx(mask, cv2.MORPH_OPEN, self.kernel)
        count, _, stats, _ = cv2.connectedComponentsWithStats(mask)

        detections: List[Detection] = []
        # Label 0 is the background.
        for label in range(1, count):
            x, y, w, h, area = (int(value) for value in stats[label])
            if area < self.min_area:
                continue
            p = float(self.rng.uniform(P_MIN, P_MAX))
            detections.append(make_detection(CLASS_NAME, (x, y, w, h), p))
        return detections


def run(source: BinaryIO, sink: TextIO, args: argparse.Namespace) -> int:
    width, height = args.size
    detector = RectDetector(args.hsv_lower, args.hsv_upper, args.min_area,
                            args.open_kernel, args.seed)
    count = 0
    for index, frame in enumerate(read_frames(source, width, height)):
        write_detections(sink, index, detector.detect(frame))
        count += 1
    return count


def main(argv: Optional[List[str]] = None) -> int:
    args = parse_args(argv)
    try:
        with open_stream(args.input, "rb") as source, \
                open_stream(args.output, "w") as sink:
            count = run(source, sink, args)
    except BrokenPipeError:
        silence_stdout()
        return 0

    print(f"rect_detect: processed {count} frames", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())

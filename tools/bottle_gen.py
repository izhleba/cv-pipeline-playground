"""Generate a synthetic conveyor video and write raw BGR24 frames.

Rectangles ("bottles") move from left to right on a conveyor belt.
Each rectangle gets a random class (color) from the given class weights.
By default, frames go to stdout, so you can pipe them to ffplay:

    python3 tools/bottle_gen.py | ffplay -autoexit -f rawvideo \
        -pixel_format bgr24 -video_size 640x480 -framerate 25 -i -
"""

import argparse
import math
import os
import sys
from typing import BinaryIO, Dict, List, Optional, Tuple

import cv2
import numpy as np
from numpy.typing import NDArray


DEFAULT_FRAMES = 200
DEFAULT_FPS = 25.0
DEFAULT_SIZE = "640x480"
DEFAULT_SPEED = 4.0
DEFAULT_CLASSES = 1
DEFAULT_CLASS_WEIGHTS = [1.0]
DEFAULT_SEED = 0

WEIGHTS_SUM_TOLERANCE = 1e-6

# Fixed-point bits for sub-pixel drawing in OpenCV.
SHIFT_BITS = 8

BACKGROUND_COLOR = (40, 40, 40)
BELT_COLOR = (90, 90, 90)
BELT_EDGE_COLOR = (150, 150, 150)
CLASS_COLORS = [
    (60, 170, 230),
    (80, 200, 120),
    (220, 140, 60),
    (180, 90, 200),
    (70, 70, 220),
    (200, 200, 60),
]


def parse_size(value: str) -> Tuple[int, int]:
    """Parse a 'WIDTHxHEIGHT' string into (width, height)."""
    try:
        width_str, height_str = value.lower().split("x")
        width, height = int(width_str), int(height_str)
    except ValueError:
        raise argparse.ArgumentTypeError(
            f"invalid size '{value}', expected WIDTHxHEIGHT, e.g. 640x480"
        )
    if width <= 0 or height <= 0:
        raise argparse.ArgumentTypeError("width and height must be positive")
    return width, height


def positive_int(value: str) -> int:
    number = int(value)
    if number <= 0:
        raise argparse.ArgumentTypeError("must be a positive integer")
    return number


def positive_float(value: str) -> float:
    number = float(value)
    if not math.isfinite(number) or number <= 0:
        raise argparse.ArgumentTypeError("must be a positive number")
    return number


def non_negative_float(value: str) -> float:
    number = float(value)
    if not math.isfinite(number) or number < 0:
        raise argparse.ArgumentTypeError("must be a non-negative number")
    return number


def parse_args(argv: Optional[List[str]] = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "Generate a synthetic video of rectangles moving left to right "
            "on a conveyor. Writes raw BGR24 frames."
        )
    )
    length = parser.add_mutually_exclusive_group()
    length.add_argument(
        "--frames",
        type=positive_int,
        help=f"number of frames (default: {DEFAULT_FRAMES})",
    )
    length.add_argument(
        "--duration",
        type=positive_float,
        help="video length in seconds (cannot be used with --frames)",
    )
    parser.add_argument(
        "--speed",
        type=non_negative_float,
        default=DEFAULT_SPEED,
        help=(
            "conveyor speed in pixels per frame, fractions allowed, "
            f"e.g. 0.5 or 4.5 (default: {DEFAULT_SPEED})"
        ),
    )
    parser.add_argument(
        "--classes",
        type=positive_int,
        default=DEFAULT_CLASSES,
        help=f"number of rectangle classes (default: {DEFAULT_CLASSES})",
    )
    parser.add_argument(
        "--class-w",
        "--class_w",
        dest="class_w",
        type=non_negative_float,
        nargs="+",
        default=DEFAULT_CLASS_WEIGHTS,
        metavar="W",
        help=(
            "probability of each class, one value per class, sum must be 1, "
            "e.g. --class-w 0.1 0.7 0.2 (default: 1)"
        ),
    )
    parser.add_argument(
        "--seed",
        type=int,
        default=DEFAULT_SEED,
        help=f"random seed for class choice (default: {DEFAULT_SEED})",
    )
    parser.add_argument(
        "--fps",
        type=positive_float,
        default=DEFAULT_FPS,
        help=f"frame rate (default: {DEFAULT_FPS:g})",
    )
    parser.add_argument(
        "--size",
        type=parse_size,
        default=parse_size(DEFAULT_SIZE),
        help=f"frame size as WIDTHxHEIGHT (default: {DEFAULT_SIZE})",
    )
    parser.add_argument(
        "-o",
        "--output",
        default="-",
        help="output file path, '-' means stdout (default: -)",
    )
    args = parser.parse_args(argv)

    if len(args.class_w) != args.classes:
        parser.error(
            f"--class-w has {len(args.class_w)} value(s), "
            f"but --classes is {args.classes}"
        )
    if abs(sum(args.class_w) - 1.0) > WEIGHTS_SUM_TOLERANCE:
        parser.error(
            f"--class-w values must sum to 1, got {sum(args.class_w):g}"
        )
    return args


def class_colors(classes: int) -> List[Tuple[int, int, int]]:
    """Return one BGR color per class."""
    if classes <= len(CLASS_COLORS):
        return CLASS_COLORS[:classes]
    hues = np.linspace(0, 180, classes, endpoint=False).astype(np.uint8)
    hsv = np.stack([hues, np.full_like(hues, 200), np.full_like(hues, 230)],
                   axis=-1).reshape(1, classes, 3)
    bgr = cv2.cvtColor(hsv, cv2.COLOR_HSV2BGR).reshape(classes, 3)
    return [(int(b), int(g), int(r)) for b, g, r in bgr]


def frame_count(frames: Optional[int], duration: Optional[float],
                fps: float) -> int:
    if duration is not None:
        return max(1, round(duration * fps))
    if frames is not None:
        return frames
    return DEFAULT_FRAMES


def to_fixed(value: float) -> int:
    return int(round(value * (1 << SHIFT_BITS)))


def fill_rect(frame: NDArray[np.uint8], x: float, y: float, width: float,
              height: float, color: Tuple[int, int, int]) -> None:
    """Draw a filled rectangle with sub-pixel position and anti-aliasing."""
    points = np.array(
        [
            [to_fixed(x), to_fixed(y)],
            [to_fixed(x + width), to_fixed(y)],
            [to_fixed(x + width), to_fixed(y + height)],
            [to_fixed(x), to_fixed(y + height)],
        ],
        dtype=np.int32,
    )
    cv2.fillPoly(frame, [points], color, lineType=cv2.LINE_AA,
                 shift=SHIFT_BITS)


class ConveyorScene:
    """Draws the conveyor and the moving rectangles for each frame."""

    def __init__(self, width: int, height: int, speed: float,
                 class_weights: List[float], seed: int) -> None:
        self.width = width
        self.height = height
        self.speed = speed
        self.class_weights = np.asarray(class_weights, dtype=np.float64)
        self.class_weights /= self.class_weights.sum()
        self.colors = class_colors(len(class_weights))
        self.rng = np.random.default_rng(seed)
        self.bottle_classes: Dict[int, int] = {}

        self.belt_top = height * 0.6
        self.belt_height = height * 0.15
        self.bottle_width = width / 10
        self.bottle_height = height / 4
        self.pitch = width / 4

    def bottle_class(self, bottle_id: int) -> int:
        """Pick a class the first time a bottle appears, then keep it."""
        if bottle_id not in self.bottle_classes:
            self.bottle_classes[bottle_id] = int(
                self.rng.choice(len(self.class_weights), p=self.class_weights)
            )
        return self.bottle_classes[bottle_id]

    def render(self, index: int) -> NDArray[np.uint8]:
        frame = np.empty((self.height, self.width, 3), dtype=np.uint8)
        frame[:] = BACKGROUND_COLOR

        fill_rect(frame, 0, self.belt_top, self.width, self.belt_height,
                  BELT_COLOR)
        fill_rect(frame, 0, self.belt_top - 1, self.width, 2,
                  BELT_EDGE_COLOR)
        fill_rect(frame, 0, self.belt_top + self.belt_height - 1, self.width,
                  2, BELT_EDGE_COLOR)

        distance = index * self.speed
        steps, offset = divmod(distance, self.pitch)
        y = self.belt_top - self.bottle_height
        x = offset - self.pitch
        slot = 0
        while x < self.width:
            bottle_id = slot - int(steps)
            color = self.colors[self.bottle_class(bottle_id)]
            fill_rect(frame, x, y, self.bottle_width, self.bottle_height,
                      color)
            x += self.pitch
            slot += 1
        return frame


def write_frames(stream: BinaryIO, scene: ConveyorScene, count: int) -> None:
    for index in range(count):
        stream.write(scene.render(index).tobytes())
    stream.flush()


def main(argv: Optional[List[str]] = None) -> int:
    args = parse_args(argv)
    width, height = args.size
    count = frame_count(args.frames, args.duration, args.fps)
    scene = ConveyorScene(width, height, args.speed, args.class_w, args.seed)

    try:
        if args.output == "-":
            write_frames(sys.stdout.buffer, scene, count)
        else:
            with open(args.output, "wb") as stream:
                write_frames(stream, scene, count)
    except BrokenPipeError:
        # The reader (e.g. ffplay) closed the pipe early. Point stdout at
        # devnull so the final flush at exit does not raise again.
        devnull = os.open(os.devnull, os.O_WRONLY)
        os.dup2(devnull, sys.stdout.fileno())
        return 0

    print(f"bottle_gen: wrote {count} frames {width}x{height} "
          f"at {args.fps:g} fps", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())

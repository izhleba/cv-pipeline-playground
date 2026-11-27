"""Shared helpers for the CLI tools that pass data through pipes.

Two data formats go through the pipes:

- Video: raw BGR24 frames, one after another, with no header.
  One frame is WIDTH * HEIGHT * 3 bytes.
- Detections: JSON Lines, one line per frame, for example:
  {"frame": 0, "detections": [{"class": "rectangle",
                               "bbox": [10, 20, 64, 120], "p": 0.93}]}
"""

import argparse
import json
import math
import os
import sys
from typing import Any, BinaryIO, Dict, Iterator, List, Optional, TextIO, \
    Tuple

import numpy as np
from numpy.typing import NDArray


DEFAULT_SIZE = "640x480"

Detection = Dict[str, Any]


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


def non_negative_int(value: str) -> int:
    number = int(value)
    if number < 0:
        raise argparse.ArgumentTypeError("must be a non-negative integer")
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


def add_size_argument(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--size",
        type=parse_size,
        default=parse_size(DEFAULT_SIZE),
        help=f"frame size as WIDTHxHEIGHT (default: {DEFAULT_SIZE})",
    )


def read_frames(stream: BinaryIO, width: int,
                height: int) -> Iterator[NDArray[np.uint8]]:
    """Yield BGR24 frames from a stream until it ends.

    A partial frame at the end of the stream is dropped with a warning.
    """
    frame_bytes = width * height * 3
    while True:
        buffer = bytearray(frame_bytes)
        view = memoryview(buffer)
        filled = 0
        while filled < frame_bytes:
            count = stream.readinto(view[filled:])
            if not count:
                break
            filled += count
        if filled == 0:
            return
        if filled < frame_bytes:
            print(f"warning: dropped a partial frame ({filled} of "
                  f"{frame_bytes} bytes), check --size", file=sys.stderr)
            return
        yield np.frombuffer(buffer, dtype=np.uint8).reshape(height, width, 3)


def write_detections(stream: TextIO, frame_index: int,
                     detections: List[Detection]) -> None:
    record = {"frame": frame_index, "detections": detections}
    stream.write(json.dumps(record) + "\n")
    # Flush every line so the next tool in the pipe gets it at once.
    stream.flush()


def read_detections(stream: TextIO) -> Optional[Dict[str, Any]]:
    """Read one JSON Lines record. Return None at the end of the stream."""
    line = stream.readline()
    if not line:
        return None
    return json.loads(line)


def silence_stdout() -> None:
    """Point stdout at devnull after the reader closed the pipe.

    Without this, Python raises BrokenPipeError again when it flushes
    stdout at exit.
    """
    devnull = os.open(os.devnull, os.O_WRONLY)
    os.dup2(devnull, sys.stdout.fileno())

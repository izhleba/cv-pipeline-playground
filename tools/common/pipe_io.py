"""Shared helpers for the CLI tools that pass data through pipes.

Two data formats go through the pipes:

- Video: raw BGR24 frames, one after another, with no header.
  One frame is WIDTH * HEIGHT * 3 bytes.
- Detections: JSON Lines, one line per frame. "bbox" is [x, y, w, h]
  in pixels, "p" is the detection probability. A tracker adds
  "track_id" to each detection. Example:

{"frame": 0, "detections": [{"class": "rectangle", "bbox": [159, 167, 67, 122], "p": 0.778, "track_id": 1}]}
"""

import argparse
import json
import math
import os
import queue
import sys
import threading
from collections import deque
from contextlib import contextmanager
from typing import IO, Any, BinaryIO, Deque, Dict, Iterator, List, \
    Optional, TextIO, Tuple

import numpy as np
from numpy.typing import NDArray


DEFAULT_SIZE = "640x480"

Detection = Dict[str, Any]
Record = Dict[str, Any]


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


def add_io_arguments(parser: argparse.ArgumentParser, input_help: str,
                     output_help: str) -> None:
    parser.add_argument(
        "-i",
        "--input",
        default="-",
        help=f"{input_help}, '-' means stdin (default: -)",
    )
    parser.add_argument(
        "-o",
        "--output",
        default="-",
        help=f"{output_help}, '-' means stdout (default: -)",
    )


@contextmanager
def open_stream(path: str, mode: str) -> Iterator[IO[Any]]:
    """Open a file, or use stdin/stdout when the path is '-'.

    stdin and stdout are not closed at the end.
    """
    if path != "-":
        with open(path, mode) as stream:
            yield stream
        return
    std = sys.stdin if "r" in mode else sys.stdout
    yield std.buffer if "b" in mode else std


def read_frames(stream: BinaryIO, width: int,
                height: int) -> Iterator[NDArray[np.uint8]]:
    """Yield BGR24 frames from a stream until it ends.

    A partial frame at the end of the stream is dropped with a warning.
    The frames are read-only; copy a frame before drawing on it.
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


def make_detection(class_name: str, bbox: Tuple[int, int, int, int],
                   p: float) -> Detection:
    x, y, w, h = bbox
    return {
        "class": class_name,
        "bbox": [int(x), int(y), int(w), int(h)],
        "p": round(float(p), 3),
    }


def write_detections(stream: TextIO, frame_index: int,
                     detections: List[Detection]) -> None:
    record = {"frame": frame_index, "detections": detections}
    stream.write(json.dumps(record) + "\n")
    # Flush every line so the next tool in the pipe gets it at once.
    stream.flush()


def read_detections(stream: TextIO) -> Optional[Record]:
    """Read one JSON Lines record. Return None at the end of the stream."""
    line = stream.readline()
    if not line:
        return None
    return json.loads(line)


def iter_records(stream: TextIO) -> Iterator[Record]:
    """Yield JSON Lines records until the stream ends."""
    while True:
        record = read_detections(stream)
        if record is None:
            return
        yield record


class RecordFeed:
    """Reads records in a background thread, so the reader never blocks.

    Use it for streams that skip frames, for example line_crossing
    output. take_until(N) returns the records for frames up to N that
    have arrived so far. In a live pipeline a record can arrive a few
    frames late; from a file it always arrives in time.
    """

    def __init__(self, path: str) -> None:
        self.incoming: "queue.Queue[Record]" = queue.Queue()
        self.pending: Deque[Record] = deque()
        # Only the background thread opens and closes the stream. Closing
        # it from the main thread while a read waits would hang forever.
        self.thread = threading.Thread(target=self._read, args=(path,),
                                       daemon=True)
        self.thread.start()

    def _read(self, path: str) -> None:
        with open_stream(path, "r") as stream:
            for record in iter_records(stream):
                self.incoming.put(record)

    def take_until(self, frame_index: int) -> List[Record]:
        while True:
            try:
                self.pending.append(self.incoming.get_nowait())
            except queue.Empty:
                break
        ready: List[Record] = []
        while self.pending and self.pending[0]["frame"] <= frame_index:
            ready.append(self.pending.popleft())
        return ready


def iter_frames_with_records(
    frames: Iterator[NDArray[np.uint8]], records: TextIO
) -> Iterator[Tuple[int, NDArray[np.uint8], Optional[Record]]]:
    """Pair frame N with record N.

    Use it for streams with one record per frame. It waits for each
    record. Yields (index, writable frame copy, record). The record is
    None when the records stream ended before the video.
    """
    records_ended = False
    for index, frame in enumerate(frames):
        record = None if records_ended else read_detections(records)
        if record is None and not records_ended:
            print(f"warning: records ended at frame {index}, "
                  "next frames have no overlay", file=sys.stderr)
            records_ended = True
        if record is not None and record["frame"] != index:
            print(f"warning: frame {index} got the record for frame "
                  f"{record['frame']}", file=sys.stderr)
        yield index, frame.copy(), record


def silence_stdout() -> None:
    """Point stdout at devnull after the reader closed the pipe.

    Without this, Python raises BrokenPipeError again when it flushes
    stdout at exit.
    """
    devnull = os.open(os.devnull, os.O_WRONLY)
    os.dup2(devnull, sys.stdout.fileno())

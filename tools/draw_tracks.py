"""Draw tracks on raw BGR24 frames: boxes, track IDs, and trajectories.

It reads frames from stdin and tracks (JSON Lines from centroid_tracker)
from a file or a named pipe. It writes the frames to stdout.

Each track has its own color. The trajectory is the path of the box
center over the last --track-tail frames. Older parts of the path fade
out, so the tail slowly disappears.

Example with a named pipe (FIFO):

    mkfifo /tmp/tracks.fifo
    python3 tools/bottle_gen.py \
        | tee >(python3 tools/rect_detect.py \
                | python3 tools/centroid_tracker.py > /tmp/tracks.fifo) \
        | python3 tools/draw_tracks.py --tracks /tmp/tracks.fifo \
        | ffplay -autoexit -f rawvideo -pixel_format bgr24 \
            -video_size 640x480 -framerate 25 -i -
"""

import argparse
import sys
from typing import BinaryIO, Dict, List, Optional, TextIO, Tuple

import numpy as np
from numpy.typing import NDArray

from common.drawing import FadeLayer, draw_labeled_box, id_color
from common.pipe_io import Detection, add_io_arguments, add_size_argument, \
    iter_frames_with_records, open_stream, positive_int, read_frames, \
    silence_stdout


DEFAULT_TRACK_TAIL = 50
MAX_LINE_THICKNESS = 3

# One trajectory point: (frame index, x, y).
TrailPoint = Tuple[int, float, float]


def parse_args(argv: Optional[List[str]] = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "Draw tracks on raw BGR24 frames: boxes, track IDs, and fading "
            "trajectories. Reads frames from stdin and tracks from --tracks, "
            "writes frames to stdout."
        )
    )
    add_size_argument(parser)
    parser.add_argument(
        "-t",
        "--tracks",
        required=True,
        help="tracks file or named pipe (JSON Lines from centroid_tracker)",
    )
    parser.add_argument(
        "--track-tail",
        "--track_tail",
        dest="track_tail",
        type=positive_int,
        default=DEFAULT_TRACK_TAIL,
        help=(
            "trajectory length in frames; older points fade out "
            f"(default: {DEFAULT_TRACK_TAIL})"
        ),
    )
    add_io_arguments(parser, "input video file", "output video file")
    return parser.parse_args(argv)


class TrackTrails:
    """Keeps the recent path of each track and draws it."""

    def __init__(self, track_tail: int) -> None:
        self.track_tail = track_tail
        self.trails: Dict[int, List[TrailPoint]] = {}

    def update(self, index: int, detections: List[Detection]) -> None:
        for detection in detections:
            x, y, w, h = detection["bbox"]
            point = (index, x + w / 2.0, y + h / 2.0)
            self.trails.setdefault(detection["track_id"], []).append(point)

        # Drop old points. A lost track fades out and then disappears.
        for track_id in list(self.trails):
            trail = [p for p in self.trails[track_id]
                     if index - p[0] < self.track_tail]
            if trail:
                self.trails[track_id] = trail
            else:
                del self.trails[track_id]

    def draw(self, frame: NDArray[np.uint8], index: int) -> None:
        layer = FadeLayer(frame)
        for track_id, trail in self.trails.items():
            color = id_color(track_id)
            for (old_frame, x0, y0), (_, x1, y1) in zip(trail, trail[1:]):
                alpha = 1.0 - (index - old_frame) / self.track_tail
                thickness = max(1, round(MAX_LINE_THICKNESS * alpha))
                layer.line((x0, y0), (x1, y1), color, thickness, alpha)
        layer.apply()


def draw_boxes(frame: NDArray[np.uint8],
               detections: List[Detection]) -> None:
    for detection in detections:
        track_id = detection["track_id"]
        draw_labeled_box(frame, detection["bbox"], f"id {track_id}",
                         id_color(track_id))


def run(source: BinaryIO, tracks: TextIO, sink: BinaryIO, width: int,
        height: int, track_tail: int) -> int:
    trails = TrackTrails(track_tail)
    count = 0
    frames = read_frames(source, width, height)
    for index, frame, record in iter_frames_with_records(frames, tracks):
        detections = record["detections"] if record is not None else []
        trails.update(index, detections)
        trails.draw(frame, index)
        draw_boxes(frame, detections)
        sink.write(frame.tobytes())
        count += 1
    sink.flush()
    return count


def main(argv: Optional[List[str]] = None) -> int:
    args = parse_args(argv)
    width, height = args.size
    try:
        with open_stream(args.input, "rb") as source, \
                open_stream(args.tracks, "r") as tracks, \
                open_stream(args.output, "wb") as sink:
            count = run(source, tracks, sink, width, height, args.track_tail)
    except BrokenPipeError:
        silence_stdout()
        return 0

    print(f"draw_tracks: drew {count} frames", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())

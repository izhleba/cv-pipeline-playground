"""Centroid tracker: give each detected object a stable track ID.

It reads detections (JSON Lines from rect_detect) from stdin and writes
the same records to stdout, with a "track_id" in each detection.

The algorithm for each frame:

1. Find the centroid (center point) of each detection box.
2. Compute the distance from each known track to each new centroid.
3. Match pairs from the closest to the farthest. Each track and each
   detection is used once. Pairs farther than --max-distance or with
   different classes do not match.
4. A detection without a match starts a new track with a new ID.
5. A track without a match is kept for --max-disappeared frames, then
   it is removed.

Example:

    python3 tools/bottle_gen.py | python3 tools/rect_detect.py \
        | python3 tools/centroid_tracker.py
"""

import argparse
import sys
from typing import Dict, List, Optional, TextIO, Tuple

import numpy as np
from numpy.typing import NDArray

from common.pipe_io import Detection, add_io_arguments, iter_records, \
    non_negative_float, non_negative_int, open_stream, silence_stdout, \
    write_detections


DEFAULT_MAX_DISTANCE = 50.0
DEFAULT_MAX_DISAPPEARED = 10


def parse_args(argv: Optional[List[str]] = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "Centroid tracker. Reads detections as JSON Lines, adds "
            "'track_id' to each detection, writes JSON Lines."
        )
    )
    parser.add_argument(
        "--max-distance",
        type=non_negative_float,
        default=DEFAULT_MAX_DISTANCE,
        help=(
            "largest centroid move in pixels between two frames that "
            f"still counts as the same object (default: "
            f"{DEFAULT_MAX_DISTANCE:g})"
        ),
    )
    parser.add_argument(
        "--max-disappeared",
        type=non_negative_int,
        default=DEFAULT_MAX_DISAPPEARED,
        help=(
            "remove a track after it is not seen for this many frames "
            f"(default: {DEFAULT_MAX_DISAPPEARED})"
        ),
    )
    add_io_arguments(parser, "input detections file",
                     "output tracks file")
    return parser.parse_args(argv)


def centroid(bbox: List[int]) -> Tuple[float, float]:
    x, y, w, h = bbox
    return x + w / 2.0, y + h / 2.0


class Track:
    def __init__(self, track_id: int, class_name: str,
                 position: Tuple[float, float]) -> None:
        self.track_id = track_id
        self.class_name = class_name
        self.position = position
        self.disappeared = 0


class CentroidTracker:
    def __init__(self, max_distance: float, max_disappeared: int) -> None:
        self.max_distance = max_distance
        self.max_disappeared = max_disappeared
        self.tracks: Dict[int, Track] = {}
        self.next_id = 1

    def update(self, detections: List[Detection]) -> List[Detection]:
        """Return copies of the detections with a 'track_id' added."""
        track_ids = list(self.tracks)
        positions = [centroid(d["bbox"]) for d in detections]
        distances = self._distances(track_ids, detections, positions)

        assigned: Dict[int, int] = {}
        used_tracks = set()
        if distances.size:
            order = np.argsort(distances, axis=None)
            for flat in order:
                row, col = (int(value) for value in
                            np.unravel_index(flat, distances.shape))
                if distances[row, col] > self.max_distance:
                    break
                if row in used_tracks or col in assigned:
                    continue
                used_tracks.add(row)
                assigned[col] = track_ids[row]

        result: List[Detection] = []
        for col, detection in enumerate(detections):
            if col in assigned:
                track = self.tracks[assigned[col]]
                track.position = positions[col]
                track.disappeared = 0
            else:
                track = Track(self.next_id, detection["class"],
                              positions[col])
                self.tracks[track.track_id] = track
                self.next_id += 1
            result.append({**detection, "track_id": track.track_id})

        for row, track_id in enumerate(track_ids):
            if row in used_tracks:
                continue
            track = self.tracks[track_id]
            track.disappeared += 1
            if track.disappeared > self.max_disappeared:
                del self.tracks[track_id]
        return result

    def _distances(self, track_ids: List[int], detections: List[Detection],
                   positions: List[Tuple[float, float]]
                   ) -> NDArray[np.float64]:
        """Distance matrix: rows are tracks, columns are detections.

        Pairs with different classes get infinity, so they never match.
        """
        if not track_ids or not detections:
            return np.empty((len(track_ids), len(detections)))
        old = np.array([self.tracks[i].position for i in track_ids])
        new = np.array(positions)
        distances = np.linalg.norm(old[:, None, :] - new[None, :, :],
                                   axis=2)
        old_classes = np.array([self.tracks[i].class_name
                                for i in track_ids])
        new_classes = np.array([d["class"] for d in detections])
        distances[old_classes[:, None] != new_classes[None, :]] = np.inf
        return distances


def run(source: TextIO, sink: TextIO, args: argparse.Namespace) -> int:
    tracker = CentroidTracker(args.max_distance, args.max_disappeared)
    count = 0
    for record in iter_records(source):
        tracked = tracker.update(record["detections"])
        write_detections(sink, record["frame"], tracked)
        count += 1
    return count


def main(argv: Optional[List[str]] = None) -> int:
    args = parse_args(argv)
    try:
        with open_stream(args.input, "r") as source, \
                open_stream(args.output, "w") as sink:
            count = run(source, sink, args)
    except BrokenPipeError:
        silence_stdout()
        return 0

    print(f"centroid_tracker: processed {count} frames", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())

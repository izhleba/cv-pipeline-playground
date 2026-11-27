"""Draw detection boxes on raw BGR24 frames.

It reads frames from stdin and detections (JSON Lines from rect_detect)
from a file or a named pipe. It writes the frames with boxes to stdout.
Frame N gets the boxes from detection line N.

Example with a named pipe (FIFO):

    mkfifo /tmp/det.fifo
    python3 tools/bottle_gen.py \
        | tee >(python3 tools/rect_detect.py > /tmp/det.fifo) \
        | python3 tools/draw_detection.py --detections /tmp/det.fifo \
        | ffplay -autoexit -f rawvideo -pixel_format bgr24 \
            -video_size 640x480 -framerate 25 -i -
"""

import argparse
import sys
from typing import BinaryIO, List, Optional, TextIO

from common.drawing import draw_labeled_box
from common.pipe_io import add_io_arguments, add_size_argument, \
    iter_frames_with_records, open_stream, read_frames, silence_stdout


BOX_COLOR = (0, 0, 255)


def parse_args(argv: Optional[List[str]] = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "Draw detection boxes on raw BGR24 frames. Reads frames from "
            "stdin and detections from --detections, writes frames to stdout."
        )
    )
    add_size_argument(parser)
    parser.add_argument(
        "-d",
        "--detections",
        required=True,
        help="detections file or named pipe (JSON Lines from rect_detect)",
    )
    add_io_arguments(parser, "input video file", "output video file")
    return parser.parse_args(argv)


def run(source: BinaryIO, detections: TextIO, sink: BinaryIO,
        width: int, height: int) -> int:
    count = 0
    frames = read_frames(source, width, height)
    for _, frame, record in iter_frames_with_records(frames, detections):
        if record is not None:
            for detection in record["detections"]:
                label = f"{detection['class']} {detection['p']:.2f}"
                draw_labeled_box(frame, detection["bbox"], label, BOX_COLOR)
        sink.write(frame.tobytes())
        count += 1
    sink.flush()
    return count


def main(argv: Optional[List[str]] = None) -> int:
    args = parse_args(argv)
    width, height = args.size
    try:
        with open_stream(args.input, "rb") as source, \
                open_stream(args.detections, "r") as detections, \
                open_stream(args.output, "wb") as sink:
            count = run(source, detections, sink, width, height)
    except BrokenPipeError:
        silence_stdout()
        return 0

    print(f"draw_detection: drew {count} frames", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())

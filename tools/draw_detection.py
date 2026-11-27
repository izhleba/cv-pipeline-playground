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

import cv2
import numpy as np
from numpy.typing import NDArray

from common.pipe_io import Detection, add_size_argument, \
    read_detections, read_frames, silence_stdout


BOX_COLOR = (0, 0, 255)
TEXT_COLOR = (255, 255, 255)
BOX_THICKNESS = 2
FONT = cv2.FONT_HERSHEY_SIMPLEX
FONT_SCALE = 0.45
FONT_THICKNESS = 1
LABEL_PADDING = 3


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
    parser.add_argument(
        "-i",
        "--input",
        default="-",
        help="input video file, '-' means stdin (default: -)",
    )
    parser.add_argument(
        "-o",
        "--output",
        default="-",
        help="output video file, '-' means stdout (default: -)",
    )
    return parser.parse_args(argv)


def draw_boxes(frame: NDArray[np.uint8],
               detections: List[Detection]) -> NDArray[np.uint8]:
    for detection in detections:
        x, y, w, h = detection["bbox"]
        cv2.rectangle(frame, (x, y), (x + w - 1, y + h - 1), BOX_COLOR,
                      BOX_THICKNESS)

        label = f"{detection['class']} {detection['p']:.2f}"
        (text_w, text_h), baseline = cv2.getTextSize(label, FONT, FONT_SCALE,
                                                     FONT_THICKNESS)
        label_h = text_h + baseline + 2 * LABEL_PADDING
        # Put the label above the box, or inside it at the top of the frame.
        top = y - label_h if y >= label_h else y
        cv2.rectangle(frame, (x, top),
                      (x + text_w + 2 * LABEL_PADDING, top + label_h),
                      BOX_COLOR, cv2.FILLED)
        cv2.putText(frame, label,
                    (x + LABEL_PADDING, top + LABEL_PADDING + text_h),
                    FONT, FONT_SCALE, TEXT_COLOR, FONT_THICKNESS,
                    cv2.LINE_AA)
    return frame


def run(source: BinaryIO, detections: TextIO, sink: BinaryIO,
        width: int, height: int) -> int:
    count = 0
    detections_ended = False
    for index, frame in enumerate(read_frames(source, width, height)):
        frame = frame.copy()
        record = None if detections_ended else read_detections(detections)
        if record is None:
            if not detections_ended:
                print(f"warning: detections ended at frame {index}, "
                      "next frames have no boxes", file=sys.stderr)
                detections_ended = True
        else:
            if record["frame"] != index:
                print(f"warning: frame {index} got detections for frame "
                      f"{record['frame']}", file=sys.stderr)
            draw_boxes(frame, record["detections"])
        sink.write(frame.tobytes())
        count += 1
    sink.flush()
    return count


def main(argv: Optional[List[str]] = None) -> int:
    args = parse_args(argv)
    width, height = args.size
    try:
        if args.input == "-":
            source = sys.stdin.buffer
        else:
            source = open(args.input, "rb")
        with source, open(args.detections, "r") as detections:
            if args.output == "-":
                count = run(source, detections, sys.stdout.buffer, width,
                            height)
            else:
                with open(args.output, "wb") as sink:
                    count = run(source, detections, sink, width, height)
    except BrokenPipeError:
        silence_stdout()
        return 0

    print(f"draw_detection: drew {count} frames", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())

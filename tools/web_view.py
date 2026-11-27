"""Show video in the browser through web/server.py.

It reads raw BGR24 frames from stdin and keeps the latest frame as
$WEB_VIEW_DIR/<name>.jpg. It plays at --fps, like ffplay.
"""

import argparse
import os
import sys
import time
from typing import List, Optional

import cv2

from common.pipe_io import add_size_argument, positive_float, read_frames


DEFAULT_DIR = "/tmp/web_view"


def parse_args(argv: Optional[List[str]] = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Keep the latest frame as JPEG for the web viewer."
    )
    parser.add_argument("--name", required=True, help="stream name")
    add_size_argument(parser)
    parser.add_argument("--fps", type=positive_float, default=25.0,
                        help="playback frame rate (default: 25)")
    return parser.parse_args(argv)


def main(argv: Optional[List[str]] = None) -> int:
    args = parse_args(argv)
    width, height = args.size
    folder = os.environ.get("WEB_VIEW_DIR", DEFAULT_DIR)
    os.makedirs(folder, exist_ok=True)
    path = os.path.join(folder, f"{args.name}.jpg")
    temp = path + ".tmp"

    next_time = time.monotonic()
    count = 0
    for frame in read_frames(sys.stdin.buffer, width, height):
        with open(temp, "wb") as file:
            file.write(cv2.imencode(".jpg", frame)[1].tobytes())
        os.replace(temp, path)
        count += 1
        next_time += 1.0 / args.fps
        time.sleep(max(0.0, next_time - time.monotonic()))
    print(f"web_view: showed {count} frames", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())

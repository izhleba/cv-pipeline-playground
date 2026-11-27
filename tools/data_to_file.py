"""Save pipeline data to a log file, line by line.

It reads text lines from stdin and writes them to a file as they are.
In the pipeline each line is the data of one processed frame, for
example the output of rect_detect, centroid_tracker, or line_crossing.
Each line goes to the file at once, so the log is complete up to the
last processed frame even if the pipeline stops.

It does not check the content of the lines. It only checks that the
input is text (UTF-8) split into lines. Raw video is not, so the tool
stops with an error instead of writing it.

Example:

    python3 tools/bottle_gen.py | python3 tools/rect_detect.py \
        | python3 tools/data_to_file.py --output /tmp/det.jsonl
"""

import argparse
import sys
from typing import BinaryIO, List, Optional, TextIO

from common.pipe_io import silence_stdout


# A longer line without a newline is not line-based text (e.g. raw video).
MAX_LINE_BYTES = 1 << 20


class NotText(Exception):
    pass


def parse_args(argv: Optional[List[str]] = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Save pipeline data (text lines) to a log file."
    )
    parser.add_argument(
        "-o",
        "--output",
        required=True,
        help="log file path",
    )
    parser.add_argument(
        "-a",
        "--append",
        action="store_true",
        help="add to the end of the file instead of overwriting it",
    )
    parser.add_argument(
        "--pass-through",
        action="store_true",
        help="also write each line to stdout, to keep the pipeline going",
    )
    return parser.parse_args(argv)


def to_text(raw: bytes, line_number: int) -> str:
    if len(raw) >= MAX_LINE_BYTES and not raw.endswith(b"\n"):
        raise NotText(
            f"line {line_number} is longer than {MAX_LINE_BYTES} bytes, "
            "the input is not text lines"
        )
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        raise NotText(f"line {line_number} is not UTF-8 text")
    return text if text.endswith("\n") else text + "\n"


def run(source: BinaryIO, log: TextIO, pass_through: bool) -> int:
    count = 0
    while True:
        raw = source.readline(MAX_LINE_BYTES)
        if not raw:
            return count
        count += 1
        text = to_text(raw, count)
        log.write(text)
        log.flush()
        if pass_through:
            sys.stdout.write(text)
            sys.stdout.flush()


def main(argv: Optional[List[str]] = None) -> int:
    args = parse_args(argv)
    mode = "a" if args.append else "w"
    try:
        with open(args.output, mode) as log:
            count = run(sys.stdin.buffer, log, args.pass_through)
    except NotText as error:
        print(f"data_to_file: error: {error}", file=sys.stderr)
        return 1
    except BrokenPipeError:
        silence_stdout()
        return 0

    print(f"data_to_file: wrote {count} lines to {args.output}",
          file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())

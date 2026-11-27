#!/usr/bin/env bash
# End-to-end tests for the CLI tools in tools/.
#
# Usage:
#   test/run_tests.sh
#
# The script needs ffmpeg and ffprobe. It uses .venv/bin/python if it
# exists, otherwise python3. Set PYTHON to choose another interpreter.
# Each test has a time limit of TEST_TIMEOUT seconds (default: 60).
# All files go to a temporary folder that is removed at the end.
# Exit code 0 means all tests passed.

set -u
# Job control puts each background job in its own process group, so a
# timeout can stop a whole pipeline at once.
set -m

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
TOOLS="$ROOT/tools"
TIMEOUT="${TEST_TIMEOUT:-60}"

if [[ -z "${PYTHON:-}" ]]; then
    if [[ -x "$ROOT/.venv/bin/python" ]]; then
        PYTHON="$ROOT/.venv/bin/python"
    else
        PYTHON=python3
    fi
fi

for tool in ffmpeg ffprobe "$PYTHON"; do
    if ! command -v "$tool" > /dev/null; then
        echo "error: '$tool' not found" >&2
        exit 2
    fi
done

TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT
LOG="$TMP/test.log"

FRAMES=200
WIDTH=640
HEIGHT=480
FRAME_BYTES=$((WIDTH * HEIGHT * 3))
GEN_ARGS=(--classes 3 --class-w 0.1 0.7 0.2 --speed 4.5 --frames "$FRAMES")

PASSED=0
FAILED=0
FAILED_NAMES=()


# Run a command with a time limit. Return 124 on timeout.
run_with_timeout() {
    "$@" &
    local pid=$!
    (
        sleep "$TIMEOUT"
        kill -TERM -- "-$pid" 2> /dev/null
    ) > /dev/null 2>&1 &
    local watchdog=$!
    wait "$pid"
    local code=$?
    if kill -0 "$watchdog" 2> /dev/null; then
        kill "$watchdog" 2> /dev/null
        wait "$watchdog" 2> /dev/null
        return "$code"
    fi
    return 124
}

run_test() {
    local name="$1"
    shift
    : > "$LOG"
    run_with_timeout "$@" >> "$LOG" 2>&1
    local code=$?
    if [[ $code -eq 0 ]]; then
        echo "PASS  $name"
        PASSED=$((PASSED + 1))
    else
        if [[ $code -eq 124 ]]; then
            echo "FAIL  $name (timeout after ${TIMEOUT}s)"
        else
            echo "FAIL  $name"
        fi
        sed 's/^/      | /' "$LOG" | tail -n 20
        FAILED=$((FAILED + 1))
        FAILED_NAMES+=("$name")
    fi
}

# Fail with a message.
fail() {
    echo "$*" >&2
    return 1
}

expect_equal() {
    local what="$1" expected="$2" actual="$3"
    [[ "$expected" == "$actual" ]] \
        || fail "$what: expected $expected, got $actual"
}

file_size() {
    wc -c < "$1" | tr -d ' '
}

line_count() {
    wc -l < "$1" | tr -d ' '
}

mp4_frames() {
    ffprobe -v error -count_frames -select_streams v \
        -show_entries stream=nb_read_frames -of csv=p=0 "$1"
}

py() {
    "$PYTHON" "$@"
}


# ---- Setup: shared inputs for the tests ----

prepare_inputs() {
    py "$TOOLS/bottle_gen.py" "${GEN_ARGS[@]}" > "$TMP/video.bgr" || return 1
    py "$TOOLS/rect_detect.py" -i "$TMP/video.bgr" -o "$TMP/det.jsonl" \
        || return 1
    py "$TOOLS/centroid_tracker.py" -i "$TMP/det.jsonl" \
        -o "$TMP/tracks.jsonl" || return 1
    ffmpeg -y -loglevel error -f rawvideo -pixel_format bgr24 \
        -video_size "${WIDTH}x${HEIGHT}" -framerate 25 -i "$TMP/video.bgr" \
        -c:v libx264 -pix_fmt yuv420p "$TMP/sample.mp4" || return 1
    mkfifo "$TMP/det.fifo" "$TMP/tracks.fifo" "$TMP/cross.fifo"
}


# ---- Tests ----

test_compile() {
    py -m py_compile "$TOOLS"/*.py "$TOOLS"/common/*.py
}

test_generator_size() {
    expect_equal "video bytes" $((FRAME_BYTES * FRAMES)) \
        "$(file_size "$TMP/video.bgr")"
}

test_generator_duration() {
    local bytes
    bytes=$(py "$TOOLS/bottle_gen.py" --duration 2 --fps 30 \
        --size 320x240 | wc -c | tr -d ' ')
    expect_equal "video bytes" $((320 * 240 * 3 * 60)) "$bytes"
}

test_generator_errors() {
    local code
    py "$TOOLS/bottle_gen.py" --frames 5 --duration 1 > /dev/null 2>&1
    code=$?
    expect_equal "--frames with --duration exit code" 2 "$code" || return 1
    py "$TOOLS/bottle_gen.py" --classes 3 --class-w 0.1 0.7 0.3 \
        > /dev/null 2>&1
    code=$?
    expect_equal "weights not summing to 1 exit code" 2 "$code" || return 1
    py "$TOOLS/bottle_gen.py" --classes 3 > /dev/null 2>&1
    code=$?
    expect_equal "weights count mismatch exit code" 2 "$code"
}

test_detector() {
    py - "$TMP/det.jsonl" "$FRAMES" << 'EOF'
import json
import sys

records = [json.loads(line) for line in open(sys.argv[1])]
assert len(records) == int(sys.argv[2]), f"{len(records)} records"
for index, record in enumerate(records):
    assert record["frame"] == index, f"frame {record['frame']} at {index}"
    count = len(record["detections"])
    assert count in (4, 5), f"frame {index}: {count} boxes"
    for d in record["detections"]:
        assert d["class"] == "rectangle"
        assert 0.7 <= d["p"] <= 0.99, f"p = {d['p']}"
        assert len(d["bbox"]) == 4
EOF
}

test_tracker() {
    py - "$TMP/tracks.jsonl" << 'EOF'
import json
import sys

# Each track moves right by about the conveyor speed, never jumps.
last_x = {}
for line in open(sys.argv[1]):
    for d in json.loads(line)["detections"]:
        x, _, w, _ = d["bbox"]
        center = x + w / 2
        track_id = d["track_id"]
        if track_id in last_x:
            step = center - last_x[track_id]
            assert 0 <= step <= 10, f"track {track_id} jumped by {step}"
        last_x[track_id] = center
assert len(last_x) == 9, f"{len(last_x)} tracks, expected 9"
EOF
}

test_line_crossing() {
    py "$TOOLS/line_crossing.py" --line-x 320 -i "$TMP/tracks.jsonl" \
        -o "$TMP/cross.jsonl" || return 1
    py "$TOOLS/line_crossing.py" --line-x 320 --all-frames \
        -i "$TMP/tracks.jsonl" -o "$TMP/cross_all.jsonl" || return 1
    expect_equal "--all-frames lines" "$FRAMES" \
        "$(line_count "$TMP/cross_all.jsonl")" || return 1
    py - "$TMP/tracks.jsonl" "$TMP/cross.jsonl" << 'EOF'
import json
import sys

LINE_X = 320
# Expected: first frame where a box that was fully left is fully right.
seen_left = set()
expected = {}
for line in open(sys.argv[1]):
    record = json.loads(line)
    for d in record["detections"]:
        x, _, w, _ = d["bbox"]
        track_id = d["track_id"]
        if x + w <= LINE_X:
            seen_left.add(track_id)
        if x > LINE_X and track_id in seen_left and track_id not in expected:
            expected[track_id] = record["frame"]

actual = {}
for line in open(sys.argv[2]):
    record = json.loads(line)
    assert record["crossings"], "line without crossings in default mode"
    for c in record["crossings"]:
        assert c["track_id"] not in actual, f"track {c['track_id']} twice"
        assert c["direction"] == "left_to_right"
        actual[c["track_id"]] = record["frame"]
assert actual == expected, f"got {actual}, expected {expected}"
assert expected, "no crossings at all"
EOF
}

test_line_crossing_right_to_left() {
    local out
    out=$(py - << 'EOF' | py "$TOOLS/line_crossing.py" --line-x 100
import json

for frame, x in enumerate([200, 150, 90, 40, 10]):
    detection = {"class": "r", "bbox": [x, 0, 50, 50], "p": 0.9,
                 "track_id": 7}
    print(json.dumps({"frame": frame, "detections": [detection]}))
EOF
    )
    [[ "$out" == *'"frame": 3'*'"right_to_left"'* ]] \
        || fail "unexpected output: $out"
}

pipeline_draw_detection() {
    py "$TOOLS/bottle_gen.py" "${GEN_ARGS[@]}" \
        | tee >(py "$TOOLS/rect_detect.py" > "$TMP/det.fifo") \
        | py "$TOOLS/draw_detection.py" --detections "$TMP/det.fifo" \
        > "$TMP/out.bgr"
}

test_live_draw_detection() {
    pipeline_draw_detection || return 1
    expect_equal "video bytes" $((FRAME_BYTES * FRAMES)) \
        "$(file_size "$TMP/out.bgr")"
}

pipeline_draw_tracks() {
    py "$TOOLS/bottle_gen.py" "${GEN_ARGS[@]}" \
        | tee >(py "$TOOLS/rect_detect.py" | py "$TOOLS/centroid_tracker.py" \
                > "$TMP/tracks.fifo") \
        | py "$TOOLS/draw_tracks.py" --tracks "$TMP/tracks.fifo" \
            --track-tail 20 \
        > "$TMP/out.bgr"
}

test_live_draw_tracks() {
    pipeline_draw_tracks || return 1
    expect_equal "video bytes" $((FRAME_BYTES * FRAMES)) \
        "$(file_size "$TMP/out.bgr")"
}

test_draw_crossings_sparse() {
    py "$TOOLS/draw_crossings.py" -c "$TMP/cross.jsonl" \
        -i "$TMP/video.bgr" -o "$TMP/sparse.bgr" || return 1
    py "$TOOLS/draw_crossings.py" -c "$TMP/cross_all.jsonl" \
        -i "$TMP/video.bgr" -o "$TMP/all.bgr" || return 1
    cmp -s "$TMP/sparse.bgr" "$TMP/all.bgr" \
        || fail "sparse and --all-frames crossings give different video"
}

pipeline_file_logs() {
    ffmpeg -loglevel error -i "$TMP/sample.mp4" -f rawvideo \
            -pix_fmt bgr24 - \
        | py "$TOOLS/rect_detect.py" \
        | py "$TOOLS/data_to_file.py" --output "$TMP/log_det.jsonl" \
            --pass-through \
        | py "$TOOLS/centroid_tracker.py" \
        | py "$TOOLS/data_to_file.py" --output "$TMP/log_tracks.jsonl" \
            --pass-through \
        | py "$TOOLS/line_crossing.py" --line-x 320 \
        | py "$TOOLS/data_to_file.py" --output "$TMP/log_cross.jsonl"
}

test_file_without_visualization() {
    pipeline_file_logs || return 1
    expect_equal "detection log lines" "$FRAMES" \
        "$(line_count "$TMP/log_det.jsonl")" || return 1
    expect_equal "track log lines" "$FRAMES" \
        "$(line_count "$TMP/log_tracks.jsonl")" || return 1
    # Compression can move a crossing by a frame, but not change the count.
    expect_equal "crossing log lines" "$(line_count "$TMP/cross.jsonl")" \
        "$(line_count "$TMP/log_cross.jsonl")"
}

pipeline_file_visualization() {
    ffmpeg -loglevel error -i "$TMP/sample.mp4" -f rawvideo \
            -pix_fmt bgr24 - \
        | tee >(py "$TOOLS/rect_detect.py" | py "$TOOLS/centroid_tracker.py" \
                | tee "$TMP/tracks.fifo" \
                | py "$TOOLS/line_crossing.py" --line-x 320 \
                > "$TMP/cross.fifo") \
        | py "$TOOLS/draw_tracks.py" --tracks "$TMP/tracks.fifo" \
        | py "$TOOLS/draw_crossings.py" --crossings "$TMP/cross.fifo" \
        | ffmpeg -y -loglevel error -f rawvideo -pixel_format bgr24 \
            -video_size "${WIDTH}x${HEIGHT}" -framerate 25 -i - \
            -c:v libx264 -pix_fmt yuv420p "$TMP/result.mp4"
}

test_file_with_visualization() {
    pipeline_file_visualization || return 1
    expect_equal "result.mp4 frames" "$FRAMES" \
        "$(mp4_frames "$TMP/result.mp4")"
}

pipeline_early_close() {
    py "$TOOLS/bottle_gen.py" --frames 2000 \
        | tee >(py "$TOOLS/rect_detect.py" | py "$TOOLS/centroid_tracker.py" \
                | tee "$TMP/tracks.fifo" \
                | py "$TOOLS/line_crossing.py" > "$TMP/cross.fifo") \
        | py "$TOOLS/draw_tracks.py" --tracks "$TMP/tracks.fifo" \
        | py "$TOOLS/draw_crossings.py" --crossings "$TMP/cross.fifo" \
        | head -c 5000000 > /dev/null
}

test_early_close() {
    pipeline_early_close 2> "$TMP/early.log"
    # Let the process substitution finish.
    sleep 1
    if grep -E "Traceback|Exception" "$TMP/early.log"; then
        fail "a tool crashed when the reader closed the pipe"
        return 1
    fi
    if pgrep -f "$TMP/" > /dev/null; then
        pgrep -fl "$TMP/"
        fail "processes left after the pipeline ended"
    fi
}

test_data_to_file() {
    printf 'hello\n{"a": 1}\n\nno newline' \
        | py "$TOOLS/data_to_file.py" -o "$TMP/text.log" || return 1
    expect_equal "text log" "$(printf 'hello\n{"a": 1}\n\nno newline\n')" \
        "$(cat "$TMP/text.log")" || return 1
    local code
    head -c 100000 "$TMP/sample.mp4" \
        | py "$TOOLS/data_to_file.py" -o "$TMP/bad.log" 2> /dev/null
    code=$?
    expect_equal "exit code on video input" 1 "$code"
}


# ---- Main ----

echo "Python: $PYTHON"
echo "Preparing inputs..."
if ! run_with_timeout prepare_inputs > "$LOG" 2>&1; then
    echo "error: could not prepare test inputs" >&2
    cat "$LOG" >&2
    exit 1
fi
echo

run_test "all tools compile" test_compile
run_test "generator: output size" test_generator_size
run_test "generator: --duration" test_generator_duration
run_test "generator: invalid arguments" test_generator_errors
run_test "rect_detect: boxes and format" test_detector
run_test "centroid_tracker: stable IDs" test_tracker
run_test "line_crossing: matches expected crossings" test_line_crossing
run_test "line_crossing: right to left" test_line_crossing_right_to_left
run_test "live: generator -> detection -> draw_detection" \
    test_live_draw_detection
run_test "live: generator -> tracking -> draw_tracks" test_live_draw_tracks
run_test "draw_crossings: sparse input == --all-frames" \
    test_draw_crossings_sparse
run_test "mp4 file: pipeline without visualization, logs" \
    test_file_without_visualization
run_test "mp4 file: pipeline with visualization" test_file_with_visualization
run_test "early close of the reader" test_early_close
run_test "data_to_file: text as is, rejects video" test_data_to_file

echo
echo "Passed: $PASSED, failed: $FAILED"
if [[ $FAILED -gt 0 ]]; then
    printf '  - %s\n' "${FAILED_NAMES[@]}"
    exit 1
fi

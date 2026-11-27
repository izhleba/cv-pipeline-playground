# CV Pipeline Playground

## Goals

We are building a demo application. The application does three things:

1. It takes a video stream as input.
2. It runs analytics on the video.
3. It produces a report.

### Main value: a configurable processing graph

The pipeline is a set of processing steps. The steps form a graph. A graph here means a set of steps and the links that pass data between them.

You set up the graph in a configuration. You do not need to change code to add, remove, or reorder steps.

### Example and extensibility

- The first example will run in a synthetic test environment. "Synthetic" means we generate the test video and data ourselves.
- The test environment is only an example. The architecture must not depend on it.
- It must be easy to add new steps and new input sources.
- It must be easy to change the graph through configuration.

## Setup

You need Python 3 and FFmpeg. FFmpeg gives you the `ffplay` video player.

1. Create a virtual environment in the project folder:

   ```bash
   python3 -m venv .venv
   source .venv/bin/activate
   ```

2. Install the Python libraries:

   ```bash
   pip install -r requirements.txt
   ```

## Tools

### `tools/bottle_gen.py`: test video generator

This script makes a synthetic video. Rectangles ("bottles") move from left to right on a conveyor belt.

Each rectangle belongs to a class. Each class has its own color. By default there is 1 class, so all rectangles have the same color. With more classes, the script picks a random class for each new rectangle. `--class-w` sets the probability of each class.

The script writes raw frames. Each pixel has 3 bytes in BGR order (`bgr24`). By default, it writes to stdout. You can send the output straight to `ffplay`:

```bash
python3 tools/bottle_gen.py | ffplay -autoexit -f rawvideo -pixel_format bgr24 -video_size 640x480 -framerate 25 -i -
```

If you change `--size` or `--fps`, pass the same values to `ffplay`.

Three classes with different probabilities:

```bash
python3 tools/bottle_gen.py --classes 3 --class-w 0.1 0.7 0.2 | ffplay -autoexit -f rawvideo -pixel_format bgr24 -video_size 640x480 -framerate 25 -i -
```

Arguments:

| Argument | Default | Meaning |
| --- | --- | --- |
| `--frames N` | 200 | Number of frames. |
| `--duration SEC` | not set | Video length in seconds. Cannot be used with `--frames`. |
| `--speed PX` | 4.0 | Conveyor speed in pixels per frame. Fractions work, for example `0.5` or `4.5`. |
| `--classes N` | 1 | Number of rectangle classes. |
| `--class-w W ...` | `1` | Probability of each class. Give one value per class. The values must sum to 1. Example: `--class-w 0.1 0.7 0.2`. |
| `--seed N` | 0 | Random seed. The same seed gives the same video. |
| `--fps FPS` | 25 | Frame rate. |
| `--size WxH` | 640x480 | Frame width and height. |
| `-o`, `--output PATH` | `-` | Output file. `-` means stdout. |

### `tools/rect_detect.py`: mock rectangle detector

A mock detector is a simple stand-in for a real detector. It lets us build the pipeline before we have a real model.

The script reads raw `bgr24` frames from stdin. For each frame it does three steps:

1. It makes a mask of pixels inside a color range. The range is in HSV (hue, saturation, value). The default range keeps strong colors and skips the gray belt and background.
2. It finds connected areas in the mask with `cv2.connectedComponentsWithStats`.
3. It reports each area as class `rectangle`, with a bounding box and a random probability `p` from 0.7 to 0.99.

The output is JSON Lines: one JSON object per line, one line per frame. A bounding box is `[x, y, w, h]`: the top-left corner, the width, and the height in pixels.

```json
{"frame": 0, "detections": [{"class": "rectangle", "bbox": [159, 167, 67, 122], "p": 0.778}]}
```

Print detections for a short video:

```bash
python3 tools/bottle_gen.py --frames 5 | python3 tools/rect_detect.py
```

| Argument | Default | Meaning |
| --- | --- | --- |
| `--size WxH` | 640x480 | Frame size. Must match the input video. |
| `--hsv-lower H,S,V` | `0,80,50` | Lower bound of the color mask. H is 0-180, S and V are 0-255. |
| `--hsv-upper H,S,V` | `180,255,255` | Upper bound of the color mask. |
| `--min-area N` | 50 | Ignore areas smaller than N pixels. |
| `--seed N` | 0 | Random seed for `p`. |
| `-i`, `--input PATH` | `-` | Input video file. `-` means stdin. |
| `-o`, `--output PATH` | `-` | Output detections file. `-` means stdout. |

### `tools/draw_detection.py`: draw boxes on the video

The script reads raw `bgr24` frames from stdin and detections from a file (`--detections`). It draws each box with its class and `p`. It writes the frames to stdout. Frame N gets the boxes from line N of the detections.

The detections can come from a file or from a named pipe. A named pipe (FIFO) is a special file that one process writes and another process reads at the same time.

Live pipeline. `tee` copies the video to the detector and to the drawing tool:

```bash
mkfifo /tmp/det.fifo
python3 tools/bottle_gen.py --classes 3 --class-w 0.1 0.7 0.2 \
    | tee >(python3 tools/rect_detect.py > /tmp/det.fifo) \
    | python3 tools/draw_detection.py --detections /tmp/det.fifo \
    | ffplay -autoexit -f rawvideo -pixel_format bgr24 -video_size 640x480 -framerate 25 -i -
```

You create the FIFO once. You can reuse it for later runs.

Step by step, with files:

```bash
python3 tools/bottle_gen.py --classes 3 --class-w 0.1 0.7 0.2 > /tmp/video.bgr
python3 tools/rect_detect.py < /tmp/video.bgr > /tmp/det.jsonl
python3 tools/draw_detection.py --detections /tmp/det.jsonl < /tmp/video.bgr \
    | ffplay -autoexit -f rawvideo -pixel_format bgr24 -video_size 640x480 -framerate 25 -i -
```

| Argument | Default | Meaning |
| --- | --- | --- |
| `-d`, `--detections PATH` | required | Detections file or named pipe. |
| `--size WxH` | 640x480 | Frame size. Must match the input video. |
| `-i`, `--input PATH` | `-` | Input video file. `-` means stdin. |
| `-o`, `--output PATH` | `-` | Output video file. `-` means stdout. |

### `tools/common/`: shared code

This package holds code that more than one tool uses. Put new shared code here.

- `pipe_io.py` reads and writes frames and detections, and it parses common arguments.

## Development history

We build the project step by step. We update this section after each step.

1. **Test environment.** Create a synthetic test environment to develop and check the pipeline.
   - Added `tools/bottle_gen.py`. It generates a video of rectangles moving on a conveyor.
   - Added `tools/rect_detect.py`. It is a mock detector that finds rectangles by color.
   - Added `tools/draw_detection.py`. It draws the detected boxes on the video.

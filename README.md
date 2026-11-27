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

## Development history

We build the project step by step. We update this section after each step.

1. **Test environment.** Create a synthetic test environment to develop and check the pipeline.
   - Added `tools/bottle_gen.py`. It generates a video of rectangles moving on a conveyor.

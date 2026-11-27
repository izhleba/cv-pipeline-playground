# CV Pipeline Playground

## How to run

You need Docker. The image has all the libraries: Python, FFmpeg, OpenCV, and LiteGraph.js.

1. Start the app:

   ```bash
   docker compose up --build -d
   ```

   If port 8000 is busy, choose another port: `PORT=8080 docker compose up --build -d`.

2. Open http://localhost:8000 in a browser.

3. The `line_crossing.json` graph loads. Press **Run**. The video plays in the **Visualization** panel on the right.

4. To run `file_logs.json`, first create the test video `.local/sample.mp4` once:

   ```bash
   docker compose exec app sh -c "mkdir -p .local && python tools/bottle_gen.py --classes 3 --class-w 0.1 0.7 0.2 --frames 500 --speed 4.5 \
       | ffmpeg -y -loglevel error -f rawvideo -pixel_format bgr24 -video_size 640x480 -framerate 25 -i - \
       -c:v libx264 -pix_fmt yuv420p .local/sample.mp4"
   ```

   Then pick `file_logs.json` in the list and press **Run**. The logs go to `.local/` on your computer.

5. Stop the app:

   ```bash
   docker compose down
   ```

To run without Docker, see "Setup" and "Web UI" below.

Example: the `line_crossing.json` graph runs in the web UI. The video and the tracks log update live in the Visualization panel.

![Web UI example](docs/web-ui.gif)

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

## Pipeline framework

The `pipeline/` package runs a graph of tools from a JSON file. It checks the links and types, starts the tools, and connects them with pipes. See `PIPELINE_SPEC.md` for the graph format and rules.

```bash
python3 -m pipeline run graphs/line_crossing.json             # line crossing demo in ffplay, saves the tracks log
python3 -m pipeline run graphs/file_logs.json                 # .local/sample.mp4 in, logs to .local/
python3 -m pipeline run graphs/line_crossing.json --dry-run   # check the graph, print the commands
```

Paths in a graph file are relative to the folder of that file. So the graphs in `graphs/` use paths like `../tools/rect_detect.py`.

### Graph file format

One JSON file holds the whole graph. The structure:

```text
{
  "params": { name: value }              shared values, used in commands as ${name}
  "types":  { type_id: {description} }   data types that flow through pipes
  "nodes": {
    node_id: {
      "cmd":     [argv strings]          the command of one tool
      "inputs":  { port: {type, bind} }  input ports
      "outputs": { port: {type, bind} }  output ports
    }
  }
  "edges": [ {"from": "node.port", "to": "node.port"} ]   links from an output to an input
}
```

A port has two fields:

- `type`: a type id from `types`. An input can have a list of type ids. It then accepts any of them.
- `bind`: how the port reaches the tool.
  - `"stdin"` or `"stdout"`: the main pipe of the tool.
  - An argument name, for example `"--tracks"`. The framework adds `--tracks /dev/fd/N` to the command. `/dev/fd/N` is a path to a pipe. The tool opens it like a normal file.

A small example. Save it in `graphs/`. The generator makes a video. The detector finds rectangles. The detections go to a log file:

```json
{
  "params": {"size": "640x480"},
  "types": {
    "video/bgr24": {"description": "Raw frames, 3 bytes per pixel, BGR order. One record per frame."},
    "detections": {"description": "JSON Lines from rect_detect. One line per frame."}
  },
  "nodes": {
    "gen": {
      "cmd": ["python3", "../tools/bottle_gen.py", "--frames", "100", "--size", "${size}"],
      "inputs": {},
      "outputs": {"video": {"type": "video/bgr24", "bind": "stdout"}}
    },
    "detect": {
      "cmd": ["python3", "../tools/rect_detect.py", "--size", "${size}"],
      "inputs": {"video": {"type": "video/bgr24", "bind": "stdin"}},
      "outputs": {"detections": {"type": "detections", "bind": "stdout"}}
    },
    "det_log": {
      "cmd": ["python3", "../tools/data_to_file.py", "--output", "../.local/detections.jsonl"],
      "inputs": {"lines": {"type": "detections", "bind": "stdin"}},
      "outputs": {}
    }
  },
  "edges": [
    {"from": "gen.video", "to": "detect.video"},
    {"from": "detect.detections", "to": "det_log.lines"}
  ]
}
```

A node with two inputs uses `bind` with an argument for the second input. Here `draw_tracks` gets the video on stdin and the tracks through `--tracks`:

```json
"draw_tracks": {
  "cmd": ["python3", "../tools/draw_tracks.py", "--size", "${size}"],
  "inputs": {
    "video": {"type": "video/bgr24", "bind": "stdin"},
    "tracks": {"type": "tracks", "bind": "--tracks"}
  },
  "outputs": {"video": {"type": "video/bgr24", "bind": "stdout"}}
}
```

How the framework turns `graphs/line_crossing.json` into processes and pipes. Each box is one process. Each arrow is one pipe. The label shows the type and the bind of the input:

```mermaid
flowchart LR
    gen -- "video/bgr24 · stdin" --> detect
    gen -- "video/bgr24 · stdin" --> draw_tracks
    detect -- "detections · stdin" --> tracker
    tracker -- "tracks · stdin" --> line
    tracker -- "tracks · --tracks" --> draw_tracks
    tracker -- "tracks · stdin" --> tracks_log
    line -- "crossings · --crossings" --> draw_crossings
    draw_tracks -- "video/bgr24 · stdin" --> draw_crossings
    draw_crossings -- "video/bgr24 · stdin" --> player
```

The main rules:

- **Type check.** The output type must equal the input type or be in its list. Otherwise the framework stops before it starts any tool.
- **Fan-out.** One output can link to many inputs. The framework copies the stream to each of them, like `tee`. In the diagram, `gen` and `tracker` use fan-out.
- **Draft nodes.** A node without links is a draft. The framework skips it.
- **Open ports.** An open input of an active node is an error. An open output goes to `/dev/null` with a warning.
- **Errors.** If one tool fails, the framework stops all tools.

See `PIPELINE_SPEC.md` for all rules and limits.

## Web UI

The web UI shows a graph as nodes and links. You can change the graph and run it. The video plays in the browser.

How to use it:

1. Pick a graph in the list. The UI stops the running pipeline and loads the graph. The default graph is `graphs/line_crossing.json`.
2. Change parameters if you want. The top bar shows the graph parameters, for example `size` and `fps`. Each node shows the options of its command, for example `--line-x 320`. Click a value to edit it. Separate several values with spaces. Changes are used at the next **Run**. The graph file does not change.
3. Press **Add viewer** to add a viewer node. Drag a link from any `video` output to the viewer input. A viewer shows the video at that point of the graph.
4. Press **Run**. The **Visualization** panel on the right opens. It shows the video of each viewer. It also shows each log file of a `data_to_file` node: the number of lines and the last 20 lines. The file view updates every second. The pipeline log is at the bottom.
5. Press **Stop** to stop all tools.

You can collapse the Visualization panel, each video or file in it, and the pipeline log.

Limitations:

- The web UI mainly shows and runs a graph. To change the graph structure, edit the JSON file in `graphs/`.
- You cannot add tool nodes in the UI. The only node you can add is a viewer.
- In the UI you can: add a viewer, connect or delete links, remove a node, and edit parameters and node options.
- The UI does not save changes. They are used only for the next run.

A viewer node runs `tools/web_view.py`. It reads frames and keeps the latest frame as a JPEG file. The server sends this file to the browser as MJPEG (a stream of JPEG images). A node without links is a draft. The pipeline skips it.

Run the web UI with Docker. The image has Python, FFmpeg, OpenCV, and LiteGraph.js:

```bash
docker compose up --build              # open http://localhost:8000
PORT=8080 docker compose up --build    # use another host port
```

The `.local/` folder is mounted into the container, so the logs stay on your computer. You can also run the CLI and the tests in the container:

```bash
docker compose exec app python -m pipeline run graphs/file_logs.json
docker compose exec -e PYTHON=python app bash test/run_tests.sh
```

Run the web UI without Docker. First download LiteGraph.js once:

```bash
mkdir -p web/vendor
curl -o web/vendor/litegraph.min.js https://cdn.jsdelivr.net/npm/litegraph.js@0.7.18/build/litegraph.min.js
curl -o web/vendor/litegraph.css https://cdn.jsdelivr.net/npm/litegraph.js@0.7.18/css/litegraph.css
python3 web/server.py --port 8000
```

Docker has no display, so `ffplay` does not work there. When the web UI loads a graph, it replaces each `ffplay` node with a viewer node with the same name. The graph file does not change. So `graphs/line_crossing.json` also runs in the browser.

## Tests

Run all tests:

```bash
test/run_tests.sh
```

The script runs every tool and the main pipelines: live pipelines with named pipes, pipelines on an MP4 file, and early close of the video player. It checks the output sizes, the number of log lines, stable track IDs, and the exact crossing frames. It prints `PASS` or `FAIL` for each test. On a failure it shows the tool output. The exit code is 0 only if all tests pass.

The script needs `ffmpeg` and `ffprobe`. It uses `.venv/bin/python` if it exists. All files go to a temporary folder that the script removes at the end. Each test has a time limit of 60 seconds. Set `TEST_TIMEOUT` to change it.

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
2. It cleans the mask with a morphological opening. The opening removes thin noise, for example 1-pixel color fringes that video compression adds at rectangle edges.
3. It finds connected areas in the mask with `cv2.connectedComponentsWithStats`.
4. It reports each area as class `rectangle`, with a bounding box and a random probability `p` from 0.7 to 0.99.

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
| `--open-kernel N` | 3 | Size of the morphological opening kernel. The opening removes mask details thinner than N pixels, for example color fringes from video compression. `0` or `1` turns it off. |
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

### `tools/centroid_tracker.py`: centroid tracker

A tracker follows objects from frame to frame. It gives each object a track ID. The ID stays the same while the object moves.

The script reads detections (JSON Lines from `rect_detect`) from stdin. It writes the same records to stdout and adds `track_id` to each detection:

```json
{"frame": 0, "detections": [{"class": "rectangle", "bbox": [159, 167, 67, 122], "p": 0.778, "track_id": 1}]}
```

The algorithm is a centroid tracker. A centroid is the center point of a box. For each frame:

1. Compute the distance from each known track to each new centroid.
2. Match pairs from the closest to the farthest. Each track and each detection is used once. A pair does not match if the distance is larger than `--max-distance` or the classes differ.
3. A detection without a match starts a new track with a new ID.
4. A track without a match waits for `--max-disappeared` frames. Then the tracker removes it.

Print tracks for a short video:

```bash
python3 tools/bottle_gen.py --frames 5 | python3 tools/rect_detect.py | python3 tools/centroid_tracker.py
```

| Argument | Default | Meaning |
| --- | --- | --- |
| `--max-distance PX` | 50 | Largest centroid move between two frames that still counts as the same object. Must be larger than `--speed` of the video. |
| `--max-disappeared N` | 10 | Remove a track after it is not seen for N frames. |
| `-i`, `--input PATH` | `-` | Input detections file. `-` means stdin. |
| `-o`, `--output PATH` | `-` | Output tracks file. `-` means stdout. |

### `tools/draw_tracks.py`: draw tracks on the video

The script reads raw `bgr24` frames from stdin and tracks from a file (`--tracks`). It writes the frames to stdout. On each frame it draws:

- the box of each object with its track ID;
- the trajectory: the path of the box center over the last `--track-tail` frames.

Each track has its own color. Older parts of the trajectory are thinner and more transparent, so the tail slowly fades out.

Full pipeline: generator, detection, tracking, visualization:

```bash
mkfifo /tmp/tracks.fifo
python3 tools/bottle_gen.py --classes 3 --class-w 0.1 0.7 0.2 --speed 4.5 \
    | tee >(python3 tools/rect_detect.py | python3 tools/centroid_tracker.py > /tmp/tracks.fifo) \
    | python3 tools/draw_tracks.py --tracks /tmp/tracks.fifo \
    | ffplay -autoexit -f rawvideo -pixel_format bgr24 -video_size 640x480 -framerate 25 -i -
```

Step by step, with files:

```bash
python3 tools/bottle_gen.py --classes 3 --class-w 0.1 0.7 0.2 > /tmp/video.bgr
python3 tools/rect_detect.py < /tmp/video.bgr | python3 tools/centroid_tracker.py > /tmp/tracks.jsonl
python3 tools/draw_tracks.py --tracks /tmp/tracks.jsonl --track-tail 20 < /tmp/video.bgr \
    | ffplay -autoexit -f rawvideo -pixel_format bgr24 -video_size 640x480 -framerate 25 -i -
```

| Argument | Default | Meaning |
| --- | --- | --- |
| `-t`, `--tracks PATH` | required | Tracks file or named pipe. |
| `--track-tail N` | 50 | Trajectory length in frames. `--track_tail` also works. |
| `--size WxH` | 640x480 | Frame size. Must match the input video. |
| `-i`, `--input PATH` | `-` | Input video file. `-` means stdin. |
| `-o`, `--output PATH` | `-` | Output video file. `-` means stdout. |

### `tools/line_crossing.py`: line crossing detector

The script counts objects that cross a vertical line. You set the line position with `--line-x`.

A crossing counts only when the whole bounding box passes the line. The box must first be fully on one side of the line, and later fully on the other side. Each track is counted at most once. An object that first appears on the line is not counted, because we did not see it fully on one side.

The script reads tracks (JSON Lines from `centroid_tracker`) from stdin. By default it writes a JSON line only for frames with a crossing. The line has the frame number, the line position, the tracks that crossed in this frame, and the total count so far:

```json
{"frame": 107, "line_x": 320, "crossings": [{"track_id": 5, "class": "rectangle", "direction": "left_to_right"}], "total": 3}
```

`direction` is `left_to_right` or `right_to_left`.

With `--all-frames`, the script writes a line for every frame. Frames without crossings then have `"crossings": []`.

Print the crossings:

```bash
python3 tools/bottle_gen.py | python3 tools/rect_detect.py | python3 tools/centroid_tracker.py \
    | python3 tools/line_crossing.py --line-x 320
```

| Argument | Default | Meaning |
| --- | --- | --- |
| `--line-x X` | 320 | X position of the vertical line in pixels. |
| `--all-frames` | off | Write a line for every frame, also without crossings. |
| `-i`, `--input PATH` | `-` | Input tracks file. `-` means stdin. |
| `-o`, `--output PATH` | `-` | Output crossings file. `-` means stdout. |

### `tools/draw_crossings.py`: draw the line and the last crossing

The script reads raw `bgr24` frames from stdin and crossings from a file (`--crossings`). It writes the frames to stdout. On each frame it draws:

- the vertical line (the position comes from the crossings data);
- next to the line: the track ID and frame number of the last crossing, and the total count.

The line turns green for a few frames after each crossing.

The crossings stream can skip frames. The script reads it in the background and draws the last crossing it knows. It never waits for crossings, so the video does not stop. A crossing is shown from its own frame or later, never earlier. In a live pipeline the analysis runs a bit behind the video, so a crossing can appear a few frames late. The label still shows the real frame number.

Before the first crossing arrives, the script draws the line at `--line-x`. After that it takes the line position from the crossings data.

| Argument | Default | Meaning |
| --- | --- | --- |
| `-c`, `--crossings PATH` | required | Crossings file or named pipe. |
| `--line-x X` | 320 | Line position before the first crossing arrives. Use the same value as in `line_crossing`. |
| `--size WxH` | 640x480 | Frame size. Must match the input video. |
| `-i`, `--input PATH` | `-` | Input video file. `-` means stdin. |
| `-o`, `--output PATH` | `-` | Output video file. `-` means stdout. |

### `tools/data_to_file.py`: save pipeline data to a log file

The script saves pipeline data to a log file. It reads text lines from stdin and writes them to the file as they are. In the pipeline each line is the data of one processed frame, for example the output of `rect_detect`, `centroid_tracker`, or `line_crossing`.

The script writes each line to the file at once. If the pipeline stops, the log still has every frame processed so far.

The script does not check the content of the lines. It only checks that the input is UTF-8 text split into lines. If it is not, the script stops with an error and exit code 1. For example, this happens if you send raw video to it.

Save the detection log:

```bash
python3 tools/bottle_gen.py | python3 tools/rect_detect.py | python3 tools/data_to_file.py --output /tmp/det.jsonl
```

With `--pass-through`, the script also writes each line to stdout. Then you can put it in the middle of a pipeline. This command saves the tracks log and the crossings log in one run:

```bash
python3 tools/bottle_gen.py | python3 tools/rect_detect.py | python3 tools/centroid_tracker.py \
    | python3 tools/data_to_file.py --output /tmp/tracks.jsonl --pass-through \
    | python3 tools/line_crossing.py --line-x 320 \
    | python3 tools/data_to_file.py --output /tmp/crossings.jsonl
```

| Argument | Default | Meaning |
| --- | --- | --- |
| `-o`, `--output PATH` | required | Log file. |
| `-a`, `--append` | off | Add to the end of the file instead of overwriting it. |
| `--pass-through` | off | Also write each line to stdout. |

### `tools/web_view.py`: show video in the browser

`web_view` reads raw frames from stdin. It keeps the latest frame as `<name>.jpg` in the folder from `WEB_VIEW_DIR` (default `/tmp/web_view`). It plays at `--fps`, like `ffplay`. The web UI adds this tool as a viewer node. See "Web UI".

```bash
python3 tools/bottle_gen.py | python3 tools/web_view.py --name test
```

### Full pipeline: line crossing demo

This command runs all steps and shows the result in `ffplay`:

1. `bottle_gen` makes the video.
2. `tee` sends one copy of the video to the analysis branch and one copy to the drawing tools.
3. In the analysis branch, `rect_detect` finds the rectangles and `centroid_tracker` gives them track IDs.
4. The second `tee` sends the tracks to `draw_tracks` through `/tmp/tracks.fifo` and to `line_crossing`.
5. `line_crossing` sends the crossings to `draw_crossings` through `/tmp/cross.fifo`.
6. `draw_tracks` and then `draw_crossings` draw everything on the video.

Create the named pipes once:

```bash
mkfifo /tmp/tracks.fifo /tmp/cross.fifo
```

Run the pipeline:

```bash
python3 tools/bottle_gen.py --classes 3 --class-w 0.1 0.7 0.2 --frames 500 \
    | tee >(python3 tools/rect_detect.py | python3 tools/centroid_tracker.py \
            | tee /tmp/tracks.fifo | python3 tools/line_crossing.py --line-x 320 > /tmp/cross.fifo) \
    | python3 tools/draw_tracks.py --tracks /tmp/tracks.fifo \
    | python3 tools/draw_crossings.py --crossings /tmp/cross.fifo \
    | ffplay -autoexit -f rawvideo -pixel_format bgr24 -video_size 640x480 -framerate 25 -i -
```

### Run the pipeline on a video file

Keep local files (videos, logs, results) in `.local/`. Git ignores this folder.

`ffmpeg` reads the video file and sends raw `bgr24` frames to the pipeline. This works for any video format that `ffmpeg` can read.

Make a sample video once:

```bash
mkdir -p .local
python3 tools/bottle_gen.py --classes 3 --class-w 0.1 0.7 0.2 --frames 500 --speed 4.5 \
    | ffmpeg -y -loglevel error -f rawvideo -pixel_format bgr24 -video_size 640x480 -framerate 25 -i - \
        -c:v libx264 -pix_fmt yuv420p .local/sample.mp4
```

Without visualization. The pipeline saves the logs of all steps:

```bash
ffmpeg -loglevel error -i .local/sample.mp4 -f rawvideo -pix_fmt bgr24 - \
    | python3 tools/rect_detect.py \
    | python3 tools/data_to_file.py --output .local/detections.jsonl --pass-through \
    | python3 tools/centroid_tracker.py \
    | python3 tools/data_to_file.py --output .local/tracks.jsonl --pass-through \
    | python3 tools/line_crossing.py --line-x 320 \
    | python3 tools/data_to_file.py --output .local/crossings.jsonl
```

With visualization in `ffplay` (create the named pipes once with `mkfifo /tmp/tracks.fifo /tmp/cross.fifo`):

```bash
ffmpeg -loglevel error -i .local/sample.mp4 -f rawvideo -pix_fmt bgr24 - \
    | tee >(python3 tools/rect_detect.py | python3 tools/centroid_tracker.py \
            | tee /tmp/tracks.fifo | python3 tools/line_crossing.py --line-x 320 > /tmp/cross.fifo) \
    | python3 tools/draw_tracks.py --tracks /tmp/tracks.fifo \
    | python3 tools/draw_crossings.py --crossings /tmp/cross.fifo \
    | ffplay -autoexit -f rawvideo -pixel_format bgr24 -video_size 640x480 -framerate 25 -i -
```

To save the visualization to a file, replace the last `ffplay` line with:

```bash
    | ffmpeg -y -loglevel error -f rawvideo -pixel_format bgr24 -video_size 640x480 -framerate 25 -i - \
        -c:v libx264 -pix_fmt yuv420p .local/result.mp4
```

Compression changes the video a little. Results from the MP4 file can differ from the raw generator output by about one frame at crossings.

### `tools/common/`: shared code

This package holds code that more than one tool uses. Put new shared code here.

- `pipe_io.py` reads and writes frames and JSON Lines records, opens files or stdin/stdout, and parses common arguments.
- `drawing.py` draws boxes with labels, text blocks, and semi-transparent lines, and picks a color for each track ID.

## Development history

We build the project step by step. We update this section after each step.

1. **Test environment.** Create a synthetic test environment to develop and check the pipeline.
   - Added `tools/bottle_gen.py`. It generates a video of rectangles moving on a conveyor.
   - Added `tools/rect_detect.py`. It is a mock detector that finds rectangles by color.
   - Added `tools/draw_detection.py`. It draws the detected boxes on the video.
   - Added `tools/centroid_tracker.py`. It gives each detected object a track ID.
   - Added `tools/draw_tracks.py`. It draws track IDs and fading trajectories on the video.
   - Added `tools/line_crossing.py`. It counts tracks that fully cross a vertical line.
   - Added `tools/draw_crossings.py`. It draws the line and the last crossing on the video.
   - Added `tools/data_to_file.py`. It saves pipeline data to a log file, one line per frame.
   - Added the `.local/` folder for local files. Added commands that run the pipeline on a video file through `ffmpeg`.
   - `rect_detect` now cleans the mask with a morphological opening. Without it, compressed video gave extra thin boxes and extra track IDs.
   - Added `test/run_tests.sh`. It runs end-to-end tests of all tools and pipelines.
2. **Pipeline framework.** Run a graph of tools from a JSON file (`PIPELINE_SPEC.md`).
   - Added `pipeline/` and two example graphs in `graphs/`.
3. **Web UI and Docker.** Edit and run a graph in the browser and watch the video there.
   - Added `web/` with a LiteGraph.js graph editor and a small HTTP server.
   - Added `tools/web_view.py`. It sends video to the browser.
   - Added a `Dockerfile` and `compose.yaml`.
   - The web UI shows log files of `data_to_file` nodes while they grow.
   - The web UI loads a graph when you pick it. You can edit graph parameters and node options before a run.
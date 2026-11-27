# Pipeline framework: short spec

Status: implemented in `pipeline/`. Example graphs are in `graphs/`. Paths in them are relative to `graphs/`, for example `../tools/bottle_gen.py`.

## Idea

The project has two layers.

1. **Tools.** Each tool is a separate program in `tools/`. It reads data from a pipe and writes data to a pipe, like a Unix command. A tool can be written in any language. `ffmpeg` and `ffplay` are tools too.
2. **Framework.** A Python package `pipeline/`. It reads a graph from a JSON file, checks the links, starts the tools, and connects them with pipes.

A graph is a set of nodes and the links (edges) between them.

```bash
python3 -m pipeline run graphs/line_crossing.json
python3 -m pipeline run graphs/line_crossing.json --dry-run
```

`--dry-run` checks the graph and prints the start order and the final command of each node. It does not start anything.

## Graph file

One JSON file holds the whole graph. It has four sections:

| Section | What it holds |
| --- | --- |
| `params` | Shared values, for example frame size. Use them in commands as `${name}`. |
| `types` | Data types. Each type has an id and a text description. |
| `nodes` | Nodes. Each node runs one tool. |
| `edges` | Links from an output port to an input port. |

### Types

A data type names the data that flows through a pipe. The `description` is the spec for tool authors. It says the format and whether the stream has one record per frame or only some frames ("sparse").

```json
"crossings": {"description": "JSON Lines from line_crossing. Sparse: a line only for frames with a crossing."}
```

### Nodes

A node is a full, ready-to-run instance of a tool. To make a variant, copy the node, give it a new id, and change it.

| Field | Meaning |
| --- | --- |
| `cmd` | The command as a list of strings (argv). `python3` is replaced by the Python that runs the framework. |
| `inputs` | Input ports: `name -> {type, bind}`. |
| `outputs` | Output ports: `name -> {type, bind}`. |

A port field:

- `type`: one type id. An input port can also have a list of type ids. It then accepts any of them.
- `bind`: how the port reaches the tool:
  - `"stdin"` or `"stdout"`: the main pipe.
  - an argument name, for example `"--tracks"`: the framework adds `--tracks /dev/fd/N` to the command. `/dev/fd/N` is a path to an unnamed pipe. The tool opens it like a normal file.

### Edges

```json
{"from": "tracker.tracks", "to": "line.tracks"}
```

The format is `node_id.port_name`.

## Rules

- **Type check.** A link is valid when the output type equals the input type, or is in the input's list. Otherwise the framework stops with an error before it starts any tool.
- **Draft nodes.** A node without any link is a draft. The framework skips it.
- **Open ports.** An active node with an open input is an error. An open output goes to `/dev/null`, and the framework prints a warning.
- **Fan-out.** One output can link to many inputs. The framework copies the stream to each of them, like `tee`.
- **Paths.** Relative paths are relative to the folder of the graph file. Every tool runs in that folder.
- **Logs.** Each tool writes logs to stderr. The framework prints them with the node id in front. Data goes only through ports.
- **End.** The graph runs until the input ends (EOF, end of file).
- **Errors.** If one tool fails, the framework stops all tools (fail-fast). One exception: if a final node (a node without outputs) exits with code 0, the other tools may die on a closed pipe (SIGPIPE). That is a normal stop. For example, this happens when you close the `ffplay` window.

## Example 1: line crossing demo with visualization

This graph does the same as the "Full pipeline: line crossing demo" command in `README.md`. It also saves the tracks to a log. The node `draw_det` has no links, so it is a draft and does not run.

```json
{
  "params": {"size": "640x480", "fps": "25"},

  "types": {
    "video/bgr24": {"description": "Raw frames, 3 bytes per pixel, BGR order. Size comes from params. One record per frame."},
    "detections": {"description": "JSON Lines from rect_detect. One line per frame."},
    "tracks": {"description": "JSON Lines from centroid_tracker: detections plus track_id. One line per frame."},
    "crossings": {"description": "JSON Lines from line_crossing. Sparse: a line only for frames with a crossing."}
  },

  "nodes": {
    "gen": {
      "cmd": ["python3", "tools/bottle_gen.py", "--classes", "3", "--class-w", "0.1", "0.7", "0.2",
              "--frames", "500", "--size", "${size}", "--fps", "${fps}"],
      "inputs": {},
      "outputs": {"video": {"type": "video/bgr24", "bind": "stdout"}}
    },
    "detect": {
      "cmd": ["python3", "tools/rect_detect.py", "--size", "${size}"],
      "inputs": {"video": {"type": "video/bgr24", "bind": "stdin"}},
      "outputs": {"detections": {"type": "detections", "bind": "stdout"}}
    },
    "tracker": {
      "cmd": ["python3", "tools/centroid_tracker.py"],
      "inputs": {"detections": {"type": "detections", "bind": "stdin"}},
      "outputs": {"tracks": {"type": "tracks", "bind": "stdout"}}
    },
    "line": {
      "cmd": ["python3", "tools/line_crossing.py", "--line-x", "320"],
      "inputs": {"tracks": {"type": "tracks", "bind": "stdin"}},
      "outputs": {"crossings": {"type": "crossings", "bind": "stdout"}}
    },
    "draw_tracks": {
      "cmd": ["python3", "tools/draw_tracks.py", "--size", "${size}"],
      "inputs": {
        "video": {"type": "video/bgr24", "bind": "stdin"},
        "tracks": {"type": "tracks", "bind": "--tracks"}
      },
      "outputs": {"video": {"type": "video/bgr24", "bind": "stdout"}}
    },
    "draw_crossings": {
      "cmd": ["python3", "tools/draw_crossings.py", "--line-x", "320", "--size", "${size}"],
      "inputs": {
        "video": {"type": "video/bgr24", "bind": "stdin"},
        "crossings": {"type": "crossings", "bind": "--crossings"}
      },
      "outputs": {"video": {"type": "video/bgr24", "bind": "stdout"}}
    },
    "player": {
      "cmd": ["ffplay", "-autoexit", "-f", "rawvideo", "-pixel_format", "bgr24",
              "-video_size", "${size}", "-framerate", "${fps}", "-i", "-"],
      "inputs": {"video": {"type": "video/bgr24", "bind": "stdin"}},
      "outputs": {}
    },
    "tracks_log": {
      "cmd": ["python3", "tools/data_to_file.py", "--output", ".local/tracks.jsonl"],
      "inputs": {"lines": {"type": ["detections", "tracks", "crossings"], "bind": "stdin"}},
      "outputs": {}
    },
    "draw_det": {
      "cmd": ["python3", "tools/draw_detection.py", "--size", "${size}"],
      "inputs": {
        "video": {"type": "video/bgr24", "bind": "stdin"},
        "detections": {"type": "detections", "bind": "--detections"}
      },
      "outputs": {"video": {"type": "video/bgr24", "bind": "stdout"}}
    }
  },

  "edges": [
    {"from": "gen.video", "to": "detect.video"},
    {"from": "gen.video", "to": "draw_tracks.video"},
    {"from": "detect.detections", "to": "tracker.detections"},
    {"from": "tracker.tracks", "to": "line.tracks"},
    {"from": "tracker.tracks", "to": "draw_tracks.tracks"},
    {"from": "tracker.tracks", "to": "tracks_log.lines"},
    {"from": "line.crossings", "to": "draw_crossings.crossings"},
    {"from": "draw_tracks.video", "to": "draw_crossings.video"},
    {"from": "draw_crossings.video", "to": "player.video"}
  ]
}
```

Data flow:

```mermaid
flowchart LR
    gen --> detect --> tracker --> line --> draw_crossings
    gen --> draw_tracks
    tracker --> draw_tracks --> draw_crossings --> player
    tracker --> tracks_log
```

## Example 2: video file in, logs out, no window

The source is `ffmpeg`. It reads a video file and sends raw frames. Each analysis step writes its own log. You do not need `--pass-through` in `data_to_file`: fan-out copies the stream for you. The `types` section is the same as in Example 1, so it is shortened here.

```json
{
  "params": {"size": "640x480", "input": ".local/sample.mp4"},

  "types": {"...": "same as Example 1"},

  "nodes": {
    "src": {
      "cmd": ["ffmpeg", "-loglevel", "error", "-i", "${input}", "-f", "rawvideo", "-pix_fmt", "bgr24", "-"],
      "inputs": {},
      "outputs": {"video": {"type": "video/bgr24", "bind": "stdout"}}
    },
    "detect": {
      "cmd": ["python3", "tools/rect_detect.py", "--size", "${size}"],
      "inputs": {"video": {"type": "video/bgr24", "bind": "stdin"}},
      "outputs": {"detections": {"type": "detections", "bind": "stdout"}}
    },
    "tracker": {
      "cmd": ["python3", "tools/centroid_tracker.py"],
      "inputs": {"detections": {"type": "detections", "bind": "stdin"}},
      "outputs": {"tracks": {"type": "tracks", "bind": "stdout"}}
    },
    "line": {
      "cmd": ["python3", "tools/line_crossing.py", "--line-x", "320"],
      "inputs": {"tracks": {"type": "tracks", "bind": "stdin"}},
      "outputs": {"crossings": {"type": "crossings", "bind": "stdout"}}
    },
    "det_log": {
      "cmd": ["python3", "tools/data_to_file.py", "--output", ".local/detections.jsonl"],
      "inputs": {"lines": {"type": ["detections", "tracks", "crossings"], "bind": "stdin"}},
      "outputs": {}
    },
    "tracks_log": {
      "cmd": ["python3", "tools/data_to_file.py", "--output", ".local/tracks.jsonl"],
      "inputs": {"lines": {"type": ["detections", "tracks", "crossings"], "bind": "stdin"}},
      "outputs": {}
    },
    "cross_log": {
      "cmd": ["python3", "tools/data_to_file.py", "--output", ".local/crossings.jsonl"],
      "inputs": {"lines": {"type": ["detections", "tracks", "crossings"], "bind": "stdin"}},
      "outputs": {}
    }
  },

  "edges": [
    {"from": "src.video", "to": "detect.video"},
    {"from": "detect.detections", "to": "tracker.detections"},
    {"from": "detect.detections", "to": "det_log.lines"},
    {"from": "tracker.tracks", "to": "line.tracks"},
    {"from": "tracker.tracks", "to": "tracks_log.lines"},
    {"from": "line.crossings", "to": "cross_log.lines"}
  ]
}
```

Example of an error. Suppose you link `line.crossings` to `draw_tracks.tracks`. The framework stops before it starts any tool:

```text
error: edge line.crossings -> draw_tracks.tracks: type "crossings" does not match "tracks"
```

## Limitations and known issues

This is a test project. We accept these limits for now.

- **No frame format check.** Types do not check frame size or pixel format. All nodes must use the same `${size}`. `ffmpeg` in Example 2 does not resize. The video file must already have this size.
- **No recovery.** One failed tool stops the whole graph.
- **No sync between inputs.** The framework does not sync the inputs of a node. Each tool does it itself. `draw_tracks` reads tracks frame by frame. `draw_crossings` reads the sparse crossings in the background and never waits. A tool that waits for a sparse stream in the wrong way can hang the graph.
- **Deadlocks are possible.** A pipe holds about 64 KB, and one 640x480 frame is about 900 KB. So all branches move at the speed of the slowest one. In "diamond" graphs (two paths that split and join again), a node can wait on one input while its source waits on the other. Then the graph hangs. There is no timeout.
- **Type inheritance is not checked.** Types match only by exact id.
- **Copied ports can drift.** Port types are stored in every node. If you copy a node, its ports are copied too. Changing one copy does not change the others.
- **A single node does not run.** A graph with one node and no links does nothing, because that node is a draft.
- **macOS and Linux only.** Pipes use `/dev/fd/N`. There is no Windows support.

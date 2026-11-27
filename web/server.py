"""Web UI for the pipeline: graph editor, run/stop, video and log files.

    python3 web/server.py [--port 8000]
"""

import argparse
import json
import os
import signal
import subprocess
import sys
import threading
import time
from collections import deque
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Deque, Optional


ROOT = Path(__file__).resolve().parent.parent
WEB = ROOT / "web"
GRAPHS = ROOT / "graphs"
RUN_GRAPH = GRAPHS / ".web_run.json"
VIEW_DIR = Path(os.environ.get("WEB_VIEW_DIR", "/tmp/web_view"))
CONTENT_TYPES = {".html": "text/html", ".js": "text/javascript",
                 ".css": "text/css"}
STREAM_PERIOD = 0.02
TAIL_LINES = 20


class Runner:
    def __init__(self) -> None:
        self.proc: Optional[subprocess.Popen] = None
        self.logs: Deque[str] = deque(maxlen=300)

    def start(self, graph: dict) -> None:
        self.stop()
        RUN_GRAPH.write_text(json.dumps(graph, indent=2))
        VIEW_DIR.mkdir(parents=True, exist_ok=True)
        for old in VIEW_DIR.glob("*.jpg"):
            old.unlink()
        self.logs.clear()
        self.proc = subprocess.Popen(
            [sys.executable, "-m", "pipeline", "run", str(RUN_GRAPH)],
            cwd=ROOT, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            env={**os.environ, "WEB_VIEW_DIR": str(VIEW_DIR)},
            start_new_session=True)
        threading.Thread(target=self._read_logs, args=(self.proc,),
                         daemon=True).start()

    def _read_logs(self, proc: subprocess.Popen) -> None:
        for line in proc.stdout:
            self.logs.append(line.decode(errors="replace").rstrip())

    def stop(self) -> None:
        if self.proc and self.proc.poll() is None:
            os.killpg(self.proc.pid, signal.SIGTERM)
            self.proc.wait()

    def status(self) -> dict:
        code = self.proc.poll() if self.proc else None
        return {"running": bool(self.proc) and code is None, "code": code,
                "logs": list(self.logs)}


runner = Runner()


def node_output_file(node: str) -> Optional[Path]:
    """Return the --output file of a node in the last run graph."""
    if not RUN_GRAPH.is_file():
        return None
    spec = json.loads(RUN_GRAPH.read_text())["nodes"].get(node)
    if not spec:
        return None
    cmd = spec["cmd"]
    for flag in ("--output", "-o"):
        if flag in cmd[:-1]:
            return GRAPHS / cmd[cmd.index(flag) + 1]
    return None


def file_tail(path: Path) -> dict:
    lines = path.read_bytes().decode(errors="replace").splitlines()
    return {"count": len(lines), "tail": lines[-TAIL_LINES:]}


class Handler(BaseHTTPRequestHandler):
    def do_GET(self) -> None:
        path = self.path.split("?")[0]
        if path == "/":
            self.send_file(WEB / "index.html")
        elif path.startswith("/vendor/"):
            self.send_file(WEB / "vendor" / Path(path).name)
        elif path == "/api/graphs":
            names = sorted(p.name for p in GRAPHS.glob("[!.]*.json"))
            self.send_json(names)
        elif path.startswith("/api/graph/"):
            self.send_file(GRAPHS / Path(path).name)
        elif path == "/api/status":
            self.send_json(runner.status())
        elif path.startswith("/api/file/"):
            file = node_output_file(Path(path).name)
            if file and file.is_file():
                self.send_json(file_tail(file))
            else:
                self.send_json({"count": 0, "tail": []})
        elif path.startswith("/stream/"):
            self.stream(VIEW_DIR / f"{Path(path).name}.jpg")
        else:
            self.send_error(404)

    def do_POST(self) -> None:
        if self.path == "/api/run":
            length = int(self.headers["Content-Length"])
            runner.start(json.loads(self.rfile.read(length)))
            self.send_json({"ok": True})
        elif self.path == "/api/stop":
            runner.stop()
            self.send_json({"ok": True})
        else:
            self.send_error(404)

    def send_file(self, path: Path) -> None:
        if not path.is_file():
            self.send_error(404)
            return
        body = path.read_bytes()
        self.send_response(200)
        self.send_header("Content-Type",
                         CONTENT_TYPES.get(path.suffix, "application/json"))
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def send_json(self, data: object) -> None:
        body = json.dumps(data).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def stream(self, path: Path) -> None:
        self.send_response(200)
        self.send_header("Content-Type",
                         "multipart/x-mixed-replace; boundary=frame")
        self.end_headers()
        last_time = 0
        try:
            while True:
                try:
                    mtime = path.stat().st_mtime_ns
                    if mtime != last_time:
                        jpeg = path.read_bytes()
                        last_time = mtime
                        self.wfile.write(
                            b"--frame\r\nContent-Type: image/jpeg\r\n"
                            + f"Content-Length: {len(jpeg)}\r\n\r\n".encode()
                            + jpeg + b"\r\n")
                except FileNotFoundError:
                    pass
                time.sleep(STREAM_PERIOD)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def log_message(self, *args: object) -> None:
        pass


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=8000)
    port = parser.parse_args().port
    server = ThreadingHTTPServer(("0.0.0.0", port), Handler)
    server.daemon_threads = True
    print(f"open http://localhost:{port}", flush=True)
    try:
        server.serve_forever()
    finally:
        runner.stop()


if __name__ == "__main__":
    main()

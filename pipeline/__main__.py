import argparse
import json
import os
import re
import shlex
import subprocess
import sys
import threading
from pathlib import Path
from typing import IO, Any, Dict, List, Optional, Tuple


Port = Tuple[str, str]

CHUNK_SIZE = 1 << 16
PARAM = re.compile(r"\$\{(\w+)\}")


class GraphError(Exception):
    pass


def parse_ref(ref: str) -> Port:
    node, _, port = ref.partition(".")
    return node, port


def ref(port: Port) -> str:
    return f"{port[0]}.{port[1]}"


class Graph:
    def __init__(self, path: Path) -> None:
        data = json.loads(path.read_text())
        self.folder = path.resolve().parent
        self.params: Dict[str, str] = data.get("params", {})
        self.nodes: Dict[str, Dict[str, Any]] = data["nodes"]
        self.producer: Dict[Port, Port] = {}
        self.consumers: Dict[Port, List[Port]] = {}
        for edge in data.get("edges", []):
            self._add_edge(parse_ref(edge["from"]), parse_ref(edge["to"]))

        linked = {port[0] for port in self.producer} | \
            {port[0] for port in self.consumers}
        self.active = [node for node in self.nodes if node in linked]
        self.drafts = [node for node in self.nodes if node not in linked]
        for node in self.active:
            for name in self.nodes[node]["inputs"]:
                if (node, name) not in self.producer:
                    raise GraphError(f"input {node}.{name} is not linked")
        self.open_outputs = [
            (node, name) for node in self.active
            for name in self.nodes[node]["outputs"]
            if (node, name) not in self.consumers
        ]
        self.order = self._start_order()

    def _port(self, port: Port, kind: str) -> Dict[str, Any]:
        try:
            return self.nodes[port[0]][kind][port[1]]
        except KeyError:
            raise GraphError(f"unknown {kind[:-1]} port {ref(port)}")

    def _add_edge(self, src: Port, dst: Port) -> None:
        out_type = self._port(src, "outputs")["type"]
        in_type = self._port(dst, "inputs")["type"]
        accepted = in_type if isinstance(in_type, list) else [in_type]
        if out_type not in accepted:
            expected = ", ".join(f'"{t}"' for t in accepted)
            raise GraphError(f'edge {ref(src)} -> {ref(dst)}: type '
                             f'"{out_type}" does not match {expected}')
        if dst in self.producer:
            raise GraphError(f"input {ref(dst)} has more than one link")
        self.producer[dst] = src
        self.consumers.setdefault(src, []).append(dst)

    def _start_order(self) -> List[str]:
        deps = {node: {src[0] for dst, src in self.producer.items()
                       if dst[0] == node} for node in self.active}
        order: List[str] = []
        while deps:
            ready = [node for node, before in deps.items() if not before]
            if not ready:
                raise GraphError(f"cycle between nodes: {', '.join(deps)}")
            for node in ready:
                order.append(node)
                del deps[node]
            for before in deps.values():
                before.difference_update(ready)
        return order

    def command(self, node: str) -> List[str]:
        def param(match: "re.Match[str]") -> str:
            if match.group(1) not in self.params:
                raise GraphError(f"node {node}: unknown param "
                                 f"{match.group(0)}")
            return str(self.params[match.group(1)])

        cmd = [PARAM.sub(param, arg) for arg in self.nodes[node]["cmd"]]
        if cmd[0] == "python3":
            cmd[0] = sys.executable
        return cmd


def write_all(fd: int, data: bytes) -> None:
    view = memoryview(data)
    while view:
        view = view[os.write(fd, view):]


def fan_out(source: int, targets: List[int]) -> None:
    try:
        while True:
            chunk = os.read(source, CHUNK_SIZE)
            if not chunk:
                break
            for target in targets:
                write_all(target, chunk)
    except BrokenPipeError:
        pass
    finally:
        for fd in [source] + targets:
            os.close(fd)


def print_logs(node: str, stream: IO[bytes]) -> None:
    for line in stream:
        text = line.decode(errors="replace").rstrip("\n")
        print(f"[{node}] {text}", file=sys.stderr, flush=True)


def dry_run(graph: Graph) -> None:
    print("start order: " + ", ".join(graph.order))
    for node in graph.order:
        spec = graph.nodes[node]
        cmd = graph.command(node)
        lines = []
        for name, port in spec["inputs"].items():
            if port["bind"] != "stdin":
                cmd += [port["bind"], "/dev/fd/N"]
            lines.append(f"  {port['bind']} <- "
                         f"{ref(graph.producer[(node, name)])}")
        for name, port in spec["outputs"].items():
            if port["bind"] != "stdout":
                cmd += [port["bind"], "/dev/fd/N"]
            targets = graph.consumers.get((node, name))
            target = ", ".join(map(ref, targets)) if targets else "/dev/null"
            lines.append(f"  {port['bind']} -> {target}")
        print(f"{node}: {shlex.join(cmd)}")
        print("\n".join(lines))


def run(graph: Graph) -> int:
    inputs = {port: os.pipe() for port in graph.producer}
    outputs: Dict[Port, int] = {}
    copies: List[Tuple[int, List[int]]] = []
    for src, dsts in graph.consumers.items():
        if len(dsts) == 1:
            outputs[src] = inputs[dsts[0]][1]
        else:
            read_fd, write_fd = os.pipe()
            outputs[src] = write_fd
            copies.append((read_fd, [inputs[dst][1] for dst in dsts]))
    devnull = os.open(os.devnull, os.O_WRONLY)

    procs: Dict[str, subprocess.Popen] = {}
    log_threads = []
    try:
        for node in graph.order:
            spec = graph.nodes[node]
            cmd = graph.command(node)
            stdin: Any = subprocess.DEVNULL
            stdout: Optional[int] = None
            pass_fds = []
            for name, port in spec["inputs"].items():
                fd = inputs[(node, name)][0]
                if port["bind"] == "stdin":
                    stdin = fd
                else:
                    cmd += [port["bind"], f"/dev/fd/{fd}"]
                    pass_fds.append(fd)
            for name, port in spec["outputs"].items():
                fd = outputs.get((node, name), devnull)
                if port["bind"] == "stdout":
                    stdout = fd
                else:
                    cmd += [port["bind"], f"/dev/fd/{fd}"]
                    pass_fds.append(fd)
            procs[node] = subprocess.Popen(
                cmd, cwd=graph.folder, stdin=stdin, stdout=stdout,
                stderr=subprocess.PIPE, pass_fds=pass_fds)
            thread = threading.Thread(target=print_logs,
                                      args=(node, procs[node].stderr))
            thread.start()
            log_threads.append(thread)
    except OSError as error:
        for proc in procs.values():
            proc.kill()
        raise GraphError(f"cannot start node {node}: {error}")
    finally:
        kept = {fd for source, targets in copies for fd in [source] + targets}
        created = {fd for pair in inputs.values() for fd in pair}
        created |= set(outputs.values()) | {devnull}
        for fd in created - kept:
            os.close(fd)

    for source, targets in copies:
        threading.Thread(target=fan_out, args=(source, targets),
                         daemon=True).start()

    code = wait_all(graph, procs)
    for thread in log_threads:
        thread.join()
    return code


def wait_all(graph: Graph, procs: Dict[str, subprocess.Popen]) -> int:
    by_pid = {proc.pid: node for node, proc in procs.items()}
    stopping = False
    try:
        while by_pid:
            pid, status = os.wait()
            node = by_pid.pop(pid, None)
            if node is None:
                continue
            code = os.waitstatus_to_exitcode(status)
            procs[node].returncode = code
            if code == 0:
                if not graph.nodes[node]["outputs"] and by_pid:
                    stopping = True
            elif stopping:
                print(f"pipeline: {node} stopped with code {code} after a "
                      "final node ended", file=sys.stderr)
            else:
                print(f"pipeline: error: {node} failed with code {code}, "
                      "stopping all nodes", file=sys.stderr)
                stop(procs)
                return 1
    except KeyboardInterrupt:
        stop(procs)
        return 130
    return 0


def stop(procs: Dict[str, subprocess.Popen]) -> None:
    for proc in procs.values():
        if proc.returncode is None:
            proc.terminate()
    for proc in procs.values():
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()
        except ChildProcessError:
            pass


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(prog="python3 -m pipeline")
    commands = parser.add_subparsers(dest="command", required=True)
    run_parser = commands.add_parser("run", help="run a graph file")
    run_parser.add_argument("graph", type=Path, help="graph JSON file")
    run_parser.add_argument(
        "--dry-run", action="store_true",
        help="check the graph and print the commands, do not run them")
    args = parser.parse_args(argv)

    try:
        graph = Graph(args.graph)
        for node in graph.drafts:
            print(f"pipeline: skip draft node {node} (no links)",
                  file=sys.stderr)
        for port in graph.open_outputs:
            print(f"pipeline: warning: output {ref(port)} is not linked, "
                  "it goes to /dev/null", file=sys.stderr)
        if args.dry_run:
            dry_run(graph)
            return 0
        return run(graph)
    except GraphError as error:
        print(f"error: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())

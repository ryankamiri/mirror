"""Local trace browser. Start with mirror-view --runs-dir runs."""

import argparse
import json
import mimetypes
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from markdown_it import MarkdownIt

WEB = Path(__file__).with_name("web")
MARKDOWN = MarkdownIt("commonmark", {"html": False}).enable("table").disable("image")


def read_run(root, name):
    path = (root / name).resolve()
    if not path.is_relative_to(root.resolve()) or path.suffix != ".json":
        raise ValueError("Invalid trace path")
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict) or not isinstance(data.get("turns"), list):
        raise ValueError("Not a conversation trace")
    config = data.get("config")
    if not isinstance(config, dict):
        raise ValueError("Trace has no configuration")
    agents = config.get("agents")
    if not isinstance(agents, list) or len(agents) != 2:
        raise ValueError("Trace must identify two participants")
    if any(not isinstance(agent, dict) for agent in agents):
        raise ValueError("Invalid participant")
    if any(not isinstance(turn, dict) for turn in data["turns"]):
        raise ValueError("Invalid turn")
    return data


def run_summary(name, data):
    return {
        "id": name,
        "title": data.get("title") or name.removesuffix(".json"),
        "status": data.get("status", "unknown"),
        "started_at": data.get("started_at"),
        "turns": len(data["turns"]),
        "agents": data["config"]["agents"],
    }


def list_runs(root):
    runs, errors = [], []
    for path in sorted(root.rglob("*.json"), key=lambda p: p.stat().st_mtime, reverse=True):
        name = path.relative_to(root).as_posix()
        try:
            runs.append(run_summary(name, read_run(root, name)))
        except (OSError, ValueError, TypeError, KeyError):
            errors.append(name)
    return {"runs": runs, "unreadable": errors}


def render_run(data):
    for turn in data["turns"]:
        for step in turn.get("steps", []):
            parts = [step.get("reasoning"), step.get("content")]
            step["reasoning_html"] = MARKDOWN.render(
                "\n\n".join(text for text in parts if isinstance(text, str) and text)
            )
        turn["content_html"] = MARKDOWN.render(turn.get("content") or "")
        reasoning = turn.get("reasoning") or turn.get("reasoning_content")
        if isinstance(reasoning, list):
            reasoning = "\n\n".join(
                block.get("text", "") for block in reasoning if isinstance(block, dict)
            )
        turn["reasoning_html"] = MARKDOWN.render(reasoning if isinstance(reasoning, str) else "")
    return data


class TraceHandler(BaseHTTPRequestHandler):
    def do_GET(self):
        request = urlsplit(self.path)
        query = parse_qs(request.query)
        try:
            if request.path == "/api/runs":
                self.send_json(list_runs(self.server.runs_dir))
            elif request.path == "/api/run":
                self.send_json(render_run(read_run(self.server.runs_dir, query.get("id", [""])[0])))
            elif request.path == "/api/demos":
                demos = json.loads((WEB / "demos.json").read_text())
                self.send_json([render_run(run) for run in demos])
            elif request.path in {"/", "/style.css", "/app.js", "/favicon.svg"}:
                path = WEB / ("index.html" if request.path == "/" else request.path[1:])
                self.send_bytes(path.read_bytes(), mimetypes.guess_type(path)[0] or "text/plain")
            else:
                self.send_error(404)
        except FileNotFoundError:
            self.send_json({"error": "Trace no longer exists. Refresh the run list."}, 404)
        except (ValueError, TypeError, KeyError, OSError):
            self.send_json({"error": "This trace is unreadable or has an unsupported format."}, 400)

    def send_json(self, data, status=200):
        self.send_bytes(json.dumps(data).encode(), "application/json", status)

    def send_bytes(self, body, content_type, status=200):
        self.send_response(status)
        self.send_header("Content-Type", content_type + "; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, format, *args):
        pass


class TraceServer(ThreadingHTTPServer):
    def __init__(self, address, runs_dir):
        self.runs_dir = Path(runs_dir).resolve()
        super().__init__(address, TraceHandler)


def main():
    parser = argparse.ArgumentParser(description="Browse local mirror JSON traces.")
    parser.add_argument("--runs-dir", type=Path, default=Path("runs"))
    parser.add_argument("--port", type=int, default=8765)
    args = parser.parse_args()
    with TraceServer(("127.0.0.1", args.port), args.runs_dir) as server:
        print(f"Mirror viewer: http://127.0.0.1:{server.server_port}", flush=True)
        print(f"Reading traces from {server.runs_dir}", flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass

"""Native-session adapters with conservative delivery and completion receipts."""

import json
import os
import socket
import sqlite3
import subprocess
from pathlib import Path

from mirror.relay.paths import codex_executable
from mirror.relay.settings import load_settings
from mirror.relay.store import RelayError


def alive(pid):
    try:
        os.kill(int(pid), 0)
        return True
    except (OSError, ValueError, TypeError):
        return False


def codex_sessions(home=None):
    home = Path(home or os.environ.get("CODEX_HOME", "~/.codex")).expanduser()
    databases = sorted(
        home.glob("state_*.sqlite"), key=lambda p: int(p.stem.removeprefix("state_")), reverse=True
    )
    if not databases:
        return []
    with sqlite3.connect(f"file:{databases[0]}?mode=ro", uri=True) as db:
        db.row_factory = sqlite3.Row
        return [
            dict(r)
            for r in db.execute(
                "SELECT id,title,cwd,model,rollout_path FROM threads WHERE archived=0 "
                "ORDER BY updated_at DESC LIMIT 100"
            )
        ]


def native_events(path, offset=0):
    """Read only complete records; an interrupted append is not a completed turn."""
    with Path(path).open("rb") as stream:
        stream.seek(offset)
        while True:
            line = stream.readline()
            if not line or not line.endswith(b"\n"):
                break
            try:
                item = json.loads(line)
            except (ValueError, UnicodeDecodeError):
                continue
            if isinstance(item, dict):
                yield item


class CodexAdapter:
    name = "codex"

    def __init__(self, store):
        self.store = store

    def describe(self):
        return {
            "adapter": self.name,
            "version": 1,
            "existing_sessions": True,
            "idle_wakeup": True,
            "busy_queue": True,
            "native_attachments": False,
            "completion_observer": "version-sensitive native task_complete event",
            "maximum_message_utf16": 16000,
        }

    def inspect(self, endpoint):
        path = endpoint.get("transcript")
        if not path or not Path(path).is_file():
            return {"available": False, "status": "unknown", "reason": "Missing native transcript"}
        status = "unknown"
        # Inspect a bounded tail, not a potentially gigabyte-sized research history.
        # If the latest turn marker falls outside this tail, stay unknown until a
        # new marker arrives rather than guessing that the session is idle.
        start = max(0, Path(path).stat().st_size - 1_048_576)
        for item in native_events(path, start):
            if item.get("type") != "event_msg":
                continue
            kind = item.get("payload", {}).get("type")
            if kind == "task_started":
                status = "busy"
            elif kind in ("task_complete", "turn_aborted"):
                status = "idle"
        return {"available": True, "status": status, "observer": "codex-jsonl-task-complete"}

    def cursor(self, endpoint):
        path = endpoint.get("transcript")
        if not path or not Path(path).is_file():
            raise RelayError("No native completion observer for Codex session")
        return {"path": path, "offset": Path(path).stat().st_size}

    def complete(self, endpoint, cursor):
        try:
            return any(
                i.get("type") == "event_msg" and i.get("payload", {}).get("type") == "task_complete"
                for i in native_events(cursor["path"], cursor["offset"])
            )
        except (OSError, KeyError):
            return False

    def deliver(self, endpoint, message, delivery_id):
        if len(message.encode("utf-16-le")) // 2 > 16000:
            return {"state": "rejected", "reason": "Message exceeds Codex's UTF-16 limit"}
        settings = load_settings(self.store.root)
        configured = settings.adapters.get("codex")
        try:
            binary = codex_executable(
                endpoint.get("executable") or (configured.executable if configured else None)
            )
        except RelayError as exc:
            return {"state": "rejected", "reason": str(exc)}
        cmd = [
            binary,
            "queue",
            "--thread",
            endpoint["session"],
            "--message",
            message,
        ]
        if endpoint.get("remote"):
            return {"state": "rejected", "reason": "Remote endpoints are not supported"}
        try:
            env = dict(os.environ)
            if configured and configured.home:
                env["CODEX_HOME"] = str(Path(configured.home).expanduser().resolve())
            result = subprocess.run(cmd, capture_output=True, text=True, timeout=30, env=env)
        except subprocess.TimeoutExpired:
            return {"state": "unknown", "reason": "Codex queue timed out; do not resend blindly"}
        except OSError as exc:
            return {"state": "rejected", "reason": str(exc)}
        if result.returncode:
            return {"state": "rejected", "reason": (result.stderr or result.stdout)[-1500:]}
        return {"state": "accepted", "detail": (result.stdout + result.stderr)[-1500:]}


class ClaudeAdapter:
    name = "claude-code"

    def __init__(self, store):
        self.store = store

    def describe(self):
        return {
            "adapter": self.name,
            "version": 1,
            "existing_sessions": True,
            "idle_wakeup": True,
            "busy_queue": False,
            "native_attachments": False,
            "completion_observer": "Stop hook in relay-launched session",
        }

    def connection(self, endpoint):
        path = self.store.root / "channels" / f"{endpoint['session']}.json"
        try:
            info = json.loads(path.read_text())
            if info["session"] != endpoint["session"] or not alive(info["pid"]):
                raise ValueError("stale connection")
            if endpoint.get("cwd") and info.get("cwd") != endpoint["cwd"]:
                raise ValueError("Workspace differs from registered endpoint")
            return info
        except (OSError, ValueError, KeyError):
            return None

    def inspect(self, endpoint):
        info = self.connection(endpoint)
        if not info:
            return {"available": False, "status": "disconnected"}
        try:
            signal = self.store.get("signal", endpoint["session"])
        except RelayError:
            signal = {}
        return {
            "available": True,
            "status": signal.get("status", "unknown"),
            "observer": "claude-stop-hook",
        }

    def cursor(self, endpoint):
        try:
            signal = self.store.get("signal", endpoint["session"])
        except RelayError:
            signal = {}
        return {"generation": signal.get("generation", 0), "launch": signal.get("launch")}

    def complete(self, endpoint, cursor):
        try:
            signal = self.store.get("signal", endpoint["session"])
            return (
                signal["generation"] > cursor["generation"]
                and signal["status"] == "idle"
                and signal.get("launch") == cursor.get("launch")
            )
        except (RelayError, KeyError):
            return False

    def deliver(self, endpoint, message, delivery_id):
        info = self.connection(endpoint)
        if not info:
            return {"state": "rejected", "reason": "Claude Channel is disconnected"}
        request = json.dumps({"id": delivery_id, "message": message}).encode() + b"\n"
        sent = False
        try:
            with socket.socket(socket.AF_UNIX) as client:
                client.settimeout(10)
                client.connect(info["socket"])
                sent = True
                client.sendall(request)
                reply = b""
                while b"\n" not in reply:
                    chunk = client.recv(4096)
                    if not chunk:
                        break
                    reply += chunk
                    if len(reply) > 65536:
                        raise ValueError("Channel receipt exceeds size limit")
            return json.loads(reply)
        except (OSError, ValueError) as exc:
            return {"state": "unknown" if sent else "rejected", "reason": str(exc)}


ADAPTERS = {"codex": CodexAdapter, "claude-code": ClaudeAdapter}


def adapter(store, endpoint):
    try:
        return ADAPTERS[endpoint["adapter"]](store)
    except KeyError as exc:
        raise RelayError(f"Unsupported adapter: {endpoint.get('adapter')}") from exc

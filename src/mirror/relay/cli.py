"""The mirror-chat executable. Native agents use ordinary shell calls to this CLI."""

import argparse
import fcntl
import json
import os
import signal
import sys
import time
from importlib.metadata import version
from pathlib import Path

from mirror.relay import antigravity
from mirror.relay.adapters import ADAPTERS, adapter, codex_sessions
from mirror.relay.core import Relay
from mirror.relay.integration import hook, install, launch, start_service, stop_service
from mirror.relay.paths import codex_executable, executable, node_executable
from mirror.relay.store import RelayError, Store, uid


def parser():
    p = argparse.ArgumentParser(prog="mirror-chat")
    p.add_argument("--version", action="version", version=f"%(prog)s {version('mirror-relay')}")
    p.add_argument("--home", help="Single private runtime directory; or MIRROR_CHAT_HOME")
    sub = p.add_subparsers(dest="command", required=True)
    sub.add_parser("status")
    sub.add_parser("doctor")
    installer = sub.add_parser("install")
    installer.add_argument("--harness", choices=["both", "codex", "claude-code"], default="both")
    sub.add_parser("config")
    sub.add_parser("hook")
    agy = sub.add_parser("antigravity", help="Antigravity App sidecar and native hooks")
    agy.add_argument("operation", choices=["config", "sidecar", "hook"])
    service = sub.add_parser("service")
    service.add_argument("operation", choices=["start", "stop", "uninstall"])
    serve = sub.add_parser("serve")
    serve.add_argument("--once", action="store_true")
    endpoint = sub.add_parser("endpoint").add_subparsers(dest="operation", required=True)
    listing = endpoint.add_parser("list")
    listing.add_argument("--discover", action="store_true")
    attach = endpoint.add_parser("attach")
    attach.add_argument("name")
    attach.add_argument("--adapter", required=True, choices=list(ADAPTERS))
    attach.add_argument("--session", required=True)
    attach.add_argument("--cwd")
    attach.add_argument("--transcript")
    attach.add_argument("--executable")
    endpoint.add_parser("inspect").add_argument("name")
    discussion = sub.add_parser("discussion").add_subparsers(dest="operation", required=True)
    start = discussion.add_parser("start")
    start.add_argument("name")
    start.add_argument("--goal-file", type=Path, required=True)
    start.add_argument("--participant", action="append", required=True)
    start.add_argument("--first", required=True)
    start.add_argument("--max-handoffs", type=int)
    start.add_argument("--max-elapsed-seconds", type=int)
    for op in ("inspect", "pause", "resume", "stop", "reopen", "export"):
        command = discussion.add_parser(op)
        command.add_argument("name")
        command.add_argument("--reason", default="")
        command.add_argument("--first")
        command.add_argument("--goal-file", type=Path)
        command.add_argument("--output", type=Path)
        command.add_argument("--format", choices=["json", "markdown"], default="json")
    for name in ("handoff", "ask-human", "done"):
        command = sub.add_parser(name)
        command.add_argument("--discussion", required=True)
        command.add_argument("--file", "--summary-file", dest="file", type=Path)
        command.add_argument("--text", "--question", dest="text", default="")
        command.add_argument("--idempotency-key")
    sub.add_parser("receive").add_argument("--event", required=True)
    answer = sub.add_parser("answer")
    answer.add_argument("--discussion", required=True)
    answer.add_argument("--question", required=True)
    answer.add_argument("--text", required=True)
    answer.add_argument(
        "--human", action="store_true", help="Answer directly as the human operator"
    )
    actions = sub.add_parser("action").add_subparsers(dest="operation", required=True)
    actions.add_parser("list")
    actions.add_parser("describe").add_argument("name")
    actions.add_parser("inspect").add_argument("name")
    submit = actions.add_parser("submit")
    submit.add_argument("--type", required=True)
    submit.add_argument("--discussion", required=True)
    submit.add_argument("--payload-file", type=Path, required=True)
    submit.add_argument("--idempotency-key", required=True)
    submit.add_argument("--expected-revision", type=int)
    submit.add_argument("--turn-id")
    reconcile = sub.add_parser("delivery").add_subparsers(dest="operation", required=True)
    release = reconcile.add_parser("release")
    release.add_argument("event")
    release.add_argument("--confirm-not-delivered", action="store_true", required=True)
    launcher = sub.add_parser("launch")
    launcher.add_argument("harness", choices=["claude-code"])
    launcher.add_argument("--resume")
    launcher.add_argument("--model")
    launcher.add_argument("extra", nargs=argparse.REMAINDER)
    cleanup = sub.add_parser("cleanup")
    cleanup.add_argument("--older-than-days", type=int, default=14)
    cleanup.add_argument("--apply", action="store_true")
    return p


def full_status(store):
    return {
        "home": str(store.root),
        "endpoints": [
            ep | {"native": adapter(store, ep).inspect(ep)} for ep in store.all("endpoint")
        ],
        "discussions": store.all("discussion"),
        "deliveries": store.jobs(),
    }


def cleanup(store, days, apply):
    if days < 0:
        raise RelayError("Retention days cannot be negative")
    cutoff = time.time() - days * 86400
    candidates = [
        d
        for d in store.all("discussion")
        if d["state"] in ("completed", "stopped") and d.get("finished", float("inf")) < cutoff
    ]
    if apply:
        with store.transaction():
            for d in candidates:
                export = {"discussion": d, "events": store.events(d["id"])}
                path = store.root / "trash" / f"{d['id']}-{uid()}.json"
                path.write_text(json.dumps(export, indent=2))
                path.chmod(0o600)
                for table in ("actions", "events", "jobs"):
                    store.db.execute(f"DELETE FROM {table} WHERE discussion=?", (d["id"],))
                store.db.execute("DELETE FROM records WHERE kind='discussion' AND id=?", (d["id"],))
        # Artifacts stay available to archived exports in trash. A human can remove this
        # single runtime tree once finished; cleanup never destroys submitted content.
    return {
        "apply": apply,
        "closed_discussions": [d["name"] for d in candidates],
        "archive": str(store.root / "trash"),
        "artifacts_preserved": True,
    }


def execute(args, store):
    relay = Relay(store)
    if args.command == "status":
        return full_status(store)
    if args.command == "doctor":
        configured = relay.settings.adapters.get("codex")
        try:
            codex = codex_executable(configured.executable if configured else None)
            codex_error = None
        except RelayError as exc:
            codex, codex_error = None, str(exc)
        claude_settings = relay.settings.adapters.get("claude-code")
        try:
            claude = executable("claude", claude_settings.executable if claude_settings else None)
            claude_error = None
        except RelayError as exc:
            claude, claude_error = None, str(exc)
        try:
            node = node_executable(relay.settings.installation.node)
            node_error = None
        except RelayError as exc:
            node, node_error = None, str(exc)
        return {
            "home": str(store.root),
            "codex_queue": codex is not None,
            "codex": codex,
            "codex_error": codex_error,
            "claude": claude,
            "claude_error": claude_error,
            "node": node,
            "node_error": node_error,
            "channel_dependencies": (
                store.root / "channel/node_modules/@modelcontextprotocol/sdk"
            ).is_dir(),
            "antigravity": {
                "sidecar_connected": antigravity.bridge(store) is not None,
                "supported": True,
            },
            "status": full_status(store),
        }
    if args.command == "install":
        return install(store, args.harness)
    if args.command == "config":
        return {"path": str(store.root / "config.yaml"), "effective": relay.settings.model_dump()}
    if args.command == "service":
        return (
            start_service(store)
            if args.operation == "start"
            else stop_service(store, args.operation == "uninstall")
        )
    if args.command == "launch":
        return launch(store, args.resume, args.model, args.extra)
    if args.command == "hook":
        return hook(store, json.load(sys.stdin))
    if args.command == "antigravity":
        if args.operation == "config":
            return antigravity.configuration(store)
        if args.operation == "hook":
            return antigravity.hook(store, json.load(sys.stdin))
        return antigravity.serve(store)
    if args.command == "endpoint":
        if args.operation == "attach":
            return relay.attach(
                args.name,
                args.adapter,
                args.session,
                args.cwd,
                args.transcript,
                args.executable,
            )
        if args.operation == "inspect":
            ep = store.get("endpoint", args.name)
            native = adapter(store, ep)
            return ep | {"native": native.inspect(ep), "capabilities": native.describe()}
        result = {"registered": store.all("endpoint")}
        if args.discover:
            configured = relay.settings.adapters.get("codex")
            result["codex"] = codex_sessions(configured.home if configured else None)
            result["claude-code"] = [
                json.loads(p.read_text())
                for p in (store.root / "channels").glob("*.json")
                if not p.name.startswith("receipt-")
            ]
            result["antigravity"] = store.all("antigravity-session")
        return result
    if args.command == "discussion":
        if args.operation == "start":
            participants = dict(item.split("=", 1) for item in args.participant)
            if len(participants) != len(args.participant):
                raise RelayError("Duplicate participant role")
            if args.max_handoffs is not None and args.max_handoffs < 1:
                raise RelayError("max-handoffs must be positive")
            if args.max_elapsed_seconds is not None and args.max_elapsed_seconds < 1:
                raise RelayError("max-elapsed-seconds must be positive")
            return relay.start(
                args.name,
                args.goal_file.read_text(),
                participants,
                args.first,
                args.max_handoffs,
                args.max_elapsed_seconds,
            )
        if args.operation == "inspect":
            d = store.discussion(args.name)
            return {"discussion": d, "events": store.events(d["id"])}
        if args.operation == "export":
            d = store.discussion(args.name)
            result = {"discussion": d, "events": store.events(d["id"])}
            if args.format == "markdown":
                lines = [f"# {d['name']}", "", f"State: {d['state']}", "", d["goal"], ""]
                for event in result["events"]:
                    lines += [f"## {event['seq']}: {event['type']}", ""]
                    action = event["data"].get("action")
                    if action:
                        body = action.get("payload", {}).get("text")
                        if body is None:
                            body = Path(action["artifact"]).read_text()
                        lines += [f"From: {action['sender']}", "", body, ""]
                    else:
                        lines += ["```json", json.dumps(event["data"], indent=2), "```", ""]
                rendered = "\n".join(lines)
            else:
                rendered = json.dumps(result, indent=2) + "\n"
            if args.output:
                args.output.write_text(rendered)
                return {"output": str(args.output.resolve())}
            return rendered if args.format == "markdown" else result
        return relay.control(
            args.name,
            args.operation,
            args.reason,
            args.first,
            args.goal_file.read_text() if args.goal_file else None,
        )
    if args.command in ("handoff", "ask-human", "done"):
        return relay.submit(
            args.discussion, f"core.{args.command}.v1", args.text, args.file, args.idempotency_key
        )
    if args.command == "receive":
        return relay.receive(args.event)
    if args.command == "answer":
        return relay.answer(args.discussion, args.question, args.text, human=args.human)
    if args.command == "action":
        if args.operation == "list":
            return relay.actions
        if args.operation == "describe":
            if args.name not in relay.actions:
                raise RelayError("Unknown action")
            return relay.actions[args.name]
        if args.operation == "submit":
            payload = (
                json.load(sys.stdin)
                if str(args.payload_file) == "-"
                else json.loads(args.payload_file.read_text())
            )
            return relay.submit(
                args.discussion,
                args.type,
                payload.get("text", ""),
                idem=args.idempotency_key,
                payload=payload,
                expected_revision=args.expected_revision,
                turn_id=args.turn_id,
            )
        row = store.db.execute("SELECT data FROM actions WHERE id=?", (args.name,)).fetchone()
        if not row:
            raise RelayError("Unknown action ID")
        result = json.loads(row[0])
        if result.get("event"):
            job = next((j for j in store.jobs() if j["id"] == result["event"]), None)
            if job:
                result["current_delivery_state"] = job["state"]
        return result
    if args.command == "delivery":
        with store.transaction():
            job = next((j for j in store.jobs() if j["id"] == args.event), None)
            if not job or job["state"] not in ("rejected", "unknown", "waiting_turn_end"):
                raise RelayError("Only blocked or uncertain deliveries can be explicitly released")
            d = store.get("discussion", job["discussion"])
            if relay.endpoint(d, job["recipient"])["adapter"] == "antigravity":
                antigravity.release_delivery(store, job["id"])
            job.update(state="pending", source=None, cursor=None)
            store.job(job)
            store.event(job["discussion"], "human_released_delivery", event=job["id"])
        return job
    if args.command == "cleanup":
        return cleanup(store, args.older_than_days, args.apply)
    if args.command == "serve":
        with (store.root / "relay.lock").open("w") as lock:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError as exc:
                raise RelayError("Another relay already owns this runtime") from exc
            relay.recover()
            running = True

            def stop(signum, frame):
                nonlocal running
                running = False

            signal.signal(signal.SIGTERM, stop)
            signal.signal(signal.SIGINT, stop)
            while running:
                relay.tick()
                if args.once:
                    break
                time.sleep(0.5)
        return {"stopped": True}
    raise RelayError("Unknown command")


def main():
    os.umask(0o077)
    args = parser().parse_args()
    store = Store(args.home)
    try:
        result = execute(args, store)
        print(result if isinstance(result, str) else json.dumps(result, indent=2))
    except (RelayError, ValueError, OSError) as exc:
        print(json.dumps({"error": str(exc)}), file=sys.stderr)
        raise SystemExit(1) from exc
    finally:
        store.close()

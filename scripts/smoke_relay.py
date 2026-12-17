"""Run a small, explicitly named live smoke using registered disposable sessions.

This uses the agents' existing harness authentication and can consume model quota.
Only endpoints named smoke-* are accepted. It does not create or restart chats.
"""

import argparse
import json
import time
from datetime import datetime

from mirror.relay.adapters import adapter
from mirror.relay.core import Relay
from mirror.relay.store import RelayError, Store, uid


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--author", default="smoke-sol")
    parser.add_argument("--reviewer", default="smoke-sonnet")
    parser.add_argument("--timeout", type=int, default=180)
    parser.add_argument("--home")
    args = parser.parse_args()
    if not all(n.startswith("smoke-") for n in (args.author, args.reviewer)):
        parser.error("Use explicitly registered disposable endpoints named smoke-*")
    store = Store(args.home)
    relay = Relay(store)
    marker = "SMOKE-" + uid()[:8]
    name = "Sonnet and Sol relay smoke " + datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    goal = f"""Codex-authored synthetic smoke, authorized by the human running this driver.
Do no project work. Only use the relay and its runtime artifacts. Keep text short.
Use these existing sessions throughout. Marker: {marker}.
1. Author: propose a fictional blue button and hand off to reviewer with the marker.
2. Reviewer: read the proposal, recommend green, retain the marker, and hand back.
3. Author: ask-human which color and stop. The test driver will answer green.
4. After the answer, author hands off the chosen color and marker to reviewer.
5. Reviewer: call done with green and the marker in the conclusion.
Read the installed skill. Each terminal action must be the last command of the turn.
"""
    endpoints = {
        role: store.get("endpoint", name)
        for role, name in (("author", args.author), ("reviewer", args.reviewer))
    }
    if endpoints["author"]["adapter"] != "codex":
        parser.error("The author must be the disposable Sol Codex session")
    if endpoints["reviewer"]["adapter"] != "claude-code":
        parser.error("The reviewer must be the disposable Sonnet Claude session")
    for ep in endpoints.values():
        if not adapter(store, ep).inspect(ep)["available"]:
            parser.error(f"Endpoint is unavailable: {ep['name']}")
    d = relay.start(name, goal, {"author": args.author, "reviewer": args.reviewer}, "author", 6)
    print(json.dumps({"started": name, "discussion": d["id"], "marker": marker}), flush=True)
    deadline = time.monotonic() + args.timeout
    try:
        last = None
        while time.monotonic() < deadline:
            d = store.get("discussion", d["id"])
            if d["state"] != last:
                print(json.dumps({"state": d["state"], "owner": d["owner"]}), flush=True)
                last = d["state"]
            if d["state"] == "waiting_human":
                relay.answer(
                    d["id"], d["question"]["id"], "Green, for this synthetic test.", human=True
                )
            elif d["state"] == "completed":
                if marker not in d["conclusion"] or "green" not in d["conclusion"].lower():
                    raise RelayError("Completed without the marker or chosen color")
                events = store.events(d["id"])
                actions = [
                    e["data"]["action"]["type"] for e in events if e["type"] == "action_accepted"
                ]
                if actions.count("core.handoff.v1") != 3:
                    raise RelayError("Unexpected handoff count")
                report = {
                    "passed": True,
                    "discussion": d,
                    "events": events,
                    "native_sessions": {r: e["session"] for r, e in endpoints.items()},
                }
                output = store.root / "logs" / f"smoke-{d['id']}.json"
                output.write_text(json.dumps(report, indent=2) + "\n")
                print(json.dumps({"passed": True, "trace": str(output)}), flush=True)
                return
            elif d["state"] in ("paused", "stopped"):
                raise RelayError(f"Smoke blocked: {d.get('pause_reason', d['state'])}")
            time.sleep(0.5)
        raise RelayError("Smoke deadline reached")
    except BaseException:
        current = store.get("discussion", d["id"])
        if current["state"] not in ("completed", "stopped"):
            relay.control(d["id"], "stop", "Smoke driver stopped or timed out")
        raise
    finally:
        store.close()


if __name__ == "__main__":
    main()

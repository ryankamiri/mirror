"""Synthetic Antigravity contracts. These do not establish live host compatibility."""

import json
import os
import socket
import subprocess
import sys
import time
from tempfile import TemporaryDirectory

import pytest
from pydantic import ValidationError

from mirror.relay.antigravity import (
    AntigravityAdapter,
    bridge,
    configuration,
    deliver,
    hook,
)
from mirror.relay.cli import execute, parser
from mirror.relay.core import Relay
from mirror.relay.paths import ASSETS, command_path
from mirror.relay.store import RelayError, Store, uid


@pytest.fixture
def runtime():
    # Keep Unix sockets below macOS's 104-byte pathname limit.
    with TemporaryDirectory(prefix="mirror-agy-", dir="/tmp") as directory:
        store = Store(directory)
        with socket.socket(socket.AF_UNIX) as listener:
            path = store.root / "fixture.sock"
            listener.bind(str(path))
            store.put(
                "antigravity-bridge",
                "current",
                {"instance": uid(), "pid": os.getpid(), "socket": str(path)},
            )
            yield store
        store.close()


def native_hook(store, session, event="PreInvocation", **fields):
    return hook(
        store,
        {
            "conversationId": session,
            "rootConversationId": session,
            "hookEventName": event,
            "cwd": str(store.root),
            "transcriptPath": str(store.root / "native-transcript.jsonl"),
            "modelName": "gemini-4-neon-medium",
            **fields,
        },
    )


def idle_endpoint(store, name="gemini"):
    session = uid()
    native_hook(store, session, "SessionStart")
    native_hook(store, session, "Stop", fullyIdle=True, terminationReason="NO_TOOL_CALL")
    return Relay(store).attach(name, "antigravity", session)


def test_config_is_opt_in_and_uses_native_not_claude_hook_schema(runtime):
    result = configuration(runtime)
    assert result["supported"] is True
    assert result["skill_path"] == str(ASSETS / "skill" / "SKILL.md")
    assert AntigravityAdapter(runtime).describe()["supported"] is True
    assert result["sidecar_json"]["args"] == ["--home", str(runtime.root), "antigravity", "sidecar"]
    hooks = result["hooks_json"]["mirror-relay"]
    assert set(hooks) == {"SessionStart", "PreInvocation", "Stop"}
    assert hooks["Stop"][0]["command"].endswith("antigravity hook")
    assert not (runtime.root / "config.yaml").exists()


def test_lifecycle_background_work_duplicate_stops_and_exact_turn(runtime):
    endpoint = idle_endpoint(runtime)
    adapter = AntigravityAdapter(runtime)
    assert adapter.inspect(endpoint)["status"] == "idle"
    native_hook(runtime, endpoint["session"])
    cursor = adapter.cursor(endpoint)
    assert not adapter.complete(endpoint, cursor)
    native_hook(
        runtime, endpoint["session"], "Stop", fullyIdle=False, terminationReason="NO_TOOL_CALL"
    )
    assert adapter.inspect(endpoint)["status"] == "busy"
    assert not adapter.complete(endpoint, cursor)
    native_hook(
        runtime, endpoint["session"], "Stop", fullyIdle=True, terminationReason="NO_TOOL_CALL"
    )
    assert adapter.complete(endpoint, cursor)
    native_hook(
        runtime, endpoint["session"], "Stop", fullyIdle=True, terminationReason="NO_TOOL_CALL"
    )
    native_hook(runtime, endpoint["session"])
    assert adapter.cursor(endpoint) != cursor
    assert adapter.complete(endpoint, cursor)  # A later turn cannot erase this receipt.


@pytest.mark.parametrize(
    "reason",
    [
        "ERROR",
        "USER_CANCELED",
        "MAX_INVOCATIONS",
        "MAX_FORCED_INVOCATIONS",
        "MAX_TOKEN_BUDGET_EXCEEDED",
        "TERMINAL_CUSTOM_HOOK",
        "INJECTED_RESPONSE",
        "UNKNOWN",
    ],
)
def test_unsuccessful_stop_pauses_handoff_without_forwarding(runtime, monkeypatch, reason):
    first, second = idle_endpoint(runtime, "one"), idle_endpoint(runtime, "two")
    delivered = []

    def accept(self, endpoint, message, delivery_id):
        delivered.append(endpoint["session"])
        return {"state": "accepted"}

    monkeypatch.setattr(AntigravityAdapter, "deliver", accept)
    relay = Relay(runtime)
    discussion = relay.start(
        "Stop reason smoke", "Synthetic proposal", {"a": "one", "b": "two"}, "a"
    )
    relay.tick()
    native_hook(runtime, first["session"])
    relay.receive(discussion["pending_event"], first["session"])
    relay.submit(discussion["id"], "core.handoff.v1", "Review", session=first["session"])
    native_hook(runtime, first["session"], "Stop", fullyIdle=True, terminationReason=reason)
    # A subsequent human turn must not erase the failure on the submitted turn.
    native_hook(runtime, first["session"])
    relay.tick()
    current = runtime.discussion(discussion["id"])
    assert current["state"] == "paused" and reason in current["pause_reason"]
    assert delivered == [first["session"]] and second["session"] not in delivered


def test_subagent_and_malformed_stop_cannot_complete_parent(runtime):
    endpoint = idle_endpoint(runtime)
    native_hook(runtime, endpoint["session"])
    cursor = AntigravityAdapter(runtime).cursor(endpoint)
    native_hook(
        runtime,
        uid(),
        "Stop",
        rootConversationId=endpoint["session"],
        fullyIdle=True,
        terminationReason="NO_TOOL_CALL",
    )
    assert not AntigravityAdapter(runtime).complete(endpoint, cursor)
    with pytest.raises(RelayError, match="requires"):
        native_hook(runtime, endpoint["session"], "Stop", terminationReason="NO_TOOL_CALL")
    with pytest.raises(ValidationError):
        native_hook(
            runtime, endpoint["session"], "Stop", fullyIdle="true", terminationReason="NO_TOOL_CALL"
        )
    assert not AntigravityAdapter(runtime).complete(endpoint, cursor)


def test_stop_contract_allows_native_stop_and_cwd_is_not_guessed(runtime):
    session = uid()
    with pytest.raises(RelayError, match="cwd must be absolute"):
        native_hook(runtime, session, cwd="relative/workspace")
    native_hook(runtime, session)
    assert native_hook(
        runtime, session, "Stop", fullyIdle=True, terminationReason="NO_TOOL_CALL"
    ) == {"decision": "stop"}
    runtime.put("antigravity-bridge", "current", bridge(runtime) | {"pid": None})
    assert native_hook(
        runtime, session, "Stop", fullyIdle=True, terminationReason="NO_TOOL_CALL"
    ) == {"decision": "stop"}


def test_disconnected_and_restarted_bridge_requires_fresh_hook(runtime):
    endpoint = idle_endpoint(runtime)
    native_hook(runtime, endpoint["session"])
    adapter = AntigravityAdapter(runtime)
    cursor = adapter.cursor(endpoint)
    info = bridge(runtime)
    runtime.put("antigravity-bridge", "current", info | {"instance": uid()})
    assert not adapter.inspect(endpoint)["available"]
    with pytest.raises(RelayError, match="restarted"):
        adapter.complete(endpoint, cursor)
    native_hook(runtime, endpoint["session"])
    assert adapter.inspect(endpoint)["status"] == "busy"
    runtime.put("antigravity-bridge", "current", info | {"pid": None})
    assert not adapter.inspect(endpoint)["available"]
    assert not adapter.complete(endpoint, cursor)
    assert adapter.deliver(endpoint, "text", uid())["state"] == "rejected"


def test_delivery_is_argument_safe_durable_and_idempotent(runtime, monkeypatch):
    endpoint = idle_endpoint(runtime)
    calls = []

    def run(argv, **kwargs):
        calls.append(argv)
        return subprocess.CompletedProcess(argv, 0)

    monkeypatch.setattr("mirror.relay.antigravity.subprocess.run", run)
    request = {
        "id": uid(),
        "session": endpoint["session"],
        "cwd": endpoint["cwd"],
        "message": "Keep $(literal) `text`\nwith newlines.",
    }
    assert deliver(runtime, "/fixture/agentapi", request)["state"] == "accepted"
    assert deliver(runtime, "/fixture/agentapi", request)["state"] == "accepted"
    assert calls == [["/fixture/agentapi", "send-message", endpoint["session"], request["message"]]]
    assert (
        deliver(runtime, "/fixture/agentapi", request | {"message": "changed"})["state"]
        == "rejected"
    )
    assert AntigravityAdapter(runtime).inspect(endpoint)["status"] == "queued"


@pytest.mark.parametrize("failure", ["timeout", "exit", "missing"])
def test_ambiguous_api_result_is_not_retried(runtime, monkeypatch, failure):
    endpoint = idle_endpoint(runtime)
    count = 0

    def run(argv, **kwargs):
        nonlocal count
        count += 1
        if failure == "timeout":
            raise subprocess.TimeoutExpired(argv, 30)
        if failure == "missing":
            raise FileNotFoundError("Fixture executable disappeared")
        return subprocess.CompletedProcess(argv, 1)

    monkeypatch.setattr("mirror.relay.antigravity.subprocess.run", run)
    request = {"id": uid(), "session": endpoint["session"], "cwd": endpoint["cwd"], "message": "Hi"}
    expected = "rejected" if failure == "missing" else "unknown"
    assert deliver(runtime, "/fixture/agentapi", request)["state"] == expected
    assert deliver(runtime, "/fixture/agentapi", request)["state"] == expected
    assert count == 1


def test_wrong_workspace_busy_and_unknown_sessions_never_launch_api(runtime, monkeypatch):
    endpoint = idle_endpoint(runtime)
    monkeypatch.setattr(
        "mirror.relay.antigravity.subprocess.run",
        lambda *args, **kwargs: pytest.fail("Must not launch agentapi"),
    )
    request = {"id": uid(), "session": endpoint["session"], "cwd": endpoint["cwd"], "message": "Hi"}
    assert deliver(runtime, "agentapi", request | {"cwd": "/elsewhere"})["state"] == "rejected"
    assert deliver(runtime, "agentapi", request | {"session": uid()})["state"] == "rejected"
    native_hook(runtime, endpoint["session"])
    assert deliver(runtime, "agentapi", request)["state"] == "rejected"


def test_human_release_reconciles_cached_unknown_without_automatic_retry(runtime, monkeypatch):
    first, second = idle_endpoint(runtime, "one"), idle_endpoint(runtime, "two")
    calls = []

    def run(argv, **kwargs):
        calls.append(argv)
        return subprocess.CompletedProcess(argv, 1 if len(calls) == 1 else 0)

    monkeypatch.setattr("mirror.relay.antigravity.subprocess.run", run)

    def local_bridge(self, endpoint, message, delivery_id):
        return deliver(
            runtime,
            "agentapi",
            {
                "id": delivery_id,
                "session": endpoint["session"],
                "cwd": endpoint["cwd"],
                "message": message,
            },
        )

    monkeypatch.setattr(AntigravityAdapter, "deliver", local_bridge)
    relay = Relay(runtime)
    d = relay.start("Uncertain transport recovery", "Synthetic goal", {"a": "one", "b": "two"}, "a")
    relay.tick()
    relay.tick()
    assert len(calls) == 1 and runtime.discussion(d["id"])["state"] == "paused"
    execute(
        parser().parse_args(["delivery", "release", d["pending_event"], "--confirm-not-delivered"]),
        runtime,
    )
    relay.control(d["id"], "resume")
    relay.tick()
    assert len(calls) == 2
    assert runtime.jobs()[0]["state"] == "accepted"
    assert second["session"] not in [c[2] for c in calls]
    assert first["session"] == calls[0][2] == calls[1][2]


def test_real_socket_and_cli_smoke_with_synthetic_agentapi(tmp_path):
    """Exercise real processes and IPC without installing or calling Antigravity."""
    with TemporaryDirectory(prefix="mirror-agy-smoke-", dir="/tmp") as directory:
        store = Store(directory)
        fake = store.root / "agentapi"
        log = store.root / "api-calls.jsonl"
        fake.write_text(
            f"#!{sys.executable}\n"
            "import json, sys\nfrom pathlib import Path\n"
            f"with Path({str(log)!r}).open('a') as stream:\n"
            "    stream.write(json.dumps(sys.argv[1:]) + '\\n')\n"
        )
        fake.chmod(0o700)
        (store.root / "config.yaml").write_text(
            json.dumps({"adapters": {"antigravity": {"executable": str(fake)}}})
        )
        binary = command_path()
        process = subprocess.Popen(
            [binary, "--home", str(store.root), "antigravity", "sidecar"],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
        try:
            deadline = time.monotonic() + 5
            while not bridge(store) and process.poll() is None and time.monotonic() < deadline:
                time.sleep(0.01)
            assert bridge(store), "Synthetic sidecar did not start"
            assert (store.root / "antigravity/bridge.sock").stat().st_mode & 0o777 == 0o600
            duplicate = subprocess.run(
                [binary, "--home", str(store.root), "antigravity", "sidecar"],
                capture_output=True,
                text=True,
                timeout=10,
            )
            assert duplicate.returncode == 1 and "already owns" in duplicate.stderr
            first, second = idle_endpoint(store, "one"), idle_endpoint(store, "two")
            payload = {
                "conversationId": first["session"],
                "rootConversationId": first["session"],
                "hookEventName": "PreInvocation",
                "cwd": str(store.root),
                "modelName": "gemini-4-neon-medium",
            }
            hook_process = subprocess.run(
                [binary, "--home", str(store.root), "antigravity", "hook"],
                input=json.dumps(payload),
                capture_output=True,
                text=True,
                timeout=10,
            )
            assert hook_process.returncode == 0, hook_process.stderr
            assert json.loads(hook_process.stdout) == {}
            native_hook(
                store, first["session"], "Stop", fullyIdle=True, terminationReason="NO_TOOL_CALL"
            )
            relay = Relay(store)
            d = relay.start(
                "Synthetic Neon debate smoke",
                "Agree on a fictional button color.",
                {"a": "one", "b": "two"},
                "a",
            )
            relay.tick()
            for endpoint, text in ((first, "Propose blue"), (second, "Prefer green")):
                native_hook(store, endpoint["session"])
                event = store.discussion(d["id"])["pending_event"]
                command = relay.command_prefix(endpoint)
                result = subprocess.run(
                    command + ["receive", "--event", event],
                    capture_output=True,
                    text=True,
                    timeout=10,
                )
                assert result.returncode == 0, result.stderr
                assert json.loads(result.stdout)["command_prefix"] == command
                relay.submit(d["id"], "core.handoff.v1", text, session=endpoint["session"])
                relay.tick()
                assert len(log.read_text().splitlines()) == (1 if endpoint == first else 2)
                native_hook(
                    store,
                    endpoint["session"],
                    "Stop",
                    fullyIdle=False,
                    terminationReason="NO_TOOL_CALL",
                )
                relay.tick()
                assert len(log.read_text().splitlines()) == (1 if endpoint == first else 2)
                native_hook(
                    store,
                    endpoint["session"],
                    "Stop",
                    fullyIdle=True,
                    terminationReason="NO_TOOL_CALL",
                )
                relay.tick()
            native_hook(store, first["session"])
            relay.receive(store.discussion(d["id"])["pending_event"], first["session"])
            question = relay.submit(
                d["id"], "core.ask-human.v1", "Green or blue?", session=first["session"]
            )
            assert store.discussion(d["id"])["state"] == "waiting_human"
            native_hook(
                store, first["session"], "Stop", fullyIdle=True, terminationReason="NO_TOOL_CALL"
            )
            native_hook(store, first["session"])
            relay.answer(d["id"], question["question"], "Green", session=first["session"])
            relay.submit(d["id"], "core.done.v1", "Agreed on green", session=first["session"])
            current = store.discussion(d["id"])
            assert current["state"] == "completed" and current["ended_by"] == "a"
            calls = [json.loads(line) for line in log.read_text().splitlines()]
            assert [c[:2] for c in calls] == [
                ["send-message", first["session"]],
                ["send-message", second["session"]],
                ["send-message", first["session"]],
            ]
            assert all("env MIRROR_CHAT_SESSION_ID=" in c[2] for c in calls)
            # Retain a readable trace in pytest's temporary artifacts for inspection.
            (tmp_path / "synthetic-neon-debate-trace.json").write_text(
                json.dumps(
                    {
                        "live_antigravity": False,
                        "discussion": current,
                        "events": store.events(d["id"]),
                        "api_calls": calls,
                    },
                    indent=2,
                )
            )
        finally:
            process.terminate()
            stdout, stderr = process.communicate(timeout=10)
            store.close()
        assert process.returncode == 0, stderr.decode()

import json
import threading
from pathlib import Path

import pytest

from mirror.relay.adapters import ADAPTERS, CodexAdapter, native_events
from mirror.relay.cli import cleanup
from mirror.relay.core import ACTIONS, Relay
from mirror.relay.store import RelayError, Store, uid


class FakeAdapter:
    deliveries = []

    def __init__(self, store):
        self.store = store

    def inspect(self, endpoint):
        return {"available": True, "status": "idle"}

    def cursor(self, endpoint):
        return self.store.get("signal", endpoint["session"])

    def complete(self, endpoint, cursor):
        return self.store.get("signal", endpoint["session"])["generation"] > cursor["generation"]

    def deliver(self, endpoint, message, delivery_id):
        self.deliveries.append((endpoint["session"], message, delivery_id))
        return {"state": "accepted"}


@pytest.fixture
def setup(tmp_path, monkeypatch):
    monkeypatch.setitem(ADAPTERS, "fake", FakeAdapter)
    FakeAdapter.deliveries = []
    store = Store(tmp_path)
    a, b = uid(), uid()
    for name, session in (("one", a), ("two", b)):
        store.put("endpoint", name, {"name": name, "adapter": "fake", "session": session})
        store.put("signal", session, {"generation": 0})
    relay = Relay(store)
    d = relay.start(
        "collaboration",
        "Review a short fictional design.",
        {"author": "one", "reviewer": "two"},
        "author",
    )
    relay.tick()
    relay.receive(d["pending_event"], a)
    yield store, relay, a, b
    store.close()


def test_handoff_waits_for_native_completion_and_claims_once(setup):
    store, relay, a, b = setup
    action = relay.submit("collaboration", "core.handoff.v1", "Please review.", session=a)
    relay.tick()
    assert len(FakeAdapter.deliveries) == 1
    store.put("signal", a, {"generation": 1})
    relay.tick()
    assert len(FakeAdapter.deliveries) == 2
    assert relay.receive(action["event"], b)["already_claimed"] is False
    assert relay.receive(action["event"], b)["already_claimed"] is True
    relay.tick()
    assert len(FakeAdapter.deliveries) == 2


def test_sealed_turn_content_idempotency_and_immutable_artifact(setup, tmp_path):
    store, relay, a, _ = setup
    file = tmp_path / "reply.md"
    file.write_text("Original")
    result = relay.submit("collaboration", "core.handoff.v1", "", file, "same", a)
    again = relay.submit("collaboration", "core.handoff.v1", "", file, "same", a)
    assert result["id"] == again["id"]
    file.write_text("Changed")
    assert Path(result["artifact"]).read_text() == "Original"
    with pytest.raises(RelayError, match="different content"):
        relay.submit("collaboration", "core.handoff.v1", "", file, "same", a)
    with pytest.raises(RelayError, match="No open"):
        relay.submit("collaboration", "core.done.v1", "Wrong second action", session=a)


def test_wrong_actor_and_question_answer_ownership(setup):
    store, relay, a, b = setup
    with pytest.raises(RelayError, match="No open"):
        relay.submit("collaboration", "core.handoff.v1", "Wrong owner", session=b)
    result = relay.submit("collaboration", "core.ask-human.v1", "Which color?", session=a)
    relay.tick()
    assert len(FakeAdapter.deliveries) == 1
    with pytest.raises(RelayError):
        relay.answer("collaboration", result["question"], "red", session=b)
    d = relay.answer("collaboration", result["question"], "blue", session=a)
    assert d["state"] == "active" and d["claimed"]
    with pytest.raises(RelayError, match="not pending"):
        relay.answer("collaboration", result["question"], "red", session=a)


def test_done_stops_queued_work_and_reopen_uses_new_epoch(setup):
    store, relay, a, _ = setup
    relay.submit("collaboration", "core.done.v1", "Agreed on the design.", session=a)
    d = store.discussion("collaboration")
    assert d["state"] == "completed" and d["ended_by"] == "author"
    reopened = relay.control("collaboration", "reopen", first="reviewer")
    assert reopened["epoch"] == 2 and not reopened["claimed"]
    relay.tick()
    assert len(FakeAdapter.deliveries) == 2


def test_exclusive_endpoint_lease(setup):
    _, relay, _, _ = setup
    with pytest.raises(RelayError, match="already belongs"):
        relay.start("other", "Other goal", {"a": "one", "b": "two"}, "a")


def test_restart_reconciles_sending_without_resend(setup):
    store, relay, a, _ = setup
    action = relay.submit("collaboration", "core.handoff.v1", "Read this", session=a)
    job = next(j for j in store.jobs() if j["id"] == action["event"])
    job["state"] = "sending"
    store.job(job)
    relay.recover()
    relay.tick()
    assert store.discussion("collaboration")["state"] == "paused"
    assert len(FakeAdapter.deliveries) == 1


def test_unknown_action_rejected_and_registry_extension(setup, monkeypatch):
    _, relay, a, _ = setup
    with pytest.raises(RelayError, match="Unknown action"):
        relay.submit("collaboration", "made-up.v1", "x", session=a)
    monkeypatch.setitem(
        ACTIONS, "review.request.v1", {"terminal": True, "effect": "handoff", "required": "text"}
    )
    d = relay.store.discussion("collaboration")
    d["enabled_actions"].append("review.request.v1")
    relay.store.put("discussion", d["id"], d)
    result = relay.submit("collaboration", "review.request.v1", "Review the design", session=a)
    assert result["accepted"]


def test_cleanup_is_dry_run_and_preserves_open_discussions(setup):
    store, relay, a, _ = setup
    assert cleanup(store, 0, True)["closed_discussions"] == []
    result = relay.submit("collaboration", "core.done.v1", "Outcome", session=a)
    assert cleanup(store, 0, False)["closed_discussions"] == ["collaboration"]
    assert store.discussion("collaboration")
    cleanup(store, 0, True)
    assert store.all("discussion") == []
    assert Path(result["artifact"]).exists()
    assert list((store.root / "trash").glob("*.json"))


def test_concurrent_starts_only_one_acquires_endpoints(setup):
    store, relay, a, _ = setup
    relay.submit("collaboration", "core.done.v1", "First finished", session=a)
    outcomes = []

    def start(name):
        other = Store(store.root)
        try:
            Relay(other).start(name, "Goal", {"a": "one", "b": "two"}, "a")
            outcomes.append("accepted")
        except RelayError:
            outcomes.append("blocked")
        finally:
            other.close()

    threads = [threading.Thread(target=start, args=(name,)) for name in ("x", "y")]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert sorted(outcomes) == ["accepted", "blocked"]


def test_codex_completion_requires_complete_new_record(tmp_path):
    path = tmp_path / "native.jsonl"
    path.write_text(json.dumps({"type": "event_msg", "payload": {"type": "task_started"}}) + "\n")
    store = Store(tmp_path / "runtime")
    native = CodexAdapter(store)
    endpoint = {"transcript": str(path)}
    cursor = native.cursor(endpoint)
    assert native.inspect(endpoint)["status"] == "busy"
    record = json.dumps({"type": "event_msg", "payload": {"type": "task_complete"}})
    with path.open("a") as stream:
        stream.write(record)
    assert not native.complete(endpoint, cursor)
    with path.open("a") as stream:
        stream.write("\n")
    assert native.complete(endpoint, cursor)
    assert len(list(native_events(path))) == 2
    store.close()


def test_configured_action_schema_and_stale_revision(setup):
    store, _, a, _ = setup
    (store.root / "config.yaml").write_text("""
schema_version: 1
actions:
  review.note.v1:
    terminal: false
    effect: record
    input_schema:
      type: object
      required: [text, confidence]
      additionalProperties: false
      properties:
        text: {type: string}
        confidence: {type: number, minimum: 0, maximum: 1}
""")
    relay = Relay(store)
    d = store.discussion("collaboration")
    d["enabled_actions"].append("review.note.v1")
    store.put("discussion", d["id"], d)
    with pytest.raises(RelayError, match="schema validation"):
        relay.submit(
            "collaboration",
            "review.note.v1",
            "Note",
            session=a,
            payload={"text": "Note", "confidence": 2},
        )
    with pytest.raises(RelayError, match="Stale discussion"):
        relay.submit(
            "collaboration",
            "review.note.v1",
            "Note",
            session=a,
            payload={"text": "Note", "confidence": 0.8},
            expected_revision=-1,
        )
    result = relay.submit(
        "collaboration",
        "review.note.v1",
        "Note",
        session=a,
        payload={"text": "Note", "confidence": 0.8},
        idem="note-1",
    )
    assert not result["terminal"]
    assert not store.discussion("collaboration")["sealed"]
    relay.submit("collaboration", "core.done.v1", "Concluded", session=a)


def test_bad_configuration_rejects_unknown_keys_and_action_override(setup):
    from pydantic import ValidationError

    store, _, _, _ = setup
    (store.root / "config.yaml").write_text("unknown: true\n")
    with pytest.raises(ValidationError):
        Relay(store)
    (store.root / "config.yaml").write_text(
        "actions:\n  core.done.v1:\n    terminal: true\n    effect: complete\n"
    )
    with pytest.raises(RelayError, match="cannot replace"):
        Relay(store)


def test_ambiguous_delivery_pauses_and_never_blindly_retries(setup, monkeypatch):
    store, relay, a, _ = setup
    action = relay.submit("collaboration", "core.handoff.v1", "Read this", session=a)
    store.put("signal", a, {"generation": 1})
    monkeypatch.setattr(FakeAdapter, "deliver", lambda *args: {"state": "unknown"})
    relay.tick()
    assert store.discussion("collaboration")["state"] == "paused"
    relay.control("collaboration", "resume")
    relay.tick()
    job = next(j for j in store.jobs() if j["id"] == action["event"])
    assert job["state"] == "unknown" and job["attempts"] == 1


def test_cli_human_answer_queues_only_one_wakeup(setup):
    _, relay, a, _ = setup
    result = relay.submit("collaboration", "core.ask-human.v1", "Continue?", session=a)
    relay.answer("collaboration", result["question"], "Yes", human=True)
    relay.tick()
    relay.tick()
    assert len(FakeAdapter.deliveries) == 2
    with pytest.raises(RelayError, match="not pending"):
        relay.answer("collaboration", result["question"], "Yes again", human=True)


def test_hooks_preserve_session_identity_and_generation(tmp_path, monkeypatch):
    from mirror.relay.integration import hook

    store = Store(tmp_path / "runtime")
    session, launch = uid(), uid()
    monkeypatch.setenv("MIRROR_CHAT_LAUNCH_ID", launch)
    env = tmp_path / "env"
    monkeypatch.setenv("CLAUDE_ENV_FILE", str(env))
    hook(store, {"session_id": session, "hook_event_name": "SessionStart", "cwd": str(tmp_path)})
    assert session in env.read_text()
    hook(store, {"session_id": session, "hook_event_name": "UserPromptSubmit"})
    assert store.get("signal", session)["status"] == "busy"
    hook(store, {"session_id": session, "hook_event_name": "Stop"})
    assert store.get("signal", session)["generation"] == 1
    assert store.get("signal", session)["status"] == "idle"
    assert (
        json.loads((store.root / "launches" / f"{launch}.json").read_text())["session"] == session
    )
    store.close()


def test_elapsed_limit_pauses_and_explicit_resume_resets_window(setup):
    store, relay, _, _ = setup
    d = store.discussion("collaboration")
    d.update(max_elapsed_seconds=1, created=0)
    store.put("discussion", d["id"], d)
    relay.tick()
    assert store.discussion("collaboration")["state"] == "paused"
    relay.control("collaboration", "resume")
    relay.tick()
    assert store.discussion("collaboration")["state"] == "active"


def test_notice_supplies_runtime_when_harness_filters_environment(setup):
    store, _, _, _ = setup
    message = FakeAdapter.deliveries[0][1]
    assert "--home " + str(store.root) in message
    assert "Do not rely on environment variables" in message


def test_action_policy_is_snapshotted_for_an_open_discussion(setup):
    store, relay, a, _ = setup
    d = store.discussion("collaboration")
    d["action_definitions"]["core.done.v1"]["input_schema"]["properties"]["text"]["minLength"] = 10
    store.put("discussion", d["id"], d)
    with pytest.raises(RelayError, match="schema validation"):
        relay.submit("collaboration", "core.done.v1", "Short", session=a)
    relay.submit("collaboration", "core.done.v1", "A complete conclusion", session=a)

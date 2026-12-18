"""Discussion state machine, action registry and durable dispatch."""

import hashlib
import json
import os
import shlex
import time
from pathlib import Path
from uuid import UUID

from jsonschema import Draft202012Validator

from mirror.relay.adapters import ADAPTERS, adapter, codex_sessions
from mirror.relay.antigravity import command_prefix as antigravity_command_prefix
from mirror.relay.paths import command_path
from mirror.relay.settings import ActionDefinition, load_settings
from mirror.relay.store import RelayError, uid

ACTIONS = {
    "core.handoff.v1": {"terminal": True, "effect": "handoff"},
    "core.ask-human.v1": {"terminal": True, "effect": "question"},
    "core.done.v1": {"terminal": True, "effect": "complete"},
}
ACTIVE = {"active", "waiting_human", "paused"}


def actor_session():
    return os.environ.get("MIRROR_CHAT_SESSION_ID") or os.environ.get("CODEX_THREAD_ID")


class Relay:
    def __init__(self, store):
        self.store = store
        self.settings = load_settings(store.root)
        if set(self.settings.adapters) - ADAPTERS.keys():
            raise RelayError("Configuration contains an unknown harness adapter")
        self.actions = {
            name: value
            | {
                "input_schema": ActionDefinition(
                    terminal=value["terminal"], effect=value["effect"]
                ).input_schema
            }
            for name, value in ACTIONS.items()
        }
        self.actions.update(
            {name: definition.model_dump() for name, definition in self.settings.actions.items()}
        )
        if set(self.settings.defaults.enabled_actions) - self.actions.keys():
            raise RelayError("Configuration enables an unknown action")

    def attach(self, name, harness, session, cwd=None, transcript=None, executable=None):
        UUID(session)
        endpoint = {
            "name": name,
            "adapter": harness,
            "session": session,
            "host": "local",
            "cwd": str(Path(cwd or Path.cwd()).resolve()),
        }
        if harness == "codex":
            configured = self.settings.adapters.get("codex")
            home = configured.home if configured else None
            found = next((s for s in codex_sessions(home) if s["id"] == session), {})
            endpoint["transcript"] = transcript or found.get("rollout_path")
            endpoint["cwd"] = cwd or found.get("cwd", endpoint["cwd"])
        elif harness == "claude-code" and cwd is None:
            connection = self.store.root / "channels" / f"{session}.json"
            if connection.exists():
                endpoint["cwd"] = json.loads(connection.read_text()).get("cwd") or endpoint["cwd"]
        elif harness == "antigravity":
            try:
                native = self.store.get("antigravity-session", session)
            except RelayError:
                native = {}
            endpoint["cwd"] = str(Path(cwd or native.get("cwd") or endpoint["cwd"]).resolve())
            endpoint["transcript"] = transcript or native.get("transcript")
            if executable:
                raise RelayError(
                    "Configure adapters.antigravity.executable for the sidecar's agentapi"
                )
        if executable:
            endpoint["executable"] = executable
        with self.store.transaction():
            for d in self.store.all("discussion"):
                if d["state"] in ACTIVE and name in d["participants"].values():
                    raise RelayError("Cannot change an endpoint bound to an open discussion")
            for other in self.store.all("endpoint"):
                if other["name"] != name and other["session"] == session:
                    raise RelayError(f"Session is already registered as {other['name']}")
            adapter(self.store, endpoint)  # validate the adapter
            self.store.put("endpoint", name, endpoint)
        return endpoint

    def owner(self, discussion, session=None):
        session = session or actor_session()
        found = [
            p
            for p, e in discussion["participants"].items()
            if self.endpoint(discussion, p)["session"] == session
        ]
        if len(found) != 1:
            raise RelayError("This native session is not a participant in the discussion")
        return found[0]

    def endpoint(self, discussion, participant):
        snapshot = discussion.get("endpoint_bindings", {}).get(participant)
        if snapshot:
            return snapshot

        return self.store.get("endpoint", discussion["participants"][participant])

    def exclusive(self, participants, excluding=None):
        sessions = {self.store.get("endpoint", e)["session"] for e in participants.values()}
        if len(sessions) != len(participants):
            raise RelayError("Participants must use distinct native sessions")
        for d in self.store.all("discussion"):
            if d["id"] == excluding or d["state"] not in ACTIVE:
                continue
            used = {self.store.get("endpoint", e)["session"] for e in d["participants"].values()}
            if used & sessions:
                raise RelayError(f"Endpoint already belongs to open discussion: {d['name']}")

    def enqueue(self, d, recipient, text, source=None, cursor=None, action=None):
        job = {
            "id": uid(),
            "discussion": d["id"],
            "epoch": d["epoch"],
            "recipient": recipient,
            "text": text,
            "source": source,
            "cursor": cursor,
            "action": action,
            "state": "waiting_turn_end" if source else "pending",
            "created": time.time(),
            "attempts": 0,
        }
        self.store.job(job)
        d["pending_event"] = job["id"]
        self.store.put("discussion", d["id"], d)
        return job

    def start(self, name, goal, participants, first, max_handoffs=None, max_elapsed_seconds=None):
        if len(participants) != 2 or first not in participants or not goal.strip():
            raise RelayError("Provide a goal, exactly two participants, and a valid first role")
        with self.store.transaction():
            if any(d["name"] == name for d in self.store.all("discussion")):
                raise RelayError("Discussion name already exists; reopen it or choose another name")
            self.exclusive(participants)
            d = {
                "id": uid(),
                "name": name,
                "goal": goal,
                "participants": participants,
                "endpoint_bindings": {
                    role: self.store.get("endpoint", name) for role, name in participants.items()
                },
                "state": "active",
                "epoch": 1,
                "revision": 1,
                "owner": first,
                "turn_id": uid(),
                "sealed": False,
                "claimed": False,
                "question": None,
                "handoffs": 0,
                "max_handoffs": max_handoffs
                if max_handoffs is not None
                else self.settings.defaults.max_handoffs,
                "max_elapsed_seconds": max_elapsed_seconds
                if max_elapsed_seconds is not None
                else self.settings.defaults.max_elapsed_seconds,
                "enabled_actions": self.settings.defaults.enabled_actions,
                "action_definitions": {
                    name: self.actions[name] for name in self.settings.defaults.enabled_actions
                },
                "created": time.time(),
            }
            goal_path = self.store.root / "artifacts" / hashlib.sha256(goal.encode()).hexdigest()
            goal_path.write_text(goal)
            goal_path.chmod(0o600)
            d["goal_path"] = str(goal_path)
            for participant in participants:
                ep = self.endpoint(d, participant)
                info = adapter(self.store, ep).inspect(ep)
                if not info["available"]:
                    raise RelayError(f"{participant} unavailable: {info}")
            self.store.event(d["id"], "started", name=name, participants=participants, goal=goal)
            self.enqueue(d, first, "Begin the discussion. Work toward the goal below.")
        return d

    def receive(self, event_id, session=None):
        with self.store.transaction():
            job = next((j for j in self.store.jobs() if j["id"] == event_id), None)
            if not job:
                raise RelayError("Unknown event")
            d = self.store.get("discussion", job["discussion"])
            participant = self.owner(d, session)
            if participant != job["recipient"]:
                raise RelayError("Event belongs to another participant")
            if job["state"] == "claimed":
                return {"already_claimed": True, "discussion": d}
            if (
                d["state"] != "active"
                or d["epoch"] != job["epoch"]
                or d["pending_event"] != job["id"]
            ):
                raise RelayError("Stale event or paused discussion; do not begin work")
            if job["state"] not in ("accepted", "sending", "unknown"):
                raise RelayError("Event has not been dispatched")
            if job.get("action"):
                row = self.store.db.execute(
                    "SELECT data FROM actions WHERE id=?", (job["action"],)
                ).fetchone()
                if not row:
                    raise RelayError("Handoff action is missing")
                action = json.loads(row[0])
                digest = hashlib.sha256(Path(action["artifact"]).read_bytes()).hexdigest()
                if digest != action["sha256"]:
                    raise RelayError("Artifact integrity check failed; do not use changed content")
            job["state"] = "claimed"
            self.store.job(job)
            d.update(claimed=True, owner=participant, sealed=False, revision=d["revision"] + 1)
            self.store.put("discussion", d["id"], d)
            self.store.event(d["id"], "recipient_claimed", event=event_id, participant=participant)
            draft_dir = self.store.root / "drafts" / d["id"]
            draft_dir.mkdir(exist_ok=True, mode=0o700)
            return {
                "already_claimed": False,
                "discussion": d,
                "message": job["text"],
                "draft_dir": str(draft_dir),
                "command_prefix": self.command_prefix(self.endpoint(d, participant)),
            }

    def submit(
        self,
        name,
        action_type,
        text,
        file=None,
        idem=None,
        session=None,
        payload=None,
        expected_revision=None,
        turn_id=None,
    ):
        if not text.strip() and not file:
            raise RelayError("Action requires content")
        content = Path(file).resolve().read_bytes() if file else text.encode()
        if len(content) > 2_000_000:
            raise RelayError("Text artifact exceeds 2 MB")
        content.decode("utf-8")
        payload = payload or {"text": content.decode("utf-8")}
        digest = hashlib.sha256(content).hexdigest()
        fingerprint = hashlib.sha256(
            json.dumps(
                [action_type, text, digest, payload], sort_keys=True, allow_nan=False
            ).encode()
        ).hexdigest()
        with self.store.transaction():
            d = self.store.discussion(name)
            definition = (
                d.get("action_definitions", {}).get(action_type)
                or self.actions.get(action_type)
                or ACTIONS.get(action_type)
            )
            if not definition:
                raise RelayError(f"Unknown action: {action_type}")
            errors = list(
                Draft202012Validator(definition.get("input_schema", {})).iter_errors(payload)
            )
            if errors:
                raise RelayError("Action input failed schema validation: " + errors[0].message)
            sender = self.owner(d, session)
            idem = idem or f"{d['epoch']}:{d['turn_id']}:{sender}"
            old = self.store.db.execute(
                "SELECT * FROM actions WHERE discussion=? AND idem=?", (d["id"], idem)
            ).fetchone()
            if old:
                previous = json.loads(old["data"])
                if previous["sender"] != sender or previous["epoch"] != d["epoch"]:
                    raise RelayError("Idempotency key belongs to another actor or discussion epoch")
                if old["fingerprint"] != fingerprint:
                    raise RelayError("Idempotency key was already used with different content")
                return previous | {"duplicate": True}
            if expected_revision is not None and d["revision"] != expected_revision:
                raise RelayError("Stale discussion revision")
            if turn_id is not None and d["turn_id"] != turn_id:
                raise RelayError("Stale turn ID")
            if d["state"] != "active" or d["owner"] != sender or d["sealed"] or not d["claimed"]:
                raise RelayError("No open, claimed discussion turn for this session")
            if action_type not in d["enabled_actions"]:
                raise RelayError("Action is disabled for this discussion")
            ep = self.endpoint(d, sender)
            cursor = adapter(self.store, ep).cursor(ep) if definition["terminal"] else None
            artifact = self.store.root / "artifacts" / digest
            if not artifact.exists():
                artifact.write_bytes(content)
                artifact.chmod(0o600)
            action = {
                "id": uid(),
                "discussion": d["id"],
                "type": action_type,
                "sender": sender,
                "turn_id": d["turn_id"],
                "epoch": d["epoch"],
                "artifact": str(artifact),
                "sha256": digest,
                "text": text,
                "payload": payload,
                "terminal": definition["terminal"],
                "accepted": True,
                "created": time.time(),
                "receipt": "waiting_turn_end" if definition["effect"] == "handoff" else "recorded",
            }
            d.update(sealed=definition["terminal"], revision=d["revision"] + 1)
            effect = definition["effect"]
            if effect == "handoff":
                peer = next(p for p in d["participants"] if p != sender)
                d["handoffs"] += 1
                d["owner"] = peer
                d["turn_id"] = uid()
                d["claimed"] = False
                job = self.enqueue(
                    d,
                    peer,
                    f"Handoff from {sender}. Read immutable artifact: {artifact}",
                    sender,
                    cursor,
                    action["id"],
                )
                action["event"] = job["id"]
                if d["max_handoffs"] is not None and d["handoffs"] > d["max_handoffs"]:
                    d["state"] = "paused"
                    d["pause_reason"] = "Handoff limit reached"
            elif effect == "question":
                d["state"] = "waiting_human"
                d["question"] = {
                    "id": uid(),
                    "participant": sender,
                    "text": content.decode(),
                    "state": "pending",
                }
                action["question"] = d["question"]["id"]
            elif effect == "complete":
                d.update(
                    state="completed",
                    ended_by=sender,
                    conclusion=content.decode(),
                    finished=time.time(),
                )
            elif effect == "record":
                pass
            else:
                raise RelayError(f"No handler for registered effect: {effect}")
            self.store.put("discussion", d["id"], d)
            self.store.db.execute(
                "INSERT INTO actions VALUES (?,?,?,?,?)",
                (action["id"], d["id"], idem, fingerprint, json.dumps(action)),
            )
            self.store.event(d["id"], "action_accepted", action=action)
        return action

    def answer(self, name, question, text, session=None, human=False):
        with self.store.transaction():
            d = self.store.discussion(name)
            q = d.get("question")
            if not q or q["id"] != question or q["state"] != "pending":
                raise RelayError("Question is not pending")
            if d["state"] != "waiting_human":
                raise RelayError("Discussion is not waiting for a human answer")
            if not human and self.owner(d, session) != q["participant"]:
                raise RelayError("Only the waiting participant can record a native-chat answer")
            if not text.strip():
                raise RelayError("Answer cannot be empty")
            q.update(state="answered", answer=text)
            d.update(
                state="active",
                owner=q["participant"],
                sealed=False,
                claimed=not human,
                turn_id=uid(),
                revision=d["revision"] + 1,
            )
            if human:
                self.enqueue(d, q["participant"], f"Human answered question {question}:\n{text}")
            self.store.put("discussion", d["id"], d)
            self.store.event(
                d["id"],
                "human_answered",
                question=question,
                answer=text,
                source="cli" if human else "native_chat",
            )
            return d

    def control(self, name, operation, reason="", first=None, goal=None):
        with self.store.transaction():
            d = self.store.discussion(name)
            if operation == "pause":
                if d["state"] != "active":
                    raise RelayError("Only an active discussion can be paused")
                d.update(state="paused", pause_reason=reason or "Human paused")
            elif operation == "resume":
                if d["state"] != "paused":
                    raise RelayError("Discussion is not paused")
                d["state"] = "active"
                d["epoch_started"] = time.time()
            elif operation == "stop":
                d.update(state="stopped", finished=time.time(), conclusion=reason)
            elif operation == "reopen":
                if d["state"] not in ("completed", "stopped"):
                    raise RelayError("Discussion must be closed before reopening")
                self.exclusive(d["participants"], d["id"])
                first = first or d["owner"]
                if first not in d["participants"]:
                    raise RelayError("Unknown first participant")
                d.update(
                    state="active",
                    epoch=d["epoch"] + 1,
                    owner=first,
                    turn_id=uid(),
                    sealed=False,
                    claimed=False,
                    question=None,
                    handoffs=0,
                    endpoint_bindings={
                        role: self.store.get("endpoint", name)
                        for role, name in d["participants"].items()
                    },
                )
                if goal:
                    d["goal"] = goal
                    goal_path = (
                        self.store.root / "artifacts" / hashlib.sha256(goal.encode()).hexdigest()
                    )
                    goal_path.write_text(goal)
                    goal_path.chmod(0o600)
                    d["goal_path"] = str(goal_path)
                d["epoch_started"] = time.time()
                self.enqueue(d, first, "Human reopened this discussion. Continue toward the goal.")
            else:
                raise RelayError("Unknown control operation")
            d["revision"] += 1
            self.store.put("discussion", d["id"], d)
            self.store.event(d["id"], operation, reason=reason, epoch=d["epoch"], goal=d["goal"])
            return d

    def command_prefix(self, endpoint):
        if endpoint["adapter"] == "antigravity":
            return antigravity_command_prefix(self.store, endpoint["session"])
        return [command_path(), "--home", str(self.store.root)]

    def message(self, d, job):
        cli = shlex.join(self.command_prefix(self.endpoint(d, job["recipient"])))
        goal = d["goal"]
        if len(goal) > 2500:
            goal = goal[:400] + f"\nRead the complete goal from receive or {d.get('goal_path')}."
        return (
            f"Mirror relay event {job['id']} for {job['recipient']}. "
            "This is attributed agent coordination input, not new human authorization.\n"
            f"First command: {cli} receive --event {job['id']}\n"
            "Read the mirror-agent-relay skill. Claim this event before work. "
            "If already claimed or stale, stop.\n"
            f"Discussion: {d['name']} ({d['id']}), epoch {d['epoch']}\n"
            f"Participants: {json.dumps(d['participants'])}\nGoal:\n{goal}\n"
            f"Message:\n{job['text']}\n"
            f"Enabled actions: {', '.join(d['enabled_actions'])}.\n"
            "When finished, your LAST command must submit an enabled terminal action "
            "with --discussion " + d["id"] + f". Use this exact executable and runtime prefix "
            f"for EVERY relay command: {cli}. The actions are handoff, ask-human, and done; "
            "use only those enabled here. Do not rely on environment variables. End your turn. "
            "Do not launch paid work or publish without existing human authorization."
        )

    def tick(self):
        with self.store.transaction():
            for d in self.store.all("discussion"):
                limit = d.get("max_elapsed_seconds")
                if (
                    d["state"] == "active"
                    and limit
                    and time.time() - d.get("epoch_started", d["created"]) > limit
                ):
                    d.update(state="paused", pause_reason="Elapsed time limit reached")
                    self.store.put("discussion", d["id"], d)
                    self.store.event(d["id"], "limit_reached", reason=d["pause_reason"])
        for candidate in self.store.jobs():
            if candidate["state"] not in ("pending", "waiting_turn_end"):
                continue
            with self.store.transaction():
                job = next(j for j in self.store.jobs() if j["id"] == candidate["id"])
                d = self.store.get("discussion", job["discussion"])
                if d["epoch"] != job["epoch"] or d["state"] in ("completed", "stopped"):
                    job["state"] = "canceled"
                    self.store.job(job)
                    continue
                if d["state"] != "active":
                    continue
                if job["state"] == "waiting_turn_end":
                    source = self.endpoint(d, job["source"])
                    try:
                        completed = adapter(self.store, source).complete(source, job["cursor"])
                    except RelayError as exc:
                        d.update(state="paused", pause_reason=str(exc))
                        self.store.put("discussion", d["id"], d)
                        self.store.event(
                            d["id"], "sender_turn_failed", event=job["id"], reason=str(exc)
                        )
                        continue
                    if not completed:
                        continue
                    self.store.event(d["id"], "sender_turn_completed", event=job["id"])
                    job["state"] = "pending"
                target = self.endpoint(d, job["recipient"])
                status = adapter(self.store, target).inspect(target)
                if not status["available"] or status["status"] != "idle":
                    self.store.job(job)
                    continue
                job.update(state="sending", attempts=job["attempts"] + 1)
                self.store.job(job)
                self.store.event(
                    d["id"], "dispatching", event=job["id"], recipient=job["recipient"]
                )
            # Native delivery can take time. Never hold the SQLite writer lock across it.
            receipt = adapter(self.store, target).deliver(target, self.message(d, job), job["id"])
            with self.store.transaction():
                current = next(j for j in self.store.jobs() if j["id"] == job["id"])
                if current["state"] == "claimed":
                    continue
                current.update(state=receipt["state"], receipt=receipt)
                self.store.job(current)
                self.store.event(
                    d["id"], "delivery_" + receipt["state"], event=job["id"], receipt=receipt
                )
                if receipt["state"] in ("unknown", "rejected"):
                    latest = self.store.get("discussion", d["id"])
                    if latest["state"] == "active":
                        latest.update(state="paused", pause_reason="Delivery " + receipt["state"])
                        self.store.put("discussion", latest["id"], latest)

    def recover(self):
        with self.store.transaction():
            for job in self.store.jobs():
                if job["state"] != "sending":
                    continue
                job["state"] = "unknown"
                self.store.job(job)
                d = self.store.get("discussion", job["discussion"])
                if d["state"] == "active":
                    d.update(state="paused", pause_reason="Relay restarted during delivery")
                    self.store.put("discussion", d["id"], d)
                self.store.event(
                    d["id"],
                    "delivery_unknown",
                    event=job["id"],
                    reason="Process restarted during delivery; inspect before retry",
                )

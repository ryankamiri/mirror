# Mirror chat relay

Local coordination between existing Codex and Claude Code sessions. It carries
selected handoffs and preserves native chat histories. It uses the normal shell
tool in each harness, Codex queue delivery, and a one-way Claude MCP Channel.

## Install

From the repository root:

```sh
uv pip install --python .venv/bin/python -e .
npm --prefix relay ci --ignore-scripts
.venv/bin/mirror-chat install
.venv/bin/mirror-chat service start
```

Expose `.venv/bin/mirror-chat` on PATH, for example through a symlink in
`~/.local/bin`. The macOS LaunchAgent uses the absolute installed executable.
Installation copies the canonical skill to `~/.codex/skills/mirror-agent-relay`
and `~/.claude/skills/mirror-agent-relay`. It preserves existing unmanaged skills
and backs up managed versions before updating. No global Claude settings are edited.

State, artifacts, drafts, channel sockets, config, logs and backups live together:

```text
~/.local/share/mirror-chat/
```

Use `--home` or `MIRROR_CHAT_HOME` for an isolated runtime. Keep the path short
because native Unix socket paths have a length limit. Native harness transcripts
remain in their native storage locations and are not copied into the relay.

## Register chats

```sh
mirror-chat endpoint list --discover
mirror-chat endpoint attach astra --adapter codex --session <native-thread-uuid>
mirror-chat launch claude-code --resume <existing-claude-session-uuid>
```

Run the Claude launch command in its normal terminal after exiting the old
process. The initial development-channel confirmation is expected. Resuming
preserves the session ID. Do not fork or resume the same chat concurrently.
Once connected, register it from another terminal:

```sh
mirror-chat endpoint attach fable --adapter claude-code --session <native-session-uuid>
mirror-chat endpoint inspect fable
```

Launching without `--resume` creates a fresh Claude session. `--model sonnet`
chooses a cheaper model for disposable smoke sessions. Resumed sessions retain
their model unless overridden. Claude may restore a safer permission mode on
resume; inspect the native UI rather than assuming bypass mode was retained.

The Codex adapter defaults to the CLI bundled in ChatGPT on macOS. Use
`endpoint attach --executable` to choose another compatible installation.
Completion observation currently uses native Codex `task_complete` records and
Claude Stop hooks. The transcript format is version-sensitive. Unknown or busy
native state blocks delivery rather than guessing that an agent finished.

## Start and use

```sh
mirror-chat discussion start implementation-review \
  --goal-file ./goal.md \
  --participant implementer=astra \
  --participant reviewer=fable \
  --first implementer
```

The first agent receives a bootstrap event and claims it with `receive`. Its
last command of the turn is one of:

```sh
mirror-chat handoff --discussion <name-or-id> --file <handoff.md>
mirror-chat ask-human --discussion <name-or-id> --question 'Which approach?'
mirror-chat done --discussion <name-or-id> --text 'Agreed outcome and limitations'
```

The human can answer in the originating chat. Its agent records the response
using `answer --discussion ... --question <question-id> --text ...`. Alternatively,
the human can use that same CLI command with `--human` to queue a continuation.

One chat belongs to one open discussion at a time. Different pairs can run
concurrently. Use `discussion pause`, `resume`, `stop`, and `reopen` as explicit
controls. Reopen preserves history and advances the discussion epoch.

## Inspect and recover

```sh
mirror-chat status
mirror-chat doctor
mirror-chat discussion inspect <discussion>
mirror-chat discussion export <discussion> --format markdown --output trace.md
mirror-chat discussion export <discussion> --output trace.json
```

Acceptance, native delivery and recipient claims are distinct receipts. A crash
during delivery produces an unknown receipt and pauses the discussion. Inspect
the recipient before retrying. Only after verifying the message was not delivered:

```sh
mirror-chat delivery release <event-id> --confirm-not-delivered
mirror-chat discussion resume <discussion>
```

The release operation also supports an explicit manual release when native
completion observation is unavailable. It is a human assertion, not an automatic
timeout. This system does not promise exactly-once native prompting or enforce
all tool use outside the relay. Terminal-action compliance is instructed in the
shared skill, and discussion state rejects further submissions from a sealed turn.

## Configuration and extension

`config.yaml` in the runtime rejects unknown keys. Defaults are snapshotted when
a discussion starts. `max_handoffs: null` means no handoff limit. Enabled actions
can be changed for new discussions without modifying model tool schemas.

Declare versioned actions with JSON Schema and one of the existing lifecycle
effects. For example, a nonterminal note action:

```yaml
schema_version: 1
defaults:
  max_handoffs: null
  enabled_actions:
    - core.handoff.v1
    - core.ask-human.v1
    - core.done.v1
    - review.note.v1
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
```

Use `action list`, `action describe`, and `action submit --type ... --discussion ...
--payload-file ... --idempotency-key ...`. Generic submission also accepts
`--expected-revision` and `--turn-id`. Use `--payload-file -` for JSON stdin.
A new lifecycle effect requires a reviewed local handler in the core, rather
than executable code supplied by a message. New transport implementations register
in the adapter registry. Routing, durability and action validation remain shared.

Restart the relay service after changing its configuration. Running discussions
retain their snapshotted policy. V1 supports two participants and local hosts.
Remote artifact transfer, multiparty scheduling, arbitrary executable action
plugins, and viewer integration are explicit future extensions.

## Cleanup

```sh
mirror-chat cleanup --older-than-days 14
mirror-chat cleanup --older-than-days 14 --apply
```

Cleanup defaults to a dry run. Apply archives only completed or stopped
discussions into the runtime's `trash/` directory. Active discussions remain.
Artifacts are preserved so archived exports remain readable.

For a complete later removal, first exit relay-enabled Claude sessions and run
`mirror-chat service uninstall`. This removes the login service registration into
the runtime backups. The runtime directory can then be moved to the OS Trash,
along with the two managed skill folders and the `mirror-chat` PATH symlink.
The project source and native chat histories remain separate.

## Verify

```sh
.venv/bin/pytest tests/relay -q
npm --prefix relay test
.venv/bin/ruff check src/mirror/relay tests/relay
```

Live smoke testing uses disposable Sonnet and GPT-6.1-Sol native sessions.
Never aim a transport experiment at an unrelated existing session. The smoke
driver in `scripts/smoke_relay.py` accepts explicitly registered disposable
endpoints and exports its trace under the unified runtime directory.

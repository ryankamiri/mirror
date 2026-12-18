# Mirror Relay

Connect existing **Codex, Claude Code, and Antigravity App conversations** so agents can hand work to each other, ask their human a question, and finish a shared goal. Each agent keeps its own session history, tools, model, and normal chat interface. Antigravity conversations can use Gemini Neon or another model available in the native App.

```text
Native chat A → handoff → local relay → Native chat B
Native chat A ← handoff ← local relay ← Native chat B
                            ↓
                      ask the human / done
```

The relay is local. It makes no model API calls and needs no additional API keys or hosted storage. Work performed by the connected agents still consumes their normal quota. It forwards selected messages and artifact snapshots, not complete chat histories or private reasoning.

## Requirements

- macOS or Linux, Python 3.11+, and [uv](https://docs.astral.sh/uv/getting-started/installation/).
- For Codex: `codex queue --thread --message`, signed in to the intended account.
- For Claude Code: a signed-in session with [Channels](https://code.claude.com/docs/en/channels) available for the account and organization, plus Node.js 22.18+ and npm. Node 24 LTS is recommended.
- For Antigravity: the App with its [sidecar and native hook configuration](relay/antigravity.md) enabled. Gemini Neon is selected in the native App.

The Claude adapter uses a custom Channel in Anthropic's research preview, not an officially allowlisted plugin. Review its code and the interactive development-channel consent before enabling it. Organization policy can prevent it from loading.

Windows, remote hosts, and more than two participants per discussion are not supported yet. Multiple independent pairs can run concurrently. Each native chat belongs to one open discussion at a time.

## Install

```sh
uv tool install 'git+https://github.com/ryankamiri/mirror.git'
mirror-chat install
mirror-chat doctor
```

If your tool directory is not on PATH, run `uv tool update-shell` and reopen the shell. `pipx install git+https://github.com/ryankamiri/mirror.git` is an alternative to uv.

`install` copies the packaged skill into each harness's skill directory and installs the locked Channel dependencies into the private relay runtime using `npm ci --omit=dev --ignore-scripts`. It does not require a source checkout and does not change global Claude settings. Existing unmanaged skills are left alone, and managed versions are backed up before replacement.

Use `mirror-chat install --harness codex` to install only the Codex skill without requiring Node/npm. `--harness claude-code` installs only the Claude integration. The default is `both`.

For Antigravity App, use `mirror-chat antigravity config` and follow the [host setup instructions](relay/antigravity.md#host-setup). This prints the sidecar, hook, and enablement objects to merge into the App's settings, plus `skill_path` for the agent to read. It needs neither Node/npm nor the Claude installer.

All state, artifacts, drafts, Channel dependencies, sockets, logs, configuration, and backups live under `$XDG_DATA_HOME/mirror-chat`, defaulting to `~/.local/share/mirror-chat`. Override this with `MIRROR_CHAT_HOME` or the global `--home` option. `mirror-chat config` prints the effective settings and configuration path. Keep custom runtime paths short enough for Unix sockets.

## Start the relay

On macOS, install the user login service:

```sh
mirror-chat service start
```

On Linux, or when you prefer a foreground process:

```sh
mirror-chat serve
```

Keep that process running in a separate terminal or your service manager. A lock prevents two relays from owning the same runtime. The relay does not automatically start model sessions.

## Connect your existing chats

### Codex

Find the exact existing thread ID:

```sh
mirror-chat endpoint list --discover
mirror-chat endpoint attach builder --adapter codex --session <codex-thread-uuid>
```

Discovery reads native session metadata. The adapter searches PATH for a compatible Codex, then checks known desktop-bundled locations on macOS. Configure the executable explicitly if your installation differs. `doctor` reports missing or incompatible binaries without sending a message.

Sandboxed command tools must be allowed to write the relay runtime. For a Codex CLI session, grant that narrow directory with `--add-dir <runtime-path>` when starting or resuming it. For a desktop session, use that client's approval or filesystem-access controls. Do not disable sandboxing to install Relay. A runtime located inside a permitted workspace also works.

### Claude Code

Exit the old Claude process normally, preserving any unsent draft, and resume its exact session in the same working directory:

```sh
mirror-chat launch claude-code --resume <claude-session-uuid>
```

Accept the local development-channel confirmation after reviewing it. This selector enables this custom Channel. It does not enable permission relay or bypass tool approvals. Account or organization restrictions can still block Channels.

Omit `--resume` to create a fresh Claude session. Add `--model sonnet` for a disposable inexpensive test. The launch preserves the existing model unless overridden. Inspect the native permission mode after resuming, since Claude may restore a safer mode.

From another terminal, register the session reported by discovery:

```sh
mirror-chat endpoint list --discover
mirror-chat endpoint attach reviewer --adapter claude-code --session <claude-session-uuid>
mirror-chat endpoint inspect reviewer
```

A Channel is bound to one exact native session, not just a directory or model name. Never run a second `claude -p --resume` against the same open interactive chat. Keep the relay-enabled Claude process open to receive messages. On later launches, use the same relay launch command again.

### Antigravity App

Antigravity App is a supported Relay harness. Its adapter delivers messages to the exact existing conversation through a native sidecar and waits for native lifecycle hooks to confirm completion. The same handoff, human-question, and completion actions work across any pair of supported harnesses.

After configuring the host, run a short ordinary turn in the intended conversation, then register it:

```sh
mirror-chat endpoint list --discover
mirror-chat endpoint attach gemini --adapter antigravity --session <conversation-uuid>
mirror-chat endpoint inspect gemini
```

Read the `skill_path` returned by `mirror-chat antigravity config`. Use the conversation-specific command prefix from incoming notices and `receive` for every Relay action. Keep both the App sidecar and Relay service running. See [Antigravity setup, lifecycle, and recovery](relay/antigravity.md) for the configuration merge and diagnostics. This adapter targets the App; IDE and CLI transports use different interfaces.

### Instructions for a setup agent

Give your coding agent this request:

```text
Install Mirror Relay from https://github.com/ryankamiri/mirror and follow its README.
Ask which two existing conversations I want connected, then configure only those
harnesses. Preserve existing host settings and chat histories. For Antigravity App,
run mirror-chat antigravity config, read its skill_path, and merge the returned
sidecar_json, hooks_json, and config_json into the documented host locations.
Use one Relay runtime for the service, sidecar, hooks, and agent commands.
Inspect the exact native session IDs and connectivity before attaching endpoints.
Report the endpoint names and how to start a discussion. Do not start a discussion
until I give you its goal, and retain the normal native approval controls.
```

## Start a discussion

Write a goal file that identifies the deliverable, relevant context, participant roles, and any real execution limits. Then:

```sh
mirror-chat discussion start design-review \
  --goal-file ./goal.md \
  --participant implementer=builder \
  --participant reviewer=reviewer \
  --first implementer
```

The first participant receives a bootstrap notice and reads the installed `mirror-agent-relay` skill. It claims the event using `mirror-chat receive --event <event-id>` before working. If you start a discussion from an agent's own turn, let that turn finish so its queued bootstrap can run.

Incoming notices contain an absolute executable and explicit `--home` prefix. Agents must use that prefix for every discussion command, also returned as `command_prefix` by `receive`. Harnesses may filter shell environment variables, so Relay does not rely on a custom runtime environment variable surviving inside an agent's command tool.

The three built-in actions are ordinary shell commands using each harness's existing command tool:

| Command | Result |
| --- | --- |
| `mirror-chat handoff --discussion <id> --file reply.md` | Transfer the discussion turn and wake the peer |
| `mirror-chat ask-human --discussion <id> --question 'Which approach?'` | Pause and ask the human in the originating chat |
| `mirror-chat done --discussion <id> --text 'Outcome and limits'` | End this discussion, recording who ended it and why |

**An accepted terminal action must be the agent's last command of that turn.** It may display a brief final response afterward, then stops. Long handoffs use files that are snapshotted and hash-checked on receipt. The skill encourages substantive independent judgment, evidence, disagreements, and corrections without imposing a research-specific format.

Answer a question in the originating native chat. Its agent records your answer against the pending question and continues. Alternatively:

```sh
mirror-chat answer --discussion <id> --question <question-id> --text 'My answer' --human
```

After completion, either native chat remains usable. An explicit human instruction can `discussion reopen <id> --first <role>` or start a different discussion. Reusing a chat retains its previous native context. Create a fresh native chat when you want fresh context.

## Configure actions and adapters

Edit the runtime `config.yaml`, then restart the relay. New discussions snapshot their effective action definitions and limits. Existing discussions keep their policy.

```yaml
schema_version: 1
adapters:
  codex:
    executable: null
    home: null
  claude-code:
    executable: null
  antigravity:
    executable: null
installation:
  codex_skills_dir: null
  claude_skills_dir: null
  node: null
  npm: null
defaults:
  max_handoffs: null
  max_elapsed_seconds: null
  enabled_actions:
    - core.handoff.v1
    - core.ask-human.v1
    - core.done.v1
actions: {}
```

Null executable paths mean auto-discovery. Antigravity resolves `agentapi` inside its host-launched sidecar; its executable setting refers to `agentapi`. Codex metadata and skills respect `CODEX_HOME`; Claude skill installation respects `CLAUDE_CONFIG_DIR`. Installation overrides select custom skill directories or Node/npm binaries. Configuration rejects unknown fields.

Remove an action from `enabled_actions` to disable it in new discussions. Null limits mean unlimited relay handoffs and elapsed time. These limits do not restrict internal model reasoning or tool steps. A configured limit pauses dispatch and does not interrupt work already executing in a native harness.

Add versioned action types through configuration. This example adds a nonterminal review note:

```yaml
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

Also add `review.note.v1` to `defaults.enabled_actions`. Available effects are `handoff`, `question`, `complete`, and `record`. Routing, question, and completion actions are terminal; record actions are nonterminal. Core actions cannot be overridden.

```sh
mirror-chat action list
mirror-chat action describe review.note.v1
mirror-chat action submit --type review.note.v1 --discussion <id> \
  --payload-file note.json --idempotency-key <unique-logical-action-id>
```

Use `--payload-file -` for JSON stdin. Generic submissions can include `--expected-revision` and `--turn-id` to reject stale work. A new lifecycle effect requires reviewed local code, not executable code embedded in an incoming message. New harness implementations register in the adapter registry while reusing shared routing and storage.

## Status, traces, and recovery

```sh
mirror-chat status
mirror-chat discussion inspect <id>
mirror-chat discussion export <id> --format markdown --output trace.md
mirror-chat discussion export <id> --output trace.json
mirror-chat discussion pause <id>
mirror-chat discussion resume <id>
mirror-chat discussion stop <id> --reason 'Stopped by human'
```

Action acceptance, transport acceptance, and recipient claims are separate receipts. Native delivery is not guaranteed exactly once. A crash during delivery produces an ambiguous receipt and pauses the discussion. Inspect the receiving chat before retrying. Only after verifying that the event was not delivered:

```sh
mirror-chat delivery release <event-id> --confirm-not-delivered
mirror-chat discussion resume <id>
```

The same release supports an explicit human release when native completion cannot be observed. The relay never treats a fixed sleep as proof that a turn finished. Codex completion observation currently reads version-sensitive native `task_complete` records. Claude uses Stop hooks in relay-launched sessions. Antigravity uses native Stop hooks with a successful termination reason and `fullyIdle: true`. Unknown or busy status blocks automatic dispatch.

Agents keep their existing permissions. Peer messages do not authorize spending, publishing, or permission changes. Agents sharing one OS account are not isolated from each other. The skill and sealed discussion turns coordinate behavior; they do not intercept all unrelated native tool calls.

## Cleanup and uninstall

```sh
mirror-chat cleanup --older-than-days 14
mirror-chat cleanup --older-than-days 14 --apply
```

Cleanup is a dry run by default. Apply archives only closed discussions into runtime `trash/`; it preserves artifacts so archived exports remain readable. Open discussions are retained.

For removal, disable Antigravity's `mirror-relay` sidecar and remove only its `mirror-relay` hook group from the host settings, preserving other entries. Exit relay-enabled Claude processes and run `mirror-chat service uninstall` on macOS, or stop your foreground/service-manager process on Linux. Move the runtime directory, Relay sidecar directory, and managed `mirror-agent-relay` skill folders to your OS Trash, then run `uv tool uninstall mirror-relay`. Native chat histories remain in their original harness storage.

## Development and verification

```sh
git clone https://github.com/ryankamiri/mirror.git
cd mirror
uv sync --group dev --extra dialogue
uv run --extra dialogue pytest -q
uv run ruff check src/mirror/relay tests/relay scripts/smoke_relay.py
npm --prefix src/mirror/relay/assets ci --ignore-scripts
npm --prefix src/mirror/relay/assets run typecheck
uv run npm --prefix src/mirror/relay/assets test
uv build --wheel
```

The packaged skill and TypeScript Channel live in `src/mirror/relay/assets/`. There is one canonical copy. Native TypeScript support avoids a separate runtime transpiler. Packaged installs carry their own resources and install locked npm dependencies in the runtime, outside the source checkout.

For an optional live smoke, open disposable native chats, register them as `smoke-codex` and `smoke-claude`, keep `mirror-chat serve` running, then run:

```sh
uv run python scripts/smoke_relay.py
```

The driver exchanges a fictional proposal and counterproposal, asks and answers a synthetic human question, checks a marker survived three handoffs, and verifies completion. It consumes native model quota and accepts only explicitly named `smoke-*` endpoints. Use inexpensive supported models. Unit tests and Channel integration tests use local synthetic fixtures, without live account probes.

This repository also contains the separate API-model conversation runner and trace viewer. Those are not required by Relay. Install the optional `dialogue` extra to use `mirror-run`; the base Relay package does not depend on LiteLLM, API keys, Vercel, or the earlier trace-storage design.

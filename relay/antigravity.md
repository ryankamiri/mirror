# Antigravity App adapter

This adapter implements delivery through the documented [Antigravity App sidecar interface](https://antigravity.google/docs/sidecars/) and completion observation through [native lifecycle hooks](https://antigravity.google/docs/hooks/). Gemini Neon is selected in the native conversation. Relay does not call Gemini APIs, choose a model, create a second runner, or create a new conversation for each handoff.

Antigravity App is a supported Relay harness. Gemini Neon and other models are selected in the native App and use the same adapter. The adapter targets App conversations; Antigravity IDE, CLI, and ACP clients have different transports. There are no new Python dependencies.

## Host setup

Generate configuration for your installed Relay executable and runtime:

```sh
mirror-chat antigravity config
```

This prints configuration and `skill_path`, the absolute path to the packaged Relay skill. Have the native agent read that skill, including its protocol and harness references. The command does not edit host settings. Use the same `--home <runtime>` prefix everywhere if you use a custom runtime.

Merge the returned objects into the host configuration, preserving other entries:

| Returned object | Destination |
| --- | --- |
| `sidecar_json` | `~/.gemini/config/sidecars/mirror-relay/sidecar.json` |
| `hooks_json` | `~/.gemini/config/hooks.json` |
| `config_json` | `~/.gemini/config/config.json` |

The native hook format is a top-level map of named hook groups. It differs from Claude Code's hook settings. Enable only one copy of the `mirror-relay` hook group. A workspace `.agents/hooks.json` can be used instead of global hooks, subject to native workspace trust controls.

Antigravity must launch `mirror-chat antigravity sidecar` itself. The App supplies `agentapi` on the sidecar's PATH. Running that command in an ordinary terminal without the host's environment does not establish host connectivity. An explicit executable can be configured in Relay's `config.yaml` if needed:

```yaml
adapters:
  antigravity:
    executable: /absolute/path/to/agentapi
```

The executable setting refers to `agentapi`, not `agy`. `adapters.antigravity.home` is unused. The sidecar inherits its host environment and retains the host's authentication and approval behavior.

After enabling the configuration, reload Antigravity as required by its settings. Run a short ordinary turn in the intended existing conversation so hooks establish its identity and observe an idle stop. Then:

```sh
mirror-chat endpoint list --discover
mirror-chat endpoint attach gemini --adapter antigravity --session <conversation-uuid>
mirror-chat endpoint inspect gemini
```

The hooks record the exact conversation UUID, workspace, transcript path, and model name. Child-agent hooks with a different `rootConversationId` are ignored. Attach adopts the workspace reported by the native hook unless `--cwd` is explicitly supplied. A workspace mismatch blocks delivery. Conversations without a workspace are not supported.

The adapter can participate in the same two-person discussions as Codex and Claude Code. Keep `mirror-chat serve` or the user service running alongside the host sidecar. The two processes use the same private runtime. Existing Relay commands remain `handoff`, `ask-human`, and `done`.

The packaged `mirror-agent-relay` skill is shared by all supported harnesses. Read it at the returned `skill_path`, or install a copy through the App's native skill configuration. The hook supplies the conversation-specific command prefix, and incoming Relay notices describe how to claim and finish a turn.

## Lifecycle and delivery

- `SessionStart` and `PreInvocation` mark a conversation busy and establish its current turn.
- `Stop` releases a handoff only when `fullyIdle` is the boolean `true` and the termination reason is `NO_TOOL_CALL` or `TERMINAL_STEP_TYPE`, with no error. A stop with background work still active does not release the handoff.
- Errors, cancellation, limits, unknown stop reasons, and hook-driven termination do not count as successful completion. A waiting handoff pauses with the recorded reason. Hooks do not force the native agent to continue or override its stop decision.
- Completion records are scoped to the submitted native turn. Starting a later turn cannot erase the previous turn's failure or fabricate its completion.
- A sidecar restart requires a fresh native hook before delivery resumes. If it restarts while a handoff waits for completion, Relay pauses instead of guessing that the sender finished.
- A zero exit code from `agentapi send-message <conversation-id> <message>` records transport acceptance. It does not prove that the recipient executed or claimed the Relay event. `receive` remains the separate recipient claim.
- Nonzero exit codes and timeouts produce an uncertain receipt. The adapter does not assume that they mean nothing was delivered, and does not retry automatically. Receipts are persisted before invoking `agentapi`.

Relay notices and `receive.command_prefix` include `env MIRROR_CHAT_SESSION_ID=<uuid>` explicitly. Use that prefix for every Relay command, including answers to pending human questions. No custom environment variable needs to survive inside the agent's command tool between calls. If the agent ignores its final-command instruction, hooks do not universally prevent further native tool use.

If delivery is uncertain, inspect the actual native chat. Only after confirming that the event was not delivered, an operator can use the existing recovery commands:

```sh
mirror-chat delivery release <event-uuid> --confirm-not-delivered
mirror-chat discussion resume <discussion>
```

Explicit release clears the sidecar's cached delivery receipt and its matching queued marker. It does not reset a conversation that hooks currently report as busy. Earlier receipt evidence remains in the discussion event log.

## Runtime and validation

The socket and lock live in `<runtime>/antigravity/`. Conversation state, turn observations, and delivery receipts live in the existing private SQLite store. There are no HTTP listeners, additional hosted services, or native transcript rewrites. A lock permits one sidecar per runtime. Runtime paths must fit the platform's Unix socket pathname limit.

```sh
uv run pytest tests/relay/test_antigravity.py -v
```

The process smoke starts the actual sidecar CLI with a synthetic `agentapi`, sends messages through its Unix socket, exchanges two handoffs between fixed fictional conversations, pauses for a human answer, and completes the goal. It also exercises the real `receive` CLI with the session prefix. Its JSON trace is written to pytest's temporary artifacts as `synthetic-neon-debate-trace.json`. Validation so far covers these local contracts and process tests. A live Antigravity App smoke has not been run because the App is not installed in the development environment.

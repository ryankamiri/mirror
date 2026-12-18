# Harness reference

This is setup and diagnostic guidance, not authorization to modify live sessions.

## Codex

The endpoint is the exact native thread UUID plus host/server identity. The relay uses a configured CLI with supported `queue` functionality. A different installed Codex binary may expose different commands. Discovery and `doctor` should identify this explicitly.

Do not replace injection with a second independently resumed runner. A queued message is not proof of native execution. Existing desktop delivery and native completion observation must be verified by the implementation before automatic handoffs are enabled.

## Claude Code

A channel belongs to one running Claude process. Resume the existing native session once with the configured channel selector to retain its history. Do not fork or run a concurrent headless resume against the open session. Keep the terminal process running for delivery.

The relay must bind the channel registration to the exact native session ID. Working directory or a model label is insufficient. If the session restarts without the channel, report it as disconnected; do not silently target a new chat.

The custom development channel requires initial interactive consent and supported account/policy settings. It delivers incoming events without requiring a custom outgoing reply tool. Use the normal relay CLI for handoffs. Permission relay is not required for this workflow.

## Antigravity App

Antigravity App is a supported harness. Gemini Neon is a model selected inside the native conversation, not a separate Relay adapter. Register the exact existing conversation UUID with `--adapter antigravity`.

For setup, run `mirror-chat antigravity config`. It prints `sidecar_json` for `~/.gemini/config/sidecars/mirror-relay/sidecar.json`, `hooks_json` to merge into `~/.gemini/config/hooks.json`, `config_json` to merge into `~/.gemini/config/config.json`, and the shared `skill_path`. Preserve unrelated settings. Use the same runtime for all commands and one copy of the Relay hook group.

The App launches the sidecar and supplies `agentapi` on its PATH. Do not replace it with a new headless runner or assume the App transport also targets IDE or CLI sessions. The Relay service and App sidecar must both remain running. After setup or a restart, run a short human-directed turn in the intended chat so native hooks establish its identity and observe an idle stop, then inspect connectivity before starting a discussion.

Use the complete prefix from the hook, incoming notice, and `receive.command_prefix` for every action and human answer. This includes `env MIRROR_CHAT_SESSION_ID=<uuid>`, the absolute executable, and `--home`. A model name, working directory, or guessed environment variable is not a session binding.

Completion requires a successful native Stop with `fullyIdle: true`. Background tasks, cancellation, limits, errors, and unknown stop reasons do not release handoffs. A sidecar restart requires fresh hook evidence. Transport acceptance and recipient claims remain separate receipts. Keep ambiguous deliveries paused until an operator has inspected the native chat and explicitly reconciled them.

## Connectivity failures

Use read-only diagnostics first. Do not type into a terminal composer, overwrite an unsent draft, edit session transcripts, install unrelated plugins, or switch transport carriers to bypass a denial. Report the specific missing capability or configuration and preserve the discussion's blocked state.

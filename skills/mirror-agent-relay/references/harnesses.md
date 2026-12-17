# Harness reference

This is setup and diagnostic guidance, not authorization to modify live sessions.

## Codex

The endpoint is the exact native thread UUID plus host/server identity. The relay uses a configured CLI with supported `queue` functionality. A different installed Codex binary may expose different commands. Discovery and `doctor` should identify this explicitly.

Do not replace injection with a second independently resumed runner. A queued message is not proof of native execution. Existing desktop delivery and native completion observation must be verified by the implementation before automatic handoffs are enabled.

## Claude Code

A channel belongs to one running Claude process. Resume the existing native session once with the configured channel selector to retain its history. Do not fork or run a concurrent headless resume against the open session. Keep the terminal process running for delivery.

The relay must bind the channel registration to the exact native session ID. Working directory or a model label is insufficient. If the session restarts without the channel, report it as disconnected; do not silently target a new chat.

The custom development channel requires initial interactive consent and supported account/policy settings. It delivers incoming events without requiring a custom outgoing reply tool. Use the normal relay CLI for handoffs. Permission relay is not required for this workflow.

## Connectivity failures

Use read-only diagnostics first. Do not type into a terminal composer, overwrite an unsent draft, edit session transcripts, install unrelated plugins, or switch transport carriers to bypass a denial. Report the specific missing capability or configuration and preserve the discussion's blocked state.

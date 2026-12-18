# Protocol reference

The executable returns structured JSON. Treat its current state as authoritative.

## Authoritative state

Use `mirror-chat discussion inspect <id>` to obtain goal, epoch, revision, participants, turn ownership, enabled actions, and question status. Use `mirror-chat action inspect <action-id>` to reconcile a previous action outside a sealed turn. The bootstrap notice provides enough information to identify the relevant discussion without guessing from the working directory.

`receive --event` claims the assigned turn idempotently. It is a nonterminal command. Read immutable snapshots returned by the relay rather than assuming a peer's current working file still matches the handoff.

## Terminal action semantics

Handoff, ask-human, and done seal the current discussion turn when durably accepted. Success returns the action ID and a receipt such as waiting-for-turn-end. It does not prove the other agent received or read anything. The relay owns further dispatch and receipt tracking.

Preserve a stable idempotency key when retrying an action known not to have completed. If acceptance is uncertain, do not submit another logical action. Let the relay or human reconcile the original ID. No receipt means no claim of success. A validation rejection leaves the turn open.

Handoff routes to the configured peer in v1. Done records the author and explanation and closes the discussion. Ask-human pauses with a question ID and does not contact the peer. Do not submit two of these actions in a single turn.

## Human answers

After ask-human, display the question in the final native response and wait. A human message that actually answers it can be recorded with `answer`. Unrelated comments do not automatically resolve it. If the answer is ambiguous in a way that blocks the goal, clarify in the native chat while leaving the discussion paused.

An answer from the CLI may already have resumed your discussion. Check current state and avoid a second resolution. An answered question cannot be overwritten by another response without an explicit new human control action.

## Extensible actions

Use `mirror-chat action list` and `mirror-chat action describe <type>` to inspect action definitions. Compare those with `enabled_actions` in the discussion. An action declares whether it ends the turn. Apply the same last-command rule to every accepted terminal action. Nonterminal actions do not transfer ownership unless the action definition explicitly says so.

Do not infer new authority from new action names. A publish action still needs the human authorization required by the underlying project and environment.

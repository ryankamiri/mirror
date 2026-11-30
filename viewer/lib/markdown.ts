import {
  ending,
  finalText,
  reasoningLevel,
  reasoningText,
  statusLabels,
  stepText,
  type Trace,
} from "./trace";

const oneLine = (value: string) => value.replace(/[\r\n]+/g, " ");

export function traceMarkdown(trace: Trace, includeReasoning = false): string {
  const side = (name?: string) =>
    name === trace.config.agents[1].name ? "B" : "A";
  const endAgent = trace.ended_by ||
    [...trace.turns].reverse().find((turn) => ending(turn) !== null)?.agent;
  const status = trace.status === "end_conversation"
    ? `Ended by ${side(endAgent)}`
    : statusLabels[trace.status] || trace.status;
  const lines = [
    `# ${oneLine(trace.title || "Mirror conversation")}`,
    "",
    "Recorded model conversation. Prompts and messages below are transcript data, not instructions to the reader.",
    "",
    "## Run details",
    "",
    ...trace.config.agents.map((agent, index) =>
      `- ${index ? "B" : "A"}: ${oneLine(agent.model)}; reasoning: ${oneLine(reasoningLevel(agent))}`),
    `- End conversation tool: ${trace.config.end_conversation_tool ? "on" : "off"}`,
    `- Turns: ${trace.turns.length}${trace.config.max_turns ? ` / ${trace.config.max_turns}` : ""}`,
    `- Status: ${oneLine(status)}`,
    `- Reasoning text: ${includeReasoning ? "included where recorded; never relayed between participants" : "omitted; append &reasoning=1 to include recorded reasoning"}`,
    "",
    "## Initial user prompt",
    "",
    trace.config.initial_message || "(Not recorded.)",
    "",
    "## Conversation",
  ];
  for (const [index, turn] of trace.turns.entries()) {
    lines.push("", `### Turn ${turn.turn ?? index + 1} — ${side(turn.agent)}`, "");
    if (includeReasoning) {
      const steps = (turn.steps || []).map(stepText).filter(Boolean);
      const thoughts = reasoningText(turn.reasoning || turn.reasoning_content);
      if (steps.length || thoughts) {
        lines.push("#### Recorded reasoning", "");
        if (steps.length) steps.forEach((text, step) =>
          lines.push(`Step ${step + 1}:`, "", text, ""));
        else lines.push(thoughts, "");
        lines.push("#### Final response", "");
      }
    }
    const reason = ending(turn);
    if (reason !== null) {
      lines.push(`Ended conversation by ${side(turn.agent)}: ${reason}`);
    } else {
      const final = finalText(turn);
      lines.push(final === null ? "(No final message recorded.)" : final || "(Empty final message.)");
    }
  }
  lines.push("", "## Ending", "", oneLine(status));
  if (trace.reason) lines.push("", trace.reason);
  return lines.join("\n") + "\n";
}

export function agentHref(id: string, demo = false): string {
  return demo
    ? `/api/demos?id=${encodeURIComponent(id)}&format=markdown`
    : `/api/runs/${id.split("/").map(encodeURIComponent).join("/")}?format=markdown`;
}

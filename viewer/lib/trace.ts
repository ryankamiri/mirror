export type Agent = {
  name: string;
  model: string;
  model_kwargs?: Record<string, unknown>;
};
export type ToolCall = {
  id?: string;
  type?: string;
  function: { name: string; arguments: string };
};
export type Step = {
  content?: string | null;
  reasoning?: unknown;
  reasoning_content?: unknown;
  elapsed_seconds?: number;
  tool_calls?: ToolCall[];
  finish_reason?: string;
  usage?: unknown;
  response_id?: string;
  provider_details?: Record<string, unknown>;
};
export type Turn = Step & {
  turn?: number;
  agent?: string;
  model?: string;
  status?: string;
  steps?: Step[];
};
export type Trace = {
  id?: string;
  title?: string;
  schema_version?: number;
  status: string;
  started_at?: string;
  finished_at?: string;
  api_calls?: number;
  ended_by?: string;
  reason?: string;
  error?: { type?: string; message?: string };
  config: {
    agents: [Agent, Agent];
    initial_message?: string;
    max_turns?: number;
    end_conversation_tool?: boolean;
  };
  turns: Turn[];
};
export type Summary = {
  id: string;
  title: string;
  status: string;
  turns: number;
  agents: Agent[];
  started_at?: string;
};

export function validateTrace(value: unknown): Trace {
  const trace = value as Trace;
  if (
    !trace ||
    typeof trace !== "object" ||
    !Array.isArray(trace.turns) ||
    !Array.isArray(trace.config?.agents) ||
    trace.config.agents.length !== 2 ||
    !trace.config.agents.every(
      (a) => a && typeof a.name === "string" && typeof a.model === "string",
    ) ||
    !trace.turns.every((t) => t && typeof t === "object")
  )
    throw new Error("Unsupported trace format");
  return trace;
}
export function summary(id: string, trace: Trace): Summary {
  return {
    id,
    title: trace.title || id.replace(/\.json$/, ""),
    status: trace.status,
    turns: trace.turns.length,
    agents: trace.config.agents,
    started_at: trace.started_at,
  };
}
export function reasoningText(value: unknown): string {
  if (typeof value === "string") return value;
  if (Array.isArray(value))
    return value
      .map((block) =>
        typeof block?.text === "string"
          ? block.text
          : typeof block?.thinking === "string"
            ? block.thinking
            : "",
      )
      .filter(Boolean)
      .join("\n\n");
  return "";
}
export function stepText(step: Step): string {
  return [reasoningText(step.reasoning || step.reasoning_content), step.content]
    .filter(Boolean)
    .join("\n\n");
}
export function ending(turn: Turn): string | null {
  const call = turn.tool_calls?.find(
    (c) => c.function?.name === "end_conversation",
  );
  if (!call) return null;
  try {
    const reason = JSON.parse(call.function.arguments).reason;
    return typeof reason === "string" && reason
      ? reason
      : "No reason recorded.";
  } catch {
    return "No reason recorded.";
  }
}
export function finalText(turn: Turn): string | null {
  if (turn.content != null) return turn.content;
  const call = turn.tool_calls?.find((c) => c.function?.name === "final");
  try {
    const message = call && JSON.parse(call.function.arguments).message;
    return typeof message === "string" ? message : null;
  } catch {
    return null;
  }
}
export function reasoningLevel(agent: Agent): string {
  const params = agent.model_kwargs || {};
  const thinking = params.thinking as
    { type?: string; budget_tokens?: number } | undefined;
  const effort = params.reasoning_effort;
  if (effort != null)
    return typeof effort === "object"
      ? String((effort as { effort?: string }).effort ?? "Provider default")
      : String(effort);
  if (thinking?.budget_tokens) return `${thinking.budget_tokens} token budget`;
  return thinking?.type || "Provider default";
}
export const statusLabels: Record<string, string> = {
  end_conversation: "Ended by model",
  max_turns: "Turn limit reached",
  error: "Run failed",
  interrupted: "Interrupted",
  running: "Running",
  pending: "Pending",
};
export function runHref(id: string, demo = false) {
  return `/${demo ? "demos" : "runs"}/${id.split("/").map(encodeURIComponent).join("/")}`;
}

// Upload only viewer data, excluding environment configuration and full request histories.
export function sharedTrace(input: unknown): Trace {
  const trace = validateTrace(input);
  const cleanStep = (step: Step): Step => ({
    content: step.content,
    reasoning: step.reasoning,
    reasoning_content: step.reasoning_content,
    elapsed_seconds: step.elapsed_seconds,
    tool_calls: step.tool_calls,
    finish_reason: step.finish_reason,
    usage: step.usage,
    provider_details: step.provider_details,
  });
  const cleanAgent = (a: Agent): Agent => ({
    name: a.name,
    model: a.model,
    model_kwargs: {
      reasoning_effort: a.model_kwargs?.reasoning_effort,
      thinking: a.model_kwargs?.thinking,
    },
  });
  return {
    schema_version: trace.schema_version,
    title: trace.title,
    status: trace.status,
    started_at: trace.started_at,
    finished_at: trace.finished_at,
    api_calls: trace.api_calls,
    ended_by: trace.ended_by,
    reason: trace.reason,
    config: {
      initial_message: trace.config.initial_message,
      max_turns: trace.config.max_turns,
      end_conversation_tool: trace.config.end_conversation_tool,
      agents: [
        cleanAgent(trace.config.agents[0]),
        cleanAgent(trace.config.agents[1]),
      ],
    },
    turns: trace.turns.map((t) => ({
      ...cleanStep(t),
      turn: t.turn,
      agent: t.agent,
      model: t.model,
      status: t.status,
      steps: t.steps?.map(cleanStep),
    })),
  };
}

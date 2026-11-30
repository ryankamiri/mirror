import { describe, it, expect } from "vitest";
import { traceMarkdown, agentHref } from "../lib/markdown";
import { validateTrace } from "../lib/trace";
import demos from "../data/demos.json";

describe("agent-readable Markdown", () => {
  it("exports the initial prompt, models, final replies and exact termination", () => {
    const trace = validateTrace(demos[0]);
    const text = traceMarkdown(trace);
    expect(text).toContain(trace.config.initial_message);
    expect(text).toContain(trace.config.agents[0].model);
    expect(text).toContain("reasoning: high");
    expect(text).toContain("End conversation tool: on");
    expect(text).toContain("Turns: 4 / 30");
    expect(text).toContain("### Turn 4 — B");
    expect(text).toContain("Ended conversation by B:");
    expect(text).toContain("## Ending\n\nEnded by B");
    expect(text).not.toContain("#### Recorded reasoning");
    expect(text).not.toContain("Loading trace");
  });
  it("includes optional reasoning without exporting histories or credential configuration", () => {
    const input = structuredClone(demos[0]) as any;
    input.histories = { a: [{ content: "secret history" }] };
    input.config.agents[0].api_key_env = "SECRET_KEY";
    input.config.agents[0].model_kwargs.api_key = "secret credential";
    input.error = { message: "secret error" };
    const text = traceMarkdown(validateTrace(input), true);
    expect(text).toContain("#### Recorded reasoning");
    expect(text).toContain("Step 1:");
    expect(text).not.toContain("secret");
    expect(text).not.toContain("SECRET_KEY");
  });
  it("decodes final tool messages and distinguishes empty replies and turn limits", () => {
    const input = structuredClone(demos[1]) as any;
    input.turns = [
      { agent: input.config.agents[0].name, tool_calls: [{ function: { name: "final", arguments: '{"message":"Only in tool arguments"}' } }] },
      { agent: input.config.agents[1].name, content: "" },
    ];
    const text = traceMarkdown(validateTrace(input));
    expect(text).toContain("Only in tool arguments");
    expect(text).toContain("(Empty final message.)");
    expect(text).toContain("## Ending\n\nTurn limit reached");
    expect(text).toContain("End conversation tool: off");
  });
  it("builds encoded agent links for local paths and demos", () => {
    expect(agentHref("nested/a b.json")).toBe("/api/runs/nested/a%20b.json?format=markdown");
    expect(agentHref("demo-ended", true)).toBe("/api/demos?id=demo-ended&format=markdown");
  });
});

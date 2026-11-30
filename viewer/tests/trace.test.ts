import { describe, it, expect } from "vitest";
import {
  sharedTrace,
  runHref,
  ending,
  finalText,
  reasoningText,
} from "../lib/trace";
import demos from "../data/demos.json";

describe("trace protocol and sharing", () => {
  it("preserves final messages and ending reasons", () => {
    expect(
      finalText({
        tool_calls: [
          {
            function: { name: "final", arguments: '{"message":" exact \\n"}' },
          },
        ],
      }),
    ).toBe(" exact \n");
    expect(
      ending({
        tool_calls: [
          {
            function: {
              name: "end_conversation",
              arguments: '{"reason":"done"}',
            },
          },
        ],
      }),
    ).toBe("done");
  });
  it("builds encoded real routes for nested local paths", () => {
    expect(runHref("nested/a b.json")).toBe("/runs/nested/a%20b.json");
    expect(runHref("demo-ended", true)).toBe("/demos/demo-ended");
  });
  it("exports viewer data without credentials or request histories", () => {
    const input = structuredClone(demos[0]) as any;
    input.histories = { a: [{ content: "private request history" }] };
    input.config.agents[0].api_key_env = "SECRET_ENV_NAME";
    input.config.agents[0].model_kwargs.api_key = "secret-key";
    input.config.agents[0].model_kwargs.api_base = "https://secret-host";
    const output = sharedTrace(input),
      text = JSON.stringify(output);
    expect(text).not.toContain("secret-key");
    expect(text).not.toContain("secret-host");
    expect(text).not.toContain("SECRET_ENV_NAME");
    expect(text).not.toContain("histories");
    expect(output.turns[0].reasoning).toBe(input.turns[0].reasoning);
    expect(output.config.agents[0].model_kwargs?.reasoning_effort).toBe("high");
  });
  it("reads provider text blocks without inventing reasoning", () => {
    expect(reasoningText([{ text: "one" }, { thinking: "two" }])).toBe(
      "one\n\ntwo",
    );
    expect(reasoningText(null)).toBe("");
  });
});

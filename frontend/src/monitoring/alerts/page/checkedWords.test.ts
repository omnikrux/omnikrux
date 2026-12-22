import { describe, expect, it } from "vitest";
import { checkedWords } from "./RuleDetails";
import type { RuleOut } from "../api";

const rule = (over: Partial<RuleOut>) =>
  ({ engine: "tool", paused: false, state: "ok", targets: [{ leaving: false, last_eval_at: null }], ...over }) as unknown as RuleOut;

describe("checkedWords (ops-R8)", () => {
  it("a rule the tool checks, with a state, says its own tool checked it", () => {
    expect(checkedWords(rule({}))).toBe("Checked by its own tool");
  });
  it("a paused or waiting one, or one OmniKrux checks, still says Not checked yet", () => {
    expect(checkedWords(rule({ paused: true }))).toBe("Not checked yet");
    expect(checkedWords(rule({ state: "waiting" }))).toBe("Not checked yet");
    expect(checkedWords(rule({ engine: "omnikrux" }))).toBe("Not checked yet");
  });
});

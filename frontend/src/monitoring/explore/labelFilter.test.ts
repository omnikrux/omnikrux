import { describe, expect, it } from "vitest";
import { withLabel } from "./labelFilter";

describe("withLabel", () => {
  it("puts a stream label into the selector", () => {
    expect(withLabel('{namespace="demo"}', "pod", "web-1", "only", true)).toBe('{namespace="demo", pod="web-1"}');
  });
  it("puts another label behind the selector when there is no pipe yet", () => {
    expect(withLabel('{namespace="demo"}', "detected_level", "error", "only", false)).toBe('{namespace="demo"} | detected_level="error"');
  });
  it("adds to a pipe that is already there", () => {
    expect(withLabel('{namespace="demo"} |= "boom" | json', "detected_level", "warn", "not", false))
      .toBe('{namespace="demo"} |= "boom" | json | detected_level!="warn"');
  });
  it("replaces a matcher for the same label, in the selector and behind it", () => {
    expect(withLabel('{namespace="demo", pod="a"}', "pod", "b", "only", true)).toBe('{namespace="demo", pod="b"}');
    expect(withLabel('{namespace="demo"} | level="x" |= "y"', "level", "z", "only", false)).toBe('{namespace="demo"} |= "y" | level="z"');
  });
  it("escapes quotes and backslashes in the value", () => {
    expect(withLabel('{a="b"}', "c", 'say "hi" \\ now', "only", false)).toBe('{a="b"} | c="say \\"hi\\" \\\\ now"');
  });
  it("does not trip on braces or commas inside quoted values", () => {
    expect(withLabel('{a="x}, y", b="1"}', "b", "2", "only", true)).toBe('{a="x}, y", b="2"}');
  });
  it("sends a lone not behind the selector, and refuses what it cannot write", () => {
    expect(withLabel('{pod="a"}', "pod", "a", "not", true)).toBeNull();
    expect(withLabel("", "pod", "a", "only", true)).toBe('{pod="a"}');
    expect(withLabel('{a="b"}', "bad key", "x", "only", true)).toBeNull();
    expect(withLabel("rate(x[5m])", "pod", "a", "only", false)).toBeNull();
  });
});

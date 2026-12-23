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
  it("not keeps != and regex matchers of the label, and does not add a matcher twice", () => {
    expect(withLabel('{ns="x", pod!="a"}', "pod", "b", "not", true)).toBe('{ns="x", pod!="a", pod!="b"}');
    expect(withLabel('{ns="x", pod=~"web-.*"}', "pod", "web-1", "not", true)).toBe('{ns="x", pod=~"web-.*", pod!="web-1"}');
    expect(withLabel('{ns="x", pod!="a"}', "pod", "a", "not", true)).toBe('{ns="x", pod!="a"}');
    expect(withLabel('{ns="x"} | level!="a"', "level", "a", "not", false)).toBe('{ns="x"} | level!="a"');
    // only replaces every matcher of the label
    expect(withLabel('{ns="x", pod=~"web-.*", pod!="a"}', "pod", "web-1", "only", true)).toBe('{ns="x", pod="web-1"}');
  });
  it("cuts an earlier filter only when it is a whole stage", () => {
    expect(withLabel('{a="b"} | level="x" or level="y"', "level", "z", "only", false)).toBe('{a="b"} | level="x" or level="y" | level="z"');
    expect(withLabel('{a="b"} | level="x", foo="y"', "level", "z", "only", false)).toBe('{a="b"} | level="x", foo="y" | level="z"');
    expect(withLabel('{a="b"} |= "| level=\\"x\\"" | level="x"', "level", "z", "only", false)).toBe('{a="b"} |= "| level=\\"x\\"" | level="z"');
  });
  it("a label that already stands in the selector is a stream label, even when label names have not loaded", () => {
    expect(withLabel('{namespace="demo"}', "namespace", "other", "only", false)).toBe('{namespace="other"}');
    expect(withLabel('{namespace="demo", pod="a"}', "namespace", "demo", "not", false)).toBe('{pod="a", namespace!="demo"}');
  });
  it("a matcher that is already exactly this one leaves the query as it was, in its order", () => {
    expect(withLabel('{namespace="demo"}', "namespace", "demo", "only", true)).toBe('{namespace="demo"}');
    expect(withLabel('{namespace="demo", pod="a"}', "namespace", "demo", "only", true)).toBe('{namespace="demo", pod="a"}');
    expect(withLabel('{a="b"} | level="x" |= "y"', "level", "x", "only", false)).toBe('{a="b"} | level="x" |= "y"');
    expect(withLabel('{a="b", pod!="p"} | json', "pod", "p", "not", true)).toBe('{a="b", pod!="p"} | json');
    // a second matcher of the label is not "already exactly this"
    expect(withLabel('{a="b", pod=~"w.*"}', "pod", "w1", "only", true)).toBe('{a="b", pod="w1"}');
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

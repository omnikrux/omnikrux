import { describe, expect, it } from "vitest";
import { paneKey } from "./keys";

const e = (key: string, mods: Partial<{ ctrlKey: boolean; shiftKey: boolean; altKey: boolean; metaKey: boolean }> = {}, code = key) => ({ key, code, ctrlKey: false, shiftKey: false, altKey: false, metaKey: false, ...mods });

describe("the pane keys", () => {
  it("reads each key once", () => {
    expect(paneKey(e("ArrowLeft", { ctrlKey: true, shiftKey: true }))).toEqual({ k: "split", side: "left" });
    expect(paneKey(e("ArrowDown", { altKey: true }))).toEqual({ k: "go", side: "down" });
    expect(paneKey(e("ArrowUp", { altKey: true, shiftKey: true }))).toEqual({ k: "size", side: "up" });
    expect(paneKey(e("X", { ctrlKey: true, shiftKey: true }, "KeyX"))).toEqual({ k: "zoom" });
    expect(paneKey(e("O", { ctrlKey: true, shiftKey: true }, "KeyO"))).toEqual({ k: "window" });
    expect(paneKey(e("K", { ctrlKey: true, shiftKey: true }, "KeyK"))).toEqual({ k: "close" });
  });
  it("leaves every other key to the program, and the old pane keys are gone", () => {
    expect(paneKey(e("ArrowLeft"))).toBeNull();
    expect(paneKey(e("ArrowLeft", { ctrlKey: true }))).toBeNull();
    expect(paneKey(e("ArrowLeft", { ctrlKey: true, altKey: true }))).toBeNull();
    expect(paneKey(e("\\", { ctrlKey: true, shiftKey: true }, "Backslash"))).toBeNull();
    expect(paneKey(e("Enter", { ctrlKey: true, shiftKey: true }))).toBeNull();
    expect(paneKey(e("`", { ctrlKey: true, shiftKey: true }, "Backquote"))).toBeNull();
    expect(paneKey(e("k", { ctrlKey: true }, "KeyK"))).toBeNull();
    expect(paneKey(e("ArrowLeft", { ctrlKey: true, shiftKey: true, metaKey: true }))).toBeNull();
  });
});

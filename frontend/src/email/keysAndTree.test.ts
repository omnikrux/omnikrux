import { describe, expect, it } from "vitest";
import { plainKey } from "./keys";
import { folderTree } from "./FolderPane";
import type { MailFolder } from "./api";

const f = (folder_id: string, name: string, parent: string | null = null, role = "other"): MailFolder => ({ folder_id, name, role, parent, unread: 0 });
const key = (init: KeyboardEventInit, target?: HTMLElement) => {
  const e = new KeyboardEvent("keydown", { key: "j", bubbles: true, ...init });
  Object.defineProperty(e, "target", { value: target ?? document.body });
  return plainKey(e);
};

describe("plainKey", () => {
  it("accepts a bare key on the page", () => expect(key({})).toBe(true));
  it("ignores Ctrl, Alt and Cmd", () => {
    expect(key({ ctrlKey: true })).toBe(false);
    expect(key({ altKey: true })).toBe(false);
    expect(key({ metaKey: true })).toBe(false);
  });
  it("ignores typing in a field", () => expect(key({}, document.createElement("input"))).toBe(false));
  it("ignores keys while a dialog is open", () => {
    const d = document.createElement("div"); d.setAttribute("aria-modal", "true"); document.body.append(d);
    expect(key({})).toBe(false);
    d.remove();
  });
});

describe("folderTree", () => {
  it("puts each folder under its parent with its depth, skipping system folders", () => {
    const t = folderTree([f("i", "Inbox", null, "inbox"), f("b", "B"), f("a", "A"), f("a2", "Sub", "a"), f("x", "Lost", "gone")]);
    expect(t.map(({ f: x, depth }) => `${depth}${x.name}`)).toEqual(["0A", "1Sub", "0B", "0Lost"]);
  });
});

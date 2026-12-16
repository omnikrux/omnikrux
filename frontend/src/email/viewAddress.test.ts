import { describe, expect, it } from "vitest";
import { account } from "./test/fakeEmailApi";
import { hashView, viewHash } from "./viewAddress";

const acc = account({ folders: [{ folder_id: "f-1", name: "Projects/Alpha", role: "other", parent: null, unread: 0 }] });

describe("viewAddress", () => {
  it("writes and reads the plain views", () => {
    expect(viewHash({ kind: "flagged" }, [acc])).toBe("#/email/flagged");
    expect(hashView("#/email/flagged").view).toEqual({ kind: "flagged" });
    expect(hashView("#/email").view).toEqual({ kind: "inbox" });
  });
  it("a folder is written with its id, encoded, and read back by id or by name", () => {
    const h = viewHash({ kind: "folder", account: acc.id, folder: "f-1" }, [acc]);
    expect(h).toBe("#/email/folder/f-1");
    expect(hashView(h, [acc])).toEqual({ view: { kind: "folder", account: acc.id, folder: "f-1" }, missing: false, open: null });
    expect(hashView(`#/email/folder/${encodeURIComponent("projects/alpha")}`, [acc]).view).toEqual({ kind: "folder", account: acc.id, folder: "f-1" });
  });
  it("the open mail is part of the address", () => {
    const h = viewHash({ kind: "inbox" }, [acc], "acc_1|t 1&x");
    expect(hashView(h, [acc])).toEqual({ view: { kind: "inbox" }, missing: false, open: "acc_1|t 1&x" });
  });
  it("an unknown folder falls back to All inboxes and says so", () => {
    expect(hashView("#/email/folder/nope", [acc])).toEqual({ view: { kind: "inbox" }, missing: true, open: null });
    expect(hashView("#/email/folder/%E0%A4%A", [acc]).missing).toBe(true);
  });
});

describe("viewAddress, ids across accounts", () => {
  it("an exact folder id in a later account wins over a name match in an earlier one", () => {
    const first = account({ id: "a1", folders: [{ folder_id: "x-1", name: "f-2", role: "other", parent: null, unread: 0 }] });
    const second = account({ id: "a2", folders: [{ folder_id: "f-2", name: "Other", role: "other", parent: null, unread: 0 }] });
    expect(hashView("#/email/folder/f-2", [first, second]).view).toEqual({ kind: "folder", account: "a2", folder: "f-2" });
  });
});

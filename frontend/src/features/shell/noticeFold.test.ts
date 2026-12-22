import { expect, it } from "vitest";
import { folded } from "./useNotices";
import type { Notice } from "../settings/api/hubAccounts";

const n = (id: number, over: Partial<Notice> = {}): Notice => ({ id, app: "secops", title: "Falco rule fired", link: "/#/secops", read: true, ...over } as Notice);

it("folds repeats into the newest with a count, and stays unread if any repeat is", () => {
  const out = folded([n(3), n(2, { read: false }), n(1, { title: "Other" })]);
  expect(out.map((o) => [o.n.id, o.count])).toEqual([[3, 2], [1, 1]]);
  expect(out[0].n.read).toBe(false);
});

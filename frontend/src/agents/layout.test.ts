import { describe, expect, it } from "vitest";
import { close, empty, fresh, MAX_PANES, next, panesOf, setRatio, show, split } from "./layout";

describe("the panes", () => {
  it("splits to at most four panes, and the new pane is the current one", () => {
    let l = fresh();
    for (let i = 0; i < 6; i++) l = split(l, l.cur, i % 2 ? "row" : "col");
    expect(panesOf(l.root)).toHaveLength(MAX_PANES);
    expect(l.cur).toBe(panesOf(l.root).at(-1)!.id);
  });
  it("keeps a session in one pane: showing it again goes to its pane", () => {
    let l = fresh(); const first = l.cur; l = split(l, first, "row"); const second = l.cur;
    l = show(l, "s1");
    expect(panesOf(l.root).find((p) => p.id === second)!.s).toBe("s1");
    l = show({ ...l, cur: first }, "s1");
    expect(l.cur).toBe(second);
    expect(panesOf(l.root).filter((p) => p.s === "s1")).toHaveLength(1);
  });
  it("closing a pane gives its room to the sibling, and the last pane stays", () => {
    let l = fresh(); const first = l.cur; l = split(l, first, "col");
    l = close(l, l.cur);
    expect(panesOf(l.root).map((p) => p.id)).toEqual([first]);
    expect(close(l, first)).toBe(l);
  });
  it("leaving a session empties its pane; the divider ratio and the next pane stay in range", () => {
    let l = show(split(fresh(), fresh().cur, "row"), "s1");
    l = empty(l, "s1");
    expect(panesOf(l.root).every((p) => p.s === null)).toBe(true);
    const root = fresh(); const two = split(root, root.cur, "row");
    expect(setRatio(two, (two.root as { id: string }).id, 5).root).toMatchObject({ r: 0.85 });
    expect(next(two).cur).not.toBe(two.cur);
  });
});

import { describe, expect, it } from "vitest";
import { close, drop, empty, fresh, go, put, resize, MAX_PANES, panesOf, setRatio, show, split, toggleZoom, type Layout } from "./layout";

describe("the panes", () => {
  it("splits to at most four panes, and the new pane is the current one", () => {
    let l = fresh();
    for (let i = 0; i < 6; i++) l = split(l, l.cur, i % 2 ? "right" : "down");
    expect(panesOf(l.root)).toHaveLength(MAX_PANES);
    expect(l.cur).toBe(panesOf(l.root).at(-1)!.id);
  });
  it("keeps a session in one pane: showing it again goes to its pane", () => {
    let l = fresh(); const first = l.cur; l = split(l, first, "right"); const second = l.cur;
    l = show(l, "s1");
    expect(panesOf(l.root).find((p) => p.id === second)!.s).toBe("s1");
    l = show({ ...l, cur: first }, "s1");
    expect(l.cur).toBe(second);
    expect(panesOf(l.root).filter((p) => p.s === "s1")).toHaveLength(1);
  });
  it("closing a pane gives its room to the sibling, and the last pane stays", () => {
    let l = fresh(); const first = l.cur; l = split(l, first, "down");
    l = close(l, l.cur);
    expect(panesOf(l.root).map((p) => p.id)).toEqual([first]);
    expect(close(l, first)).toBe(l);
  });
  it("leaving a session empties its pane; the divider ratio and the next pane stay in range", () => {
    let l = show(split(fresh(), fresh().cur, "right"), "s1");
    l = empty(l, "s1");
    expect(panesOf(l.root).every((p) => p.s === null)).toBe(true);
    const root = fresh(); const two = split(root, root.cur, "right");
    expect(setRatio(two, (two.root as { id: string }).id, 5).root).toMatchObject({ r: 0.85 });
  });
  it("dragging a session onto a pane swaps it with the pane that held it", () => {
    let l = fresh(); const first = l.cur; l = split(l, first, "right"); const second = l.cur;
    l = show(show({ ...l, cur: first }, "a"), "b"); // pane first shows b ... then second shows nothing
    l = put({ ...l, cur: second }, second, "b");
    expect(panesOf(l.root).map((p) => p.s)).toEqual([null, "b"]);
    expect(l.cur).toBe(second);
  });
  it("an ended session closes its pane when there is another, else empties it", () => {
    let l = show(split(show(fresh(), "a"), fresh().cur, "right"), "b");
    l = drop(l, "b");
    expect(panesOf(l.root)).toHaveLength(1);
    expect(drop(l, "a").root).toMatchObject({ s: null });
  });
  it("splits to the side you say: left and up put the new pane first", () => {
    const one = fresh();
    const order = (l: Layout) => panesOf(l.root).map((p) => p.id);
    for (const [side, first, dir] of [["left", false, "row"], ["right", true, "row"], ["up", false, "col"], ["down", true, "col"]] as const) {
      const l = split(one, one.cur, side);
      expect(l.root).toMatchObject({ dir });
      expect(order(l)[first ? 0 : 1]).toBe(one.cur);
      expect(l.cur).toBe(order(l)[first ? 1 : 0]);
    }
  });
  it("goes to the pane on a side by position, in a grid of three", () => {
    // left | (top over bottom-right)
    let l = fresh(); const a = l.cur;
    l = split(l, a, "right"); const b = l.cur;
    l = split(l, b, "down"); const c = l.cur;
    expect(go({ ...l, cur: a }, "right")?.cur).toBe(b); // the pane beside it, the one at the top
    expect(go({ ...l, cur: c }, "up")?.cur).toBe(b);
    expect(go({ ...l, cur: c }, "left")?.cur).toBe(a);
    expect(go({ ...l, cur: b }, "down")?.cur).toBe(c);
    expect(go({ ...l, cur: a }, "left")).toBeNull();
    expect(go({ ...l, cur: a }, "up")).toBeNull();
    expect(go({ ...l, cur: c }, "right")).toBeNull();
  });
  it("closing the current pane gives the focus to the pane that took its room", () => {
    let l = fresh(); const a = l.cur;
    l = split(l, a, "right"); const b = l.cur;
    l = split(l, b, "down"); const c = l.cur;
    expect(close(l, c).cur).toBe(b);
    expect(close({ ...l, cur: a }, c).cur).toBe(a);
  });
  it("the divider moves the way the arrow points, along the nearest split of that line", () => {
    let l = fresh(); const a = l.cur;
    l = split(l, a, "right"); const outer = l.root as { id: string };
    l = split(l, l.cur, "down");
    expect(resize(l, "right").root).toMatchObject({ r: 0.55 }); // the outer divider, the new pane is in its right half
    expect(resize(l, "left").root).toMatchObject({ r: 0.45 });
    expect((resize(l, "down").root as { b: { r: number } }).b.r).toBeCloseTo(0.55);
    expect(resize({ ...l, cur: a }, "down").root).toBe(l.root);
    for (let i = 0; i < 40; i++) l = resize(l, "right");
    expect(l.root).toMatchObject({ id: outer.id, r: 0.85 });
  });
  it("fill shows one pane, and any other focus or a split puts it back", () => {
    const one = fresh();
    let l = split(one, one.cur, "right");
    expect(toggleZoom(one).zoom).toBeUndefined(); // one pane has nothing to fill
    const first = panesOf(l.root)[0].id;
    l = toggleZoom({ ...l, cur: first });
    expect(l.zoom).toBe(first);
    expect(go(l, "right")).toBeNull();
    expect(toggleZoom(l).zoom).toBeUndefined();
    expect(show(l, "x").zoom).toBe(first); // the shown pane is still the current one
    expect(split(l, first, "down").zoom).toBeUndefined();
    expect(put(l, panesOf(l.root)[1].id, "x").zoom).toBeUndefined();
  });
});

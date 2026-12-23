import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { RuleList } from "./RuleList";
import type { ListRow } from "./listModel";

const rule = (owner: string, id: string, state = "ok"): ListRow => ({ key: `rule:project:${owner}:${id}`, kind: "rule", label: id, ruleId: id, right: state, say: state });
const head = (owner: string, count: number, firing: number, word: "Project" | "Group" = "Project"): ListRow =>
  ({ key: `heading:project:${owner}`, kind: "heading", label: owner, owner: { word, name: owner, count, firing } });
const ROWS = [head("shop", 2, 1), rule("shop", "A", "firing"), rule("shop", "B"), head("blog", 1, 0, "Group"), rule("blog", "C")];

function show(activeKey: string | null = null) {
  const onPick = vi.fn();
  render(<RuleList rows={ROWS} activeKey={activeKey} onPick={onPick} onEnter={() => {}} rowRef={() => {}} detailsId="d" />);
  return onPick;
}

beforeEach(() => localStorage.clear());
afterEach(cleanup);

describe("rule list headings", () => {
  it("names the project or group, its rule count and what fires", () => {
    show();
    expect(screen.getByRole("button", { name: "Project shop, 2 rules, 1 firing" })).toBeTruthy();
    expect(screen.getByText("2 rules")).toBeTruthy();
    expect(screen.getByText("1 rule")).toBeTruthy();
    expect(screen.getByRole("button", { name: "Group blog, 1 rule" })).toBeTruthy();
  });

  it("closes and opens, remembered in the browser, and the keyboard skips a closed group", () => {
    const onPick = show();
    const shop = screen.getByRole("button", { name: /^Project shop/ });
    expect(shop.getAttribute("aria-expanded")).toBe("true");
    fireEvent.click(shop);
    expect(shop.getAttribute("aria-expanded")).toBe("false");
    expect(screen.queryByRole("option", { name: /^A/ })).toBeNull();
    expect(screen.getByRole("option", { name: /^C/ })).toBeTruthy();
    expect(JSON.parse(localStorage.getItem("okx.monitoring.rules.folded")!)).toEqual(["heading:project:shop"]);
    fireEvent.keyDown(screen.getByRole("listbox"), { key: "End" });
    expect(onPick).toHaveBeenCalledWith("rule:project:blog:C", "key");
    cleanup();
    show();
    expect(screen.getByRole("button", { name: /^Project shop/ }).getAttribute("aria-expanded")).toBe("false");
  });

  it("opens a closed group when the selection moves into it, and the person can close it after", () => {
    localStorage.setItem("okx.monitoring.rules.folded", JSON.stringify(["heading:project:shop"]));
    const props = { rows: ROWS, onPick: vi.fn(), onEnter: () => {}, rowRef: () => {}, detailsId: "d" };
    const { rerender } = render(<RuleList {...props} activeKey="rule:project:blog:C" />);
    const shop = screen.getByRole("button", { name: /^Project shop/ });
    expect(shop.getAttribute("aria-expanded")).toBe("false");
    rerender(<RuleList {...props} activeKey="rule:project:shop:B" />);
    expect(shop.getAttribute("aria-expanded")).toBe("true");
    expect(screen.getByRole("option", { name: /^B/ })).toBeTruthy();
    fireEvent.click(shop);
    expect(shop.getAttribute("aria-expanded")).toBe("false");
    expect(screen.queryByRole("option", { name: /^B/ })).toBeNull();
    rerender(<RuleList {...props} activeKey="rule:project:shop:B" />);
    expect(shop.getAttribute("aria-expanded")).toBe("false");
    expect(JSON.parse(localStorage.getItem("okx.monitoring.rules.folded")!)).toEqual(["heading:project:shop"]);
    // Tab lands on a visible rule while the selected one is hidden.
    expect(screen.getByRole("option", { name: /^C/ }).getAttribute("tabindex")).toBe("0");
  });

  it("Enter and Space on a heading fold it: the list does not take them", () => {
    const onEnter = vi.fn();
    render(<RuleList rows={ROWS} activeKey="rule:project:blog:C" onPick={() => {}} onEnter={onEnter} rowRef={() => {}} detailsId="d" />);
    const shop = screen.getByRole("button", { name: /^Project shop/ });
    for (const key of ["Enter", " "]) {
      expect(fireEvent.keyDown(shop, { key })).toBe(true); // true: not default-prevented
    }
    expect(onEnter).not.toHaveBeenCalled();
    // arrows from a heading still move to the rules
    const onPick = vi.fn();
    cleanup();
    render(<RuleList rows={ROWS} activeKey={null} onPick={onPick} onEnter={() => {}} rowRef={() => {}} detailsId="d" />);
    fireEvent.keyDown(screen.getByRole("button", { name: /^Project shop/ }), { key: "ArrowDown" });
    expect(onPick).toHaveBeenCalled();
  });
});

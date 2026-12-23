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

  it("keeps open the group that holds the selected rule", () => {
    localStorage.setItem("okx.monitoring.rules.folded", JSON.stringify(["heading:project:shop"]));
    show("rule:project:shop:B");
    expect(screen.getByRole("option", { name: /^B/ })).toBeTruthy();
  });
});

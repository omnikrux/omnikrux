import { afterEach, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { PageTabs } from "./PageTabs";
import { SettingsFind } from "../features/settings/SettingsFind";

afterEach(cleanup);
const groups = [
  { name: "Overview", pages: [{ id: "o", label: "Overview", href: "#/a" }] },
  { name: "Work", pages: [{ id: "t", label: "Tasks", href: "#/a/t", count: 3 }, { id: "r", label: "Risks", href: "#/a/r" }] },
];

it("opens a group on its first page, shows the pages of the open group and marks the current one", () => {
  render(<PageTabs label="App" groups={groups} current="r" />);
  expect(screen.getByRole("link", { name: "Work" }).getAttribute("href")).toBe("#/a/t");
  expect(screen.getByRole("link", { name: "Risks" }).getAttribute("aria-current")).toBe("page");
  expect(screen.getByRole("link", { name: /Tasks/ }).textContent).toBe("Tasks3");
});

it("has no second row for a group with one page, and that group link is the current page", () => {
  render(<PageTabs label="App" groups={groups} current="o" />);
  expect(screen.getByRole("link", { name: "Overview" }).getAttribute("aria-current")).toBe("page");
  expect(screen.queryByRole("link", { name: "Risks" })).toBeNull();
});

it("leaves a click with a modifier to the browser", () => {
  const go = vi.fn();
  render(<PageTabs label="App" groups={groups} current="o" onGo={go} />);
  fireEvent.click(screen.getByRole("link", { name: "Work" }), { ctrlKey: true });
  expect(go).not.toHaveBeenCalled();
  fireEvent.click(screen.getByRole("link", { name: "Work" }));
  expect(go).toHaveBeenCalledWith("t", expect.anything());
});

it("finds a setting by page or group name, with the keyboard", () => {
  const open = vi.fn();
  render(<SettingsFind pages={[{ id: "look", label: "Look", group: "You" }, { id: "tokens", label: "Service tokens", group: "People" }]} onOpen={open} />);
  const box = screen.getByRole("combobox", { name: "Find a setting" });
  fireEvent.change(box, { target: { value: "people" } });
  expect(screen.getAllByRole("option")).toHaveLength(1);
  fireEvent.keyDown(box, { key: "Enter" });
  expect(open).toHaveBeenCalledWith("tokens");
  fireEvent.change(box, { target: { value: "zzz" } });
  expect(screen.queryByRole("option")).toBeNull();
  fireEvent.keyDown(box, { key: "Escape" });
  expect((box as HTMLInputElement).value).toBe("");
  fireEvent.keyDown(document.body, { key: "/" });
  expect(document.activeElement).toBe(box);
});

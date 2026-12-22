import { afterEach, expect, it, vi } from "vitest";
import { markRow } from "./markRow";

afterEach(() => { document.body.innerHTML = ""; vi.useRealTimers(); });

it("scrolls to the row once the table has loaded, and flashes it", () => {
  vi.useFakeTimers();
  const scroll = vi.fn(), flash = vi.fn();
  markRow("Bob");
  document.body.innerHTML = "<table><tbody><tr><td><b>Alice</b></td></tr><tr><td><b>Bob</b></td></tr></tbody></table>";
  const rows = document.querySelectorAll("tr");
  rows[1].scrollIntoView = scroll; rows[1].animate = flash as never;
  rows[0].scrollIntoView = vi.fn(); rows[0].animate = vi.fn() as never;
  vi.advanceTimersByTime(150);
  expect(scroll).toHaveBeenCalledOnce();
  expect(flash).toHaveBeenCalledOnce();
  expect(rows[0].scrollIntoView).not.toHaveBeenCalled();
});

it("asks the People page for its People view when the person is not under Everyone", () => {
  vi.useFakeTimers();
  const open = vi.fn();
  document.body.innerHTML = '<div role="group" aria-label="Show"><button>Everyone</button><button id="p">People</button></div><table><tbody></tbody></table>';
  document.getElementById("p")!.onclick = open;
  markRow("Zelda");
  vi.advanceTimersByTime(700);
  expect(open).toHaveBeenCalledOnce();
});

it("gives up quietly when the person is not listed", () => {
  vi.useFakeTimers();
  markRow("Nobody");
  vi.advanceTimersByTime(5000);
  expect(vi.getTimerCount()).toBe(0);
});

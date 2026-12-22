import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { act, cleanup, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { NoticeBell, panelPosition } from "./NoticeBell";
import type { Notice } from "../settings/api/hubAccounts";
import { calls, fakeHub, refusal } from "../../test/fakeHub";

const notice = (id: number, over: Partial<Notice> = {}): Notice => ({ id, app: "Calendar", title: `Task ${id}`, when: null, link: `/#/calendar/task/${id}`, level: "info", created_at: new Date().toISOString(), read: false, ...over });
const shown: { title: string }[] = [];
function stubBrowser(permission: "granted" | "denied" | "default", secure = true) {
  class FakeNotification {
    static permission = permission;
    static requestPermission = vi.fn(async () => { FakeNotification.permission = "granted"; return "granted" as const; });
    constructor(public title: string) { shown.push({ title }); }
  }
  vi.stubGlobal("Notification", FakeNotification);
  Object.defineProperty(window, "isSecureContext", { value: secure, configurable: true });
  return FakeNotification;
}
const poll = () => act(async () => { window.dispatchEvent(new Event("focus")); });
const open = () => userEvent.click(screen.getByRole("button", { name: /^Notices/ }));
let list: Notice[];
beforeEach(() => { shown.length = 0; list = []; });
afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

it("counts unread in the badge and lists newest first with app, title and link", async () => {
  list = [notice(2, { when: "2026-12-02T14:30:00Z" }), notice(1, { read: true })];
  fakeHub({ "GET /notices": () => ({ notices: list }) });
  stubBrowser("default");
  render(<NoticeBell />);
  await screen.findByRole("button", { name: "Notices, 1 unread" });
  await open();
  const items = screen.getAllByRole("listitem");
  expect(items[0].textContent).toContain("Task 2");
  expect(items[0].textContent).toContain("Calendar");
  expect(items[0].querySelector("a")!.getAttribute("href")).toBe("#/calendar/task/2");
  expect(items[1].textContent).toContain("Task 1");
});

it("names the Cloud app, never its internal id", async () => {
  list = [notice(1, { app: "infra" })];
  fakeHub({ "GET /notices": () => ({ notices: list }) });
  stubBrowser("default");
  render(<NoticeBell />);
  await screen.findByRole("button", { name: "Notices, 1 unread" });
  await open();
  expect(screen.getByRole("listitem").textContent).toContain("Cloud, just now");
  expect(screen.getByRole("listitem").textContent).not.toContain("infra");
});

it("says how serious each notice is", async () => {
  list = [notice(1, { level: "warning" }), notice(2, { level: "info" }), notice(3, { level: "critical" })];
  fakeHub({ "GET /notices": () => ({ notices: list }) });
  stubBrowser("default");
  render(<NoticeBell />);
  await screen.findByRole("button", { name: "Notices, 3 unread" });
  await open();
  const words = screen.getAllByRole("listitem").map((li) => li.querySelector("[data-level]")!.textContent);
  expect(words.sort()).toEqual(["Critical", "Info", "Warning"]);
});

it("a new notice after a poll shows on top, and Mark all read clears the badge", async () => {
  list = [notice(1)];
  const f = fakeHub({ "GET /notices": () => ({ notices: list }), "POST /notices/read-all": { status: 204 } });
  stubBrowser("default");
  render(<NoticeBell />);
  await screen.findByRole("button", { name: "Notices, 1 unread" });
  list = [notice(2), notice(1)];
  await poll();
  await screen.findByRole("button", { name: "Notices, 2 unread" });
  await open();
  expect(screen.getAllByRole("listitem")[0].textContent).toContain("Task 2");
  expect(screen.getByRole("heading", { level: 2 }).textContent).toBe("Notices");
  await userEvent.click(screen.getByRole("button", { name: "Mark all read" }));
  await screen.findByRole("button", { name: "Notices" });
  expect(f.mock.calls.some(([u]) => String(u).endsWith("/notices/read-all"))).toBe(true);
});

it("a blocked permission is explained and the list still works", async () => {
  list = [notice(1)];
  fakeHub({ "GET /notices": () => ({ notices: list }) });
  stubBrowser("denied");
  render(<NoticeBell />);
  await open();
  expect(await screen.findByText("Browser notifications are blocked for this site.")).toBeTruthy();
  expect(screen.getByText("Task 1")).toBeTruthy();
});

it("without HTTPS or the API it says browser notifications need HTTPS or localhost", async () => {
  fakeHub({ "GET /notices": () => ({ notices: [] }) });
  stubBrowser("default", false);
  render(<NoticeBell />);
  await open();
  expect(await screen.findByText("Browser notifications need HTTPS or localhost.")).toBeTruthy();
});

it("the permission button asks the browser", async () => {
  fakeHub({ "GET /notices": () => ({ notices: [] }) });
  const N = stubBrowser("default");
  render(<NoticeBell />);
  await open();
  await userEvent.click(await screen.findByRole("button", { name: "Turn on browser notifications" }));
  expect(N.requestPermission).toHaveBeenCalled();
  expect(await screen.findByText("Browser notifications are on.")).toBeTruthy();
});

it("two tabs sharing localStorage show one browser notification for one notice", async () => {
  fakeHub({ "GET /notices": () => ({ notices: list }) });
  stubBrowser("granted");
  render(<><NoticeBell /><NoticeBell /></>);
  await waitFor(() => expect(window.localStorage.getItem("omnikrux.notices.shown")).toBe("0"));
  list = [notice(5)];
  await poll();
  await waitFor(() => expect(shown).toHaveLength(1));
  await poll();
  expect(shown).toEqual([{ title: "Task 5" }]);
  expect(window.localStorage.getItem("omnikrux.notices.shown")).toBe("5");
});

it("shows at most 3 browser notifications per poll, then one summary", async () => {
  fakeHub({ "GET /notices": () => ({ notices: list }) });
  stubBrowser("granted");
  render(<NoticeBell />);
  await waitFor(() => expect(window.localStorage.getItem("omnikrux.notices.shown")).toBe("0"));
  list = [5, 4, 3, 2, 1].map(id => notice(id));
  await poll();
  await waitFor(() => expect(shown).toHaveLength(4));
  expect(shown.map(s => s.title)).toEqual(["Task 1", "Task 2", "Task 3", "2 more in OmniKrux"]);
});

it("an unreachable hub says so with the last good time, never an empty list", async () => {
  list = [notice(1)];
  let down = false;
  fakeHub({ "GET /notices": () => (down ? { status: 503, body: { detail: "down" } } : { notices: list }) });
  stubBrowser("default");
  render(<NoticeBell />);
  await screen.findByRole("button", { name: "Notices, 1 unread" });
  down = true;
  await poll();
  await open();
  const alert = await screen.findByRole("alert");
  expect(alert.textContent).toMatch(/^Could not load notices\. Last loaded at \d\d:\d\d\.$/);
  expect(screen.queryByText("No notices.")).toBeNull();
  expect(screen.queryByText("Task 1")).toBeNull();
});

it("focus moves into the popover, Escape closes it back to the bell, and Tab out closes it", async () => {
  fakeHub({ "GET /notices": () => ({ notices: [notice(1)] }) });
  stubBrowser("default");
  render(<><NoticeBell /><button type="button">After</button></>);
  const bell = await screen.findByRole("button", { name: "Notices, 1 unread" });
  await userEvent.click(bell);
  expect(document.activeElement).toBe(screen.getByRole("dialog", { name: "Notices" }));
  await userEvent.keyboard("{Escape}");
  expect(screen.queryByRole("dialog")).toBeNull();
  expect(document.activeElement).toBe(bell);
  await userEvent.click(bell);
  screen.getByRole("button", { name: "After" }).focus();
  await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
});

it.each([[1600, 1560, 360, 1200], [768, 100, 360, 8], [375, 120, 359, 8], [375, 370, 359, 8]])(
  "the panel stays inside a %i px window (bell right edge %i)", (vw, bellRight, width, left) => {
    const p = panelPosition({ right: bellRight, bottom: 50 }, vw);
    expect(p.width).toBe(width);
    expect(p.left).toBe(left);
    expect(p.left).toBeGreaterThanOrEqual(8);
    expect(p.left + p.width).toBeLessThanOrEqual(vw - 8);
  });

it("dismiss removes at once and moves focus on; Clear read removes only read ones", async () => {
  list = [notice(3), notice(2), notice(1, { read: true })];
  const f = fakeHub({ "GET /notices": () => ({ notices: list }), "DELETE /notices/3": () => { list = list.filter(n => n.id !== 3); return { status: 204 }; }, "POST /notices/clear-read": () => { list = list.filter(n => !n.read); return { status: 204 }; } });
  stubBrowser("default");
  render(<NoticeBell />);
  await screen.findByRole("button", { name: "Notices, 2 unread" });
  await open();
  await userEvent.click(screen.getByRole("button", { name: "Dismiss Task 3" }));
  expect(screen.queryByText("Task 3")).toBeNull();
  expect(document.activeElement).toBe(screen.getByRole("button", { name: "Dismiss Task 2" }));
  await userEvent.click(screen.getByRole("button", { name: "Clear read" }));
  expect(screen.queryByText("Task 1")).toBeNull();
  expect(screen.getByText("Task 2")).toBeTruthy();
  expect((screen.getByRole("button", { name: "Clear read" }) as HTMLButtonElement).disabled).toBe(true);
  expect(calls(f, "DELETE /notices/3")).toHaveLength(1);
  expect(calls(f, "POST /notices/clear-read")).toHaveLength(1);
});

it("a refused dismiss puts the notice back and says why", async () => {
  list = [notice(1)];
  fakeHub({ "GET /notices": () => ({ notices: list }), "DELETE /notices/1": refusal(500, "boom", "The database is busy.") });
  stubBrowser("default");
  render(<NoticeBell />);
  await screen.findByRole("button", { name: "Notices, 1 unread" });
  await open();
  await userEvent.click(screen.getByRole("button", { name: "Dismiss Task 1" }));
  expect((await screen.findByRole("alert")).textContent).toBe('Could not dismiss "Task 1". The database is busy.');
  expect(screen.getByText("Task 1")).toBeTruthy();
});

it("Mark read on a notice without a link keeps focus in the panel", async () => {
  list = [notice(1, { link: null })];
  fakeHub({ "GET /notices": () => ({ notices: list }), "POST /notices/1/read": { status: 204 } });
  stubBrowser("default");
  render(<NoticeBell />);
  await screen.findByRole("button", { name: "Notices, 1 unread" });
  await open();
  await userEvent.click(screen.getByRole("button", { name: "Mark read" }));
  expect(document.activeElement).toBe(screen.getByRole("dialog", { name: "Notices" }));
});

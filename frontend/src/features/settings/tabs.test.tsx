import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { SettingsView } from "./SettingsView";
import { KINDS } from "../../test/kinds";
import { grantsFixture } from "../../test/grants";
import { hubApp, hubFixture } from "../../test/hubApps";

const app = (id: "kubernetes" | "monitoring" | "calendar", state: "running" | "not_responding" = "running") => hubApp(id, { state });
let apps = [app("kubernetes"), app("monitoring"), app("calendar")];
const view = () => render(<QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}><SettingsView kinds={KINDS.kinds} /></QueryClientProvider>);

beforeEach(() => {
  grantsFixture.current.push({ app: "omnikrux", role: "viewer", scope: {} }); // the hub cards: Security, cloud accounts, channels
  history.replaceState(null, "", "/#/settings");
  // The hub's own settings answer as unread (these tests are about the tabs); every other list is empty.
  const answer = (url: unknown) => String(url).startsWith("/api/hub/") ? new Response("{}", { status: 404 }) : new Response("[]", { status: 200, headers: { "content-type": "application/json" } });
  vi.stubGlobal("fetch", vi.fn((url: unknown) => Promise.resolve(answer(url))));
});
afterEach(() => { cleanup(); vi.unstubAllGlobals(); apps = [app("kubernetes"), app("monitoring"), app("calendar")]; });

const hub = () => { hubFixture.current = { hub: { version: "0.1.0" }, apps, available: [] }; };
const names = () => screen.getAllByRole("tab").map(t => t.textContent);

it("shows General first, then one tab per installed app in rail order", async () => {
  hub(); view();
  await waitFor(() => expect(names()).toEqual(["General", "Accounts", "Kubernetes", "Monitoring", "Calendar"]));
  expect(screen.getByRole("tab", { name: "General", selected: true })).toBeTruthy();
  expect(screen.getByRole("heading", { name: "Security" })).toBeTruthy();
});

it("arrow keys move between tabs, and each tab has its own address", async () => {
  hub(); view();
  await waitFor(() => expect(names()).toHaveLength(5));
  fireEvent.keyDown(screen.getByRole("tab", { name: "General" }), { key: "ArrowRight" });
  expect(screen.getByRole("tab", { name: "Accounts", selected: true })).toBeTruthy();
  expect(location.hash).toBe("#/settings/accounts");
  fireEvent.keyDown(screen.getByRole("tab", { name: "Accounts" }), { key: "ArrowRight" });
  expect(screen.getByRole("tab", { name: "Kubernetes", selected: true })).toBeTruthy();
  expect(location.hash).toBe("#/settings/kubernetes");
  expect(screen.queryByRole("heading", { name: "Security" })).toBeNull();
  fireEvent.keyDown(screen.getByRole("tab", { name: "Kubernetes" }), { key: "ArrowLeft" });
  expect(location.hash).toBe("#/settings/accounts");
});

it("Back returns to the earlier tab", async () => {
  hub(); view();
  await waitFor(() => expect(names()).toHaveLength(5));
  fireEvent.click(screen.getByRole("tab", { name: "Kubernetes" }));
  history.replaceState(null, "", "/#/settings");
  fireEvent(window, new PopStateEvent("popstate"));
  await waitFor(() => expect(screen.getByRole("tab", { name: "General", selected: true })).toBeTruthy());
});

it("a stopped app keeps its tab with a note and no settings", async () => {
  apps = [app("kubernetes"), app("monitoring", "not_responding")];
  hub(); view();
  await waitFor(() => expect(names()).toContain("Monitoring"));
  fireEvent.click(screen.getByRole("tab", { name: "Monitoring" }));
  expect((await screen.findByRole("status")).textContent).toContain("Monitoring is not responding. Start its container");
});

it("an app that is not installed has no tab", async () => {
  apps = [app("kubernetes")];
  hub(); view();
  await waitFor(() => expect(names()).toEqual(["General", "Accounts", "Kubernetes"]));
});

it("the address follows the tab shown when the asked-for app is not installed", async () => {
  apps = [app("kubernetes")];
  hub();
  history.replaceState(null, "", "/#/settings/calendar");
  render(<QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}><SettingsView kinds={KINDS.kinds} tab="calendar" /></QueryClientProvider>);
  await waitFor(() => expect(names()).toEqual(["General", "Accounts", "Kubernetes"]));
  await waitFor(() => expect(location.hash).toBe("#/settings"));
});

it("an open form with edits asks before a tab switch", async () => {
  hub(); view();
  await waitFor(() => expect(names()).toHaveLength(5));
  const dialog = document.createElement("div"); dialog.setAttribute("role", "dialog");
  const input = document.createElement("input"); dialog.append(input); document.body.append(dialog);
  fireEvent.input(input, { target: { value: "x" } });
  const answer = (name: string) => fireEvent.click(within(screen.getByRole("alertdialog", { name: "Leave without saving?" })).getByRole("button", { name }));
  fireEvent.click(screen.getByRole("tab", { name: "Kubernetes" }));
  answer("Stay");
  expect(screen.getByRole("tab", { name: "General", selected: true })).toBeTruthy();
  fireEvent.click(screen.getByRole("tab", { name: "Kubernetes" }));
  answer("Leave");
  await waitFor(() => expect(screen.getByRole("tab", { name: "Kubernetes", selected: true })).toBeTruthy());
  dialog.remove();
});

it("mail accounts have their own Accounts tab (not General), and channels are in Monitoring and General", async () => {
  hub(); view();
  await waitFor(() => expect(names()).toHaveLength(5));
  expect(screen.queryByRole("heading", { name: "Mail and calendar accounts" })).toBeNull();
  expect(screen.getByRole("heading", { name: "Channels" })).toBeTruthy();
  fireEvent.click(screen.getByRole("tab", { name: "Accounts" }));
  expect(await screen.findByRole("heading", { name: "Mail and calendar accounts" })).toBeTruthy();
  fireEvent.click(screen.getByRole("tab", { name: "Monitoring" }));
  expect(await screen.findByRole("heading", { name: "Channels" })).toBeTruthy();
});

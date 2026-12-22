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
  // The hub's own settings answer as unread (these tests are about the menu); every other list is empty.
  const answer = (url: unknown) => String(url).startsWith("/api/hub/") ? new Response("{}", { status: 404 }) : new Response("[]", { status: 200, headers: { "content-type": "application/json" } });
  vi.stubGlobal("fetch", vi.fn((url: unknown) => Promise.resolve(answer(url))));
});
afterEach(() => { cleanup(); vi.unstubAllGlobals(); apps = [app("kubernetes"), app("monitoring"), app("calendar")]; });

const hub = () => { hubFixture.current = { hub: { version: "0.1.0" }, apps, available: [] }; };
const menu = () => within(screen.getByRole("navigation", { name: "Settings sections" }));
const link = (name: string) => menu().getByRole("link", { name });
const names = () => menu().getAllByRole("link").map(t => t.textContent);
const current = () => menu().getByRole("link", { current: "page" }).textContent;
const appNames = () => within(menu().getByRole("group", { name: "App settings" })).getAllByRole("link").map(t => t.textContent);

it("groups the pages, with one page per installed app in rail order", async () => {
  hub(); view();
  await waitFor(() => expect(appNames()).toEqual(["Kubernetes", "Monitoring", "Calendar"]));
  expect(menu().getAllByRole("group").map(g => g.querySelector("p")?.textContent)).toEqual(["You", "People", "Connections", "System", "App settings"]);
  expect(names()).toContain("Cloud accounts");
  expect(current()).toBe("Look");
});

it("each page has its own address, and Back returns to the earlier one", async () => {
  hub(); view();
  await waitFor(() => expect(appNames()).toHaveLength(3));
  fireEvent.click(link("Address and secret key"));
  expect(location.hash).toBe("#/settings/address");
  expect(screen.getByRole("heading", { name: "Secret key" })).toBeTruthy();
  fireEvent.click(link("Kubernetes"));
  expect(current()).toBe("Kubernetes");
  expect(location.hash).toBe("#/settings/kubernetes");
  expect(screen.queryByRole("heading", { name: "Secret key" })).toBeNull();
  history.replaceState(null, "", "/#/settings/encryption");
  fireEvent(window, new PopStateEvent("popstate"));
  await waitFor(() => expect(current()).toBe("Address and secret key"));
  expect(screen.getByRole("heading", { name: "Secret key" })).toBeTruthy(); // the old address opens the page that holds it now
});

it("a link to Cloud accounts opens it even from another page (ops-R11)", async () => {
  hub(); view();
  await waitFor(() => expect(appNames()).toHaveLength(3));
  fireEvent.click(link("Kubernetes"));
  history.replaceState(null, "", "/#/settings/cloud-accounts");
  fireEvent(window, new HashChangeEvent("hashchange"));
  await waitFor(() => expect(current()).toBe("Cloud accounts"));
});

it("a stopped app keeps its page with a note and no settings", async () => {
  apps = [app("kubernetes"), app("monitoring", "not_responding")];
  hub(); view();
  await waitFor(() => expect(names()).toContain("Monitoring"));
  fireEvent.click(link("Monitoring"));
  expect((await screen.findByRole("status")).textContent).toContain("Monitoring is not responding. Start its container");
});

it("an app that is not installed has no page", async () => {
  apps = [app("kubernetes")];
  hub(); view();
  await waitFor(() => expect(appNames()).toEqual(["Kubernetes"]));
});

it("the address follows the page shown when the asked-for app is not installed", async () => {
  apps = [app("kubernetes")];
  hub();
  history.replaceState(null, "", "/#/settings/calendar");
  render(<QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}><SettingsView kinds={KINDS.kinds} tab="calendar" /></QueryClientProvider>);
  await waitFor(() => expect(appNames()).toEqual(["Kubernetes"]));
  await waitFor(() => expect(location.hash).toBe("#/settings/look"));
});

it("an open form with edits asks before the page changes", async () => {
  hub(); view();
  await waitFor(() => expect(appNames()).toHaveLength(3));
  const dialog = document.createElement("div"); dialog.setAttribute("role", "dialog");
  const input = document.createElement("input"); dialog.append(input); document.body.append(dialog);
  fireEvent.input(input, { target: { value: "x" } });
  const answer = (name: string) => fireEvent.click(within(screen.getByRole("alertdialog", { name: "Leave without saving?" })).getByRole("button", { name }));
  fireEvent.click(link("Kubernetes"));
  answer("Stay");
  expect(current()).toBe("Look");
  fireEvent.click(link("Kubernetes"));
  answer("Leave");
  await waitFor(() => expect(current()).toBe("Kubernetes"));
  dialog.remove();
});

it("mail accounts and channels each have one page under Connections", async () => {
  hub(); view();
  await waitFor(() => expect(appNames()).toHaveLength(3));
  expect(screen.queryByRole("heading", { name: "Mail and calendar accounts" })).toBeNull();
  fireEvent.click(link("Mail and calendars"));
  expect(await screen.findByRole("heading", { name: "Mail and calendar accounts" })).toBeTruthy();
  fireEvent.click(link("Channels"));
  expect(await screen.findByRole("heading", { name: "Channels" })).toBeTruthy();
});

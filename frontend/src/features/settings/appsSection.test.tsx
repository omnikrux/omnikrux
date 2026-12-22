import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { afterEach, expect, it, vi } from "vitest";
import { cleanup, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { AppsSection } from "./AppsSection";
import { bothRunning, hubApp, hubFixture } from "../../test/hubApps";

afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

const show = () => render(<QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}><AppsSection /></QueryClientProvider>);

it("lists the hub and each app with its state", () => {
  hubFixture.current = { ...bothRunning(), apps: [hubApp("kubernetes"), hubApp("monitoring", { state: "needs_newer_hub", version: "0.3.0", needs_hub: "0.2.0" })] };
  show();
  const rows = within(screen.getByRole("list", { name: "Hub and apps" })).getAllByRole("listitem");
  expect(rows).toHaveLength(3);
  expect(within(rows[0]).getByText("Version 0.1.0")).toBeTruthy();
  expect(within(rows[2]).getByText("Not loaded")).toBeTruthy();
  expect(within(rows[2]).getByText("Needs OmniKrux 0.2.0 or newer")).toBeTruthy();
  expect(screen.getByText(/OmniKrux is 0.1.0. Update OmniKrux to load Monitoring/)).toBeTruthy();
  expect(screen.queryByRole("button", { name: /Remove/ })).toBeNull();
  expect(screen.getByText(/Every released app is running/)).toBeTruthy();
});

it("offers both commands for an app that is not running", () => {
  hubFixture.current = { ...bothRunning(), apps: [hubApp("kubernetes")], available: [{ id: "monitoring", title: "Monitoring" }] };
  show();
  expect(screen.getByText("Monitoring is not running. Start it next to the hub, then reload this page.")).toBeTruthy();
  expect(screen.getByText("docker compose --profile monitoring up -d")).toBeTruthy();
  expect(screen.getByText("helm upgrade omnikrux omnikrux/omnikrux --reuse-values --set monitoring.enabled=true")).toBeTruthy();
});

it("with no apps at all it says none are running yet and shows the commands", () => {
  hubFixture.current = { hub: { version: "0.1.0" }, apps: [], available: [{ id: "kubernetes", title: "Kubernetes" }, { id: "monitoring", title: "Monitoring" }] };
  show();
  expect(screen.getByText("No apps are running yet.")).toBeTruthy();
  expect(screen.getByText("docker compose --profile kubernetes up -d")).toBeTruthy();
  expect(screen.getByText("docker compose --profile monitoring up -d")).toBeTruthy();
});

it("removes a not responding app from the list only after a confirm that starts on Cancel", async () => {
  hubFixture.current = { ...bothRunning(), apps: [hubApp("kubernetes"), hubApp("monitoring", { state: "not_responding" })] };
  const fetch = vi.fn(async () => new Response(null, { status: 204 }));
  vi.stubGlobal("fetch", fetch);
  show();
  const user = userEvent.setup();
  await user.click(screen.getByRole("button", { name: "More for Monitoring" }));
  await user.click(await screen.findByRole("menuitem", { name: "Remove from list" }));
  const dialog = within(await screen.findByRole("alertdialog"));
  expect(dialog.getByText(/Its data stays in its own volume/)).toBeTruthy();
  await waitFor(() => expect(document.activeElement).toBe(dialog.getByRole("button", { name: "Cancel" })));
  expect(fetch).not.toHaveBeenCalled();
  await user.click(dialog.getByRole("button", { name: "Remove from list" }));
  await waitFor(() => expect(fetch).toHaveBeenCalledWith("/api/hub/apps/monitoring", expect.objectContaining({ method: "DELETE" })));
  await waitFor(() => expect(screen.queryByRole("alertdialog")).toBeNull());
});

it("keeps the dialog open and says why when the hub refuses", async () => {
  hubFixture.current = { ...bothRunning(), apps: [hubApp("monitoring", { state: "not_responding" })] };
  vi.stubGlobal("fetch", vi.fn(async () => new Response(JSON.stringify({ detail: "Monitoring is answering again." }), { status: 409, headers: { "content-type": "application/json" } })));
  show();
  const user = userEvent.setup();
  await user.click(screen.getByRole("button", { name: "More for Monitoring" }));
  await user.click(await screen.findByRole("menuitem", { name: "Remove from list" }));
  await user.click(within(await screen.findByRole("alertdialog")).getByRole("button", { name: "Remove from list" }));
  expect((await screen.findByRole("alert")).textContent).toContain("Monitoring is answering again.");
});

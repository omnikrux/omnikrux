import { cleanup, screen } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { grantsFixture } from "../test/grants";
import { installFakeMonitoringApi } from "./test/fakeMonitoringApi";
import { renderMonitoringApp, seedProject, tabsWith } from "./test/renderMonitoringApp";

const fallback = async () => new Response("[]", { status: 200, headers: { "content-type": "application/json" } });

beforeEach(() => {
  localStorage.clear();
  grantsFixture.current = [{ app: "monitoring", role: "viewer", scope: {} }];
  installFakeMonitoringApi({ projects: [seedProject("p1", "Dev")] }, fallback);
});
afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

it("shows a viewer a project with nothing to change", async () => {
  renderMonitoringApp({ tabs: tabsWith({ page: "project", id: "p1" }) });
  expect(await screen.findByRole("heading", { level: 1, name: "Dev" })).toBeTruthy();
  await screen.findByText("No sources yet.");
  expect(screen.getByText("Renaming, filters, checks and links of sources need the Admin role in Monitoring.")).toBeTruthy();
  for (const b of screen.queryAllByRole("button", { name: /^(New (project|group|dashboard)|Rename|Delete|Import|Add)/ })) expect(b.getAttribute("aria-disabled")).toBe("true");
});

it("does not open setup for a viewer", async () => {
  renderMonitoringApp({ tabs: tabsWith({ page: "setup" }) });
  expect(await screen.findByText("This page needs the Admin role in Monitoring.")).toBeTruthy();
});

it("shows a viewer New alert rule switched off, with the reason", async () => {
  renderMonitoringApp({ tabs: tabsWith({ page: "alerts" }) });
  const button = await screen.findByRole("button", { name: "New alert rule" });
  expect(button.getAttribute("aria-disabled")).toBe("true");
  expect(button.getAttribute("title")).toBe("To change alerts, ask for Operator on Monitoring.");
});

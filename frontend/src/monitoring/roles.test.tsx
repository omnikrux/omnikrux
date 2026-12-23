import { cleanup, fireEvent, screen, within } from "@testing-library/react";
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

it("Home switches New dashboard off for a viewer, says why beside it and opens no dialog (X153)", async () => {
  renderMonitoringApp({ tabs: tabsWith({ page: "home" }) });
  const home = await screen.findByRole("region", { name: "Monitoring" });
  const button = await within(home).findByRole("button", { name: "New dashboard" });
  expect(button.getAttribute("aria-disabled")).toBe("true");
  expect(button.getAttribute("title")).toBe("To change dashboards, ask for Operator on Monitoring.");
  expect(document.getElementById(button.getAttribute("aria-describedby") ?? "")?.textContent).toBe("To change dashboards, ask for Operator on Monitoring.");
  fireEvent.click(button);
  expect(screen.queryByRole("dialog")).toBeNull();
});

it("Home still opens the New dashboard dialog for an operator (X153)", async () => {
  grantsFixture.current = [{ app: "monitoring", role: "operator", scope: {} }];
  renderMonitoringApp({ tabs: tabsWith({ page: "home" }) });
  const button = await within(await screen.findByRole("region", { name: "Monitoring" })).findByRole("button", { name: "New dashboard" });
  expect(button.getAttribute("aria-disabled")).toBeNull();
  fireEvent.click(button);
  expect(await screen.findByRole("dialog")).toBeTruthy();
});

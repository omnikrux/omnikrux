import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { cleanup, render, screen } from "@testing-library/react";
import { SettingsView } from "./SettingsView";
import { KINDS } from "../../test/kinds";
import { grantsFixture } from "../../test/grants";
import { hubApp, hubFixture } from "../../test/hubApps";

const fetched = vi.fn((_path: string) => Promise.resolve(new Response("[]", { status: 200, headers: { "content-type": "application/json" } })));
const asked = () => fetched.mock.calls.map(c => c[0]);
const view = (tab: "general" | "kubernetes" | "monitoring") => render(<QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}><SettingsView kinds={KINDS.kinds} tab={tab} /></QueryClientProvider>);
const heading = (name: string) => screen.queryByRole("heading", { name });

beforeEach(() => {
  fetched.mockClear();
  vi.stubGlobal("fetch", fetched);
  hubFixture.current = { hub: { version: "0.1.0" }, apps: [hubApp("kubernetes"), hubApp("monitoring")], available: [] };
  // Bob: a role on an app, none on OmniKrux itself.
  grantsFixture.current = [{ app: "kubernetes", role: "admin", scope: {} }];
});
afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

it("shows no hub cards, and asks for none of their data, without a role on OmniKrux", () => {
  view("general");
  for (const name of ["Channels", "Public address", "Security"]) expect(heading(name)).toBeNull();
  expect(heading("This browser")).toBeTruthy();
  expect(asked()).not.toContain("/api/hub/channels");
  expect(asked()).not.toContain("/api/hub/address");
  expect(asked()).not.toContain("/api/settings");
});

it("shows no Cloud accounts card on the Kubernetes tab without a role on OmniKrux", () => {
  view("kubernetes");
  expect(heading("Cloud accounts")).toBeNull();
  expect(asked()).not.toContain("/api/cloud/logins");
});

it("shows no Channels card on the Monitoring tab without a role on OmniKrux", () => {
  view("monitoring");
  expect(heading("Channels")).toBeNull();
});

it("shows the hub cards to a Viewer on OmniKrux", () => {
  grantsFixture.current = [{ app: "omnikrux", role: "viewer", scope: {} }];
  view("general");
  for (const name of ["Channels", "Public address", "Security"]) expect(heading(name)).toBeTruthy();
});

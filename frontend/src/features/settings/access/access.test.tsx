import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import AccessSettings from "./AccessSettings";
import { grantsFixture } from "../../../test/grants";

const grant = { id: "g1", subject_kind: "group", subject: "platform", role: "operator", app: "monitoring", scope: null };

function serve(role: "admin" | "viewer", refuseDelete = false) {
  grantsFixture.current = [{ role, app: "omnikrux", scope: null }];
  const sent: [string, string, unknown][] = [];
  const answers: Record<string, unknown> = {
    "/api/hub/me": { setup: "done", user: { id: "u" }, grants: [{ role, app: "omnikrux", scope: null }], sso: {} },
    "/api/hub/people": { users: [{ id: "bg", kind: "break_glass", name: "bg-admin", username: "bg-admin", email: null, groups: [], last_seen_at: null }], grants: [grant] },
    "/api/hub/sso": { configured: false, provider: null, label: null, settings: null, redirect_uri: "https://console.example/api/hub/signin/sso/callback" },
    "/api/hub/tokens": [],
    "/api/hub/session-settings": { idle_minutes: 60, absolute_hours: 12 },
    "/api/hub/apps": { apps: [] },
    "/api/clusters": [],
  };
  vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo, init?: RequestInit) => {
    const method = init?.method ?? "GET";
    if (method !== "GET") sent.push([method, String(input), init?.body ? JSON.parse(String(init.body)) : null]);
    if (method === "DELETE" && refuseDelete) return new Response(JSON.stringify({ detail: "You may not do that." }), { status: 403 });
    return method === "DELETE" ? new Response(null, { status: 204 }) : new Response(JSON.stringify(answers[String(input)] ?? {}), { status: method === "POST" ? 201 : 200 });
  }));
  render(<QueryClientProvider client={new QueryClient()}><AccessSettings /></QueryClientProvider>);
  return sent;
}

afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

describe("People and roles", () => {
  it("shows everything read only to someone who is not an admin", async () => {
    serve("viewer");
    await screen.findByText("platform");
    await screen.findByLabelText(/minutes of no use/);
    expect(screen.queryByRole("button", { name: /Add grant|Create token|Set up|Save timeouts|More for/ })).toBeNull();
    expect(screen.getByLabelText(/minutes of no use/)).toHaveProperty("disabled", true);
  });

  it("saves an edited grant by adding the new one, then removing the old one", async () => {
    const sent = serve("admin");
    fireEvent.click(await screen.findByRole("button", { name: /Operator\s*Monitoring/ }));
    fireEvent.click(screen.getByRole("radio", { name: /^Viewer/ }));
    fireEvent.click(screen.getByRole("button", { name: "Save grant" }));
    await waitFor(() => expect(sent).toEqual([
      ["POST", "/api/hub/grants", { subject_kind: "group", subject: "platform", role: "viewer", app: "monitoring" }],
      ["DELETE", "/api/hub/grants/g1", null],
    ]));
  });

  it("ends a person's sessions after a confirmation", async () => {
    const sent = serve("admin");
    vi.stubGlobal("confirm", vi.fn(() => true));
    fireEvent.click(await screen.findByRole("button", { name: "More for bg-admin" }));
    fireEvent.click(screen.getByRole("button", { name: "End sessions" }));
    await screen.findByText("bg-admin is signed out everywhere.");
    expect(sent).toEqual([["DELETE", "/api/hub/people/bg/sessions", null]]);
  });

  it("keeps the drawer open and says why when removing the old grant fails", async () => {
    serve("admin", true);
    fireEvent.click(await screen.findByRole("button", { name: /Operator\s*Monitoring/ }));
    fireEvent.click(screen.getByRole("radio", { name: /^Viewer/ }));
    fireEvent.click(screen.getByRole("button", { name: "Save grant" }));
    expect((await screen.findByRole("alert")).textContent).toContain("You may not do that.");
    expect(screen.getByRole("dialog")).toBeTruthy();
  });
});

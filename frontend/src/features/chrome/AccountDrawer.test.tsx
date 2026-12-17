import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { SignedIn, type Me } from "../../api/session";
import AccountDrawer, { type Section } from "./AccountDrawer";

afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

const sessions = [
  { method: "password", created_at: "2026-12-17T08:00:00+00:00", last_seen_at: "2026-12-17T09:00:00+00:00", current: true },
  { method: "password", created_at: "2026-12-16T08:00:00+00:00", last_seen_at: "2026-12-16T09:00:00+00:00", current: false },
];

function show(section: Section) {
  const sent: [string, string, unknown][] = [];
  vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo, init?: RequestInit) => {
    const method = init?.method ?? "GET";
    if (method !== "GET") sent.push([method, String(input), init?.body ? JSON.parse(String(init.body)) : null]);
    if (method === "DELETE") return new Response(null, { status: 204 });
    return new Response(JSON.stringify(String(input) === "/api/hub/me/sessions" ? sessions : {}), { status: 200 });
  }));
  const user = { id: "u1", kind: "user", name: "Ana", email: "ana@example.test", method: "password", actor: "ana@example.test", totp: true, password: true } as Me["user"];
  render(<QueryClientProvider client={new QueryClient()}><SignedIn.Provider value={user}><AccountDrawer section={section} onClose={() => {}} /></SignedIn.Provider></QueryClientProvider>);
  return sent;
}

describe("account drawer", () => {
  it("changes the password only when both new ones match", async () => {
    const sent = show("password");
    const form = screen.getByRole("form", { name: "Change password" });
    fireEvent.change(screen.getByLabelText("Current password"), { target: { value: "the old password here" } });
    fireEvent.change(screen.getByLabelText(/^New password\s*At least/), { target: { value: "a brand new password" } });
    fireEvent.change(screen.getByLabelText("New password again"), { target: { value: "a different password" } });
    fireEvent.submit(form);
    expect((await screen.findByRole("alert")).textContent).toContain("not the same");
    expect(sent).toEqual([]);
    fireEvent.change(screen.getByLabelText("New password again"), { target: { value: "a brand new password" } });
    fireEvent.submit(form);
    await screen.findByText(/Password changed/);
    expect(sent).toEqual([["PUT", "/api/hub/me/password", { current: "the old password here", password: "a brand new password" }]]);
  });

  it("lists the sessions and signs out the others", async () => {
    const sent = show("sessions");
    expect(await screen.findByText("This browser")).toBeTruthy();
    expect(screen.getByText("Another browser")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Sign out everywhere else" }));
    await waitFor(() => expect(sent).toEqual([["DELETE", "/api/hub/me/sessions", null]]));
    expect(await screen.findByText("The other session is signed out.")).toBeTruthy();
  });
});

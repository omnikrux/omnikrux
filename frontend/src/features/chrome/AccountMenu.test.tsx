import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it } from "vitest";
import { ME_KEY, SignedIn, SignedInGrants, type Grant, type Me } from "../../api/session";
import { AccountMenu, roleWords } from "./AccountMenu";

afterEach(cleanup);

function open(method: "sso" | "password") {
  const user = { id: "u1", kind: "user", name: "Ada Lovelace", email: "ada@example.com", method, actor: "Ada", totp: true, password: method === "password" };
  const me = { setup: false, user, grants: [], sso: { configured: true, provider: "oidc", label: "Acme ID" } } as unknown as Me;
  const client = new QueryClient();
  client.setQueryData(ME_KEY, me);
  client.setQueryData(["hub", "me", "sessions"], [{}, {}]);
  render(<QueryClientProvider client={client}><SignedIn.Provider value={me.user!}><SignedInGrants.Provider value={[{ role: "viewer", app: "kubernetes", scope: null }]}><AccountMenu /></SignedInGrants.Provider></SignedIn.Provider></QueryClientProvider>);
  fireEvent.click(screen.getByRole("button", { name: "Account: Ada Lovelace" }));
}

describe("account menu", () => {
  it("shows who you are, offers password and sessions, and Escape closes it", () => {
    open("password");
    const panel = screen.getByRole("dialog");
    expect(panel.textContent).toContain("ada@example.com");
    expect(panel.textContent).toContain("Looks only");
    expect(screen.getByRole("button", { name: "Password and authenticator" })).toBeTruthy();
    expect(screen.getByRole("button", { name: /Sessions/ }).textContent).toContain("2 open");
    fireEvent.keyDown(panel, { key: "Escape" });
    expect(screen.queryByRole("dialog")).toBeNull();
  });

  it("sends a single sign-on user to their provider", () => {
    open("sso");
    expect(screen.getByRole("dialog").textContent).toContain("Acme ID");
    expect(screen.queryByRole("button", { name: "Password and authenticator" })).toBeNull();
  });

  it("names the role in plain words", () => {
    const g = (role: Grant["role"], app = "kubernetes"): Grant => ({ role, app, scope: null });
    expect(roleWords([g("admin", "omnikrux")])).toBe("Runs OmniKrux");
    expect(roleWords([g("viewer"), g("operator")])).toBe("Makes changes");
    expect(roleWords([])).toBe("Looks only");
  });
});

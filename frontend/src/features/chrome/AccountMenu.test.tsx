import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it } from "vitest";
import { ME_KEY, SignedIn, type Me } from "../../api/session";
import { AccountMenu } from "./AccountMenu";

afterEach(cleanup);

function open(method: "sso" | "break_glass") {
  const user = { id: "u1", kind: method, name: "Ada", email: null, method, actor: "Ada", totp: false };
  const me = { setup: false, user, grants: [], sso: { configured: true, provider: "oidc", label: "Acme ID" } } as unknown as Me;
  const client = new QueryClient();
  client.setQueryData(ME_KEY, me);
  render(<QueryClientProvider client={client}><SignedIn.Provider value={me.user!}><AccountMenu /></SignedIn.Provider></QueryClientProvider>);
  fireEvent.click(screen.getByRole("button", { name: "Account: Ada" }));
}

describe("account menu", () => {
  it("tells the local administrator how to reset the password, and Escape closes it", () => {
    open("break_glass");
    expect(screen.getByText(/reset-break-glass/)).toBeTruthy();
    fireEvent.keyDown(screen.getByRole("dialog"), { key: "Escape" });
    expect(screen.queryByRole("dialog")).toBeNull();
  });

  it("sends a single sign-on user to their provider", () => {
    open("sso");
    expect(screen.getByRole("dialog").textContent).toContain("Acme ID");
    expect(screen.queryByText(/reset-break-glass/)).toBeNull();
  });
});

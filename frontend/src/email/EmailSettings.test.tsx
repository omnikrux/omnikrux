import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { afterEach, expect, it, vi } from "vitest";
import { cleanup, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { EmailSettings } from "./EmailSettings";

afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

it("Email's tab edits templates and signatures, and points to General for accounts", async () => {
  vi.stubGlobal("fetch", vi.fn(async (url: string) => {
    const body = url.endsWith("/templates") ? { templates: [{ id: 1, name: "Thanks", shortcut: "/ty", body: "Thank you" }] }
      : url.endsWith("/accounts") ? { accounts: [] } : {};
    return { ok: true, status: 200, json: async () => body, text: async () => JSON.stringify(body) } as Response;
  }));
  const general = vi.fn();
  render(<QueryClientProvider client={new QueryClient()}><EmailSettings onOpenGeneral={general} /></QueryClientProvider>);
  expect(await screen.findByText("Thanks")).toBeTruthy();
  await userEvent.click(screen.getByRole("button", { name: "they are in General" }));
  expect(general).toHaveBeenCalledWith("mail-accounts");
  await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
});

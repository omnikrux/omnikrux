import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { afterEach, expect, it, vi } from "vitest";
import { cleanup, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { AliveCard } from "./AliveCard";
import { calls, fakeHub, refusal } from "../../test/fakeHub";

afterEach(() => { cleanup(); vi.unstubAllGlobals(); });
const wrap = () => render(<QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}><AliveCard /></QueryClientProvider>);
const off = { set: false, host: null, last_ok_at: null, last_message: null };

it("not set: saves a pasted address and then shows only its host", async () => {
  let now: unknown = off;
  const f = fakeHub({ "GET /alive": () => now, "PUT /alive": (b: { url: string }) => (now = { set: true, host: "hc.example.com", last_ok_at: null, last_message: null }) });
  wrap();
  await userEvent.type(await screen.findByLabelText(/check address/i), "https://hc.example.com/ping/key");
  await userEvent.click(screen.getByRole("button", { name: "Save address" }));
  expect(await screen.findByText("hc.example.com")).toBeTruthy();
  expect(calls(f, "PUT /alive")[0][1]).toMatchObject({ body: JSON.stringify({ url: "https://hc.example.com/ping/key" }) });
  expect(document.body.textContent).not.toContain("ping/key");
});

it("set: shows the last answer, or the failure, and removes it", async () => {
  let now: unknown = { set: true, host: "hc.example.com", last_ok_at: null, last_message: "Timed out" };
  const f = fakeHub({ "GET /alive": () => now, "PUT /alive": () => (now = off) });
  wrap();
  expect(await screen.findByText(/The last call failed: Timed out/)).toBeTruthy();
  await userEvent.click(screen.getByRole("button", { name: "Remove the address" }));
  await waitFor(() => expect(calls(f, "PUT /alive")).toHaveLength(1));
  expect(await screen.findByLabelText(/check address/i)).toBeTruthy();
});

it("shows the hub's reason when the address is refused", async () => {
  fakeHub({ "GET /alive": off, "PUT /alive": refusal(422, "bad_url", "Use the https:// address the service gave you.") });
  wrap();
  await userEvent.type(await screen.findByLabelText(/check address/i), "http://x.example.com/a");
  await userEvent.click(screen.getByRole("button", { name: "Save address" }));
  expect(await screen.findByText(/Use the https:\/\/ address/)).toBeTruthy();
});

import { QueryClient } from "@tanstack/react-query";
import { afterEach, expect, it, vi } from "vitest";
import { installSessionWatch } from "./sessionWatch";
import { ME_KEY } from "./session";

const original = window.fetch;
afterEach(() => { window.fetch = original; });

it("any 401 from our API asks who is signed in, so the gate shows sign-in", async () => {
  window.fetch = vi.fn(async () => new Response("{}", { status: 401 })) as typeof fetch;
  const client = new QueryClient();
  const spy = vi.spyOn(client, "invalidateQueries");
  installSessionWatch(client);
  await window.fetch("/api/kubernetes/pods");
  expect(spy).toHaveBeenCalledWith({ queryKey: ME_KEY });
});

it("a 401 from outside our API does not", async () => {
  window.fetch = vi.fn(async () => new Response("{}", { status: 401 })) as typeof fetch;
  const client = new QueryClient();
  const spy = vi.spyOn(client, "invalidateQueries");
  installSessionWatch(client);
  await window.fetch("https://example.com/x");
  expect(spy).not.toHaveBeenCalled();
});

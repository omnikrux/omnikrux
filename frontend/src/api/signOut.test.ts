import { QueryClient } from "@tanstack/react-query";
import { afterEach, expect, it, vi } from "vitest";
import { get, put } from "../features/shell/assistant";
import { installSessionWatch } from "./sessionWatch";
import { ME_KEY } from "./session";
import { signOut } from "./signOut";

const KEY = "omnikrux.assistant.conversation";
afterEach(() => { vi.unstubAllGlobals(); localStorage.clear(); put({ proposals: [], detail: null }); });

function seeded() {
  const client = new QueryClient();
  client.setQueryData(["today", "agenda"], { a: 1 });
  client.setQueryData(ME_KEY, { user: { id: "a" } });
  put({ proposals: [{ id: "p", app: "monitoring", kind: "x", title: "t" }] });
  localStorage.setItem(KEY, "c1");
  return client;
}

it("sign-out empties the cache, the prepared changes and the open chat", async () => {
  vi.stubGlobal("fetch", vi.fn(async () => new Response(null, { status: 204 })));
  const client = seeded();
  await signOut(client);
  expect(client.getQueryData(["today", "agenda"])).toBeUndefined();
  expect(get("proposals")).toEqual([]);
  expect(localStorage.getItem(KEY)).toBeNull();
});

it("a different person on the same tab starts clean", async () => {
  const client = new QueryClient();
  installSessionWatch(client);
  client.setQueryData(ME_KEY, { user: { id: "a" } });
  client.setQueryData(["today", "agenda"], { a: 1 });
  localStorage.setItem(KEY, "c1");
  client.setQueryData(ME_KEY, { user: { id: "b" } });
  expect(client.getQueryData(["today", "agenda"])).toBeUndefined();
  expect(localStorage.getItem(KEY)).toBeNull();
});

it("both ways tell the assistant's chat to empty itself", async () => {
  vi.stubGlobal("fetch", vi.fn(async () => new Response(null, { status: 204 })));
  const on = vi.fn();
  window.addEventListener("omnikrux:forget", on);
  await signOut(seeded());
  const client = new QueryClient();
  installSessionWatch(client);
  client.setQueryData(ME_KEY, { user: { id: "a" } });
  client.setQueryData(ME_KEY, { user: { id: "b" } });
  window.removeEventListener("omnikrux:forget", on);
  expect(on).toHaveBeenCalledTimes(2);
});

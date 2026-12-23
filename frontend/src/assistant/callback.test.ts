import { expect, it, vi } from "vitest";

it("takes the sign-in values out of the address bar once, and clears them", async () => {
  vi.resetModules();
  window.location.hash = "#/settings/assistant?code=abc&state=lxyz&client_id=oaiapp_1";
  const { takeSignIn } = await import("./callback");
  expect(window.location.hash).toBe("#/settings/assistant");
  expect(takeSignIn()).toEqual({ state: "lxyz", code: "abc", client_id: "oaiapp_1", error: undefined });
  expect(takeSignIn()).toBeNull();
});

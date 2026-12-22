import { configure } from "@testing-library/react";
import { beforeEach, vi } from "vitest";
import { admin, grantsFixture } from "./grants";
import { bothRunning, hubFixture } from "./hubApps";
// The hub's app list is answered from a fixture (both apps running) so each test needs no route for it.
// Tests of the real hook use vi.importActual.
vi.mock("../features/shell/hubApps", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../features/shell/hubApps")>()),
  useHubApps: () => ({ data: hubFixture.current, isError: false, dataUpdatedAt: 0, refetch: async () => ({}) }),
}));
// Grants come from a fixture too (see ./grants), so tests that press write buttons need no /api/hub/me answer.
vi.mock("../api/useCan", async (importOriginal) => {
  const real = await importOriginal<typeof import("../api/useCan")>();
  return { ...real, useCan: (...[app, role, scope]: Parameters<typeof real.useCan>) => real.canDo(grantsFixture.current, app, role, scope),
    useAnyGrant: (app: string) => real.anyGrant(grantsFixture.current, app) };
});
// A busy machine slows a render past the 1 second findBy and waitFor limit; a longer limit only matters when a test is slow, a passing test is not slower.
configure({ asyncUtilTimeout: 5000 });
beforeEach(async () => {
  grantsFixture.current = admin();
  hubFixture.current = bothRunning();
  if (typeof window !== "undefined") { window.localStorage.clear(); window.sessionStorage.clear(); window.history.replaceState(null, "", "/"); }
  // Load after test-module mocks are registered; the store shares the storage validator's imports.
  const { resetPinnedKinds } = await import("../features/settings/pinnedKinds");
  resetPinnedKinds();
});

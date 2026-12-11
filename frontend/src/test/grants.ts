import type { Grant } from "../api/session";

/** Who is signed in during a test: an admin of Cloud and Monitoring. Tests change `grantsFixture.current` for other people. */
export const admin = (): Grant[] => [{ app: "infra", role: "admin", scope: {} }, { app: "monitoring", role: "admin", scope: {} }];
export const grantsFixture: { current: Grant[] } = { current: admin() };

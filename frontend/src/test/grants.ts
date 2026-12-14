import type { Grant } from "../api/session";

/** Who is signed in during a test: an admin of every app but Compliance, with no role on OmniKrux. Tests change `grantsFixture.current` for other people. */
export const admin = (): Grant[] => ["kubernetes", "infra", "monitoring", "email", "calendar"].map(app => ({ app, role: "admin", scope: {} }));
export const grantsFixture: { current: Grant[] } = { current: admin() };

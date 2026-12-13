import type { Grant } from "../api/session";

/** Who is signed in during a test: an admin of Cloud, Monitoring and Email, with no role on OmniKrux. Tests change `grantsFixture.current` for other people. */
export const admin = (): Grant[] => ["infra", "monitoring", "email"].map(app => ({ app, role: "admin", scope: {} }));
export const grantsFixture: { current: Grant[] } = { current: admin() };

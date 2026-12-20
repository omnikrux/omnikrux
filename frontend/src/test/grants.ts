import type { Grant } from "../api/session";

/** Who is signed in during a test: an admin of every app but Compliance, and a Viewer on OmniKrux (the cloud accounts need it). Tests change `grantsFixture.current` for other people. */
export const admin = (): Grant[] => [
  ...["kubernetes", "infra", "monitoring", "email", "calendar"].map((app): Grant => ({ app, role: "admin", scope: {} })),
  { app: "omnikrux", role: "viewer", scope: {} },
];
export const grantsFixture: { current: Grant[] } = { current: admin() };

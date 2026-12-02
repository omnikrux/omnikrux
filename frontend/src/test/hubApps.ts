import type { HubApp, HubApps } from "../features/shell/hubApps";

/** A hub with both apps running, as on main. Tests change `hubFixture.current` for other states. */
export const hubApp = (id: "kubernetes" | "monitoring" | "calendar", over: Partial<HubApp> = {}): HubApp => ({
  id, title: id === "kubernetes" ? "Kubernetes" : id === "calendar" ? "Calendar" : "Monitoring", version: "0.1.0", needs_hub: "0.1.0", state: "running",
  last_answer_at: new Date().toISOString(), ui_entry: `/apps/${id}/entry.js`, ...over,
});
export const bothRunning = (): HubApps => ({ hub: { version: "0.1.0" }, apps: [hubApp("kubernetes"), hubApp("monitoring")], available: [] });
export const hubFixture: { current: HubApps | undefined } = { current: bothRunning() };

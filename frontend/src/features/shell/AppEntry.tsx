import { Component, Suspense, lazy, useState, type ComponentType, type ReactNode } from "react";
import type { HubApp } from "./hubApps";
import { AppStop } from "./AppStop";
import d from "../dock/Dock.module.css";
import { runRetryLoads } from "./retries";

/** The default export of an app's entry.js: the component the shell renders for it. */
export type Entry = ComponentType<any>;
const loads = new Map<string, Entry>();
// Dev server and tests have no /apps/<id>/entry.js: the app's source entry stands in. In a build the
// branch is removed, so the hub never holds an app's modules.
type Module = { default: Entry; settings?: Entry };
const sources: Record<string, () => Promise<Module>> = import.meta.env.DEV ? {
  kubernetes: () => import("../../apps/kubernetes/entry") as never,
  monitoring: () => import("../../apps/monitoring/entry") as never,
  email: () => import("../../apps/email/entry") as never,
  calendar: () => import("../../apps/calendar/entry") as never,
  infra: () => import("../../apps/infra/entry") as never,
  compliance: () => import("../../apps/compliance/entry") as never,
  secops: () => import("../../apps/secops/entry") as never,
  assistant: () => import("../../apps/assistant/entry") as never,
  agents: () => import("../../apps/agents/entry") as never,
} : {};

const keyOf = (app: HubApp) => `${app.ui_entry}?v=${encodeURIComponent(app.version)}`;
const NoSettings: Entry = () => null;
const module_ = (app: HubApp): Promise<Module> => sources[app.id] ? sources[app.id]() : app.ui_entry.startsWith(`/apps/${app.id}/`) ? import(/* @vite-ignore */ keyOf(app)) as Promise<Module> : Promise.reject(new Error("The hub gave an entry outside the app's own folder."));
function load(app: HubApp, part: "default" | "settings" = "default"): Entry {
  const key = part === "default" ? keyOf(app) : `${keyOf(app)}#${part}`;
  let component = loads.get(key);
  if (!component) {
    // An app without a `settings` export has only its hub-side settings.
    component = lazy(() => module_(app).then(m => ({ default: part === "settings" ? m.settings ?? NoSettings : m.default })));
    loads.set(key, component);
  }
  return component;
}
/** Forget a failed load so Try again asks the network again. */
export const forgetEntry = (app: HubApp) => { runRetryLoads(); loads.delete(keyOf(app)); loads.delete(`${keyOf(app)}#settings`); };

class LoadBoundary extends Component<{ app: HubApp; what?: string; onRetry(): void; children: ReactNode }, { failed: boolean }> {
  state = { failed: false };
  static getDerivedStateFromError() { return { failed: true }; }
  render() {
    const { app, what = "screens", onRetry, children } = this.props;
    if (!this.state.failed) return children;
    return <AppStop title={`${app.title}'s ${what} did not load`} onRetry={() => { forgetEntry(app); this.setState({ failed: false }); onRetry(); }}
      text={`${app.title}'s ${what} did not load. Check your connection, then try again.`} />;
  }
}

/** Loads the app's UI when it is shown; `render` receives the entry's component. */
export function AppEntry({ app, onRetry, render }: { app: HubApp; onRetry(): void; render: (Entry: Entry) => ReactNode }) {
  return <LoadBoundary key={keyOf(app)} app={app} onRetry={onRetry}>
    <Suspense fallback={<p className={d.hint} role="status">{`Loading ${app.title}…`}</p>}>{render(load(app))}</Suspense>
  </LoadBoundary>;
}

/** The app's own settings (the entry's `settings` export), loaded like its screens; nothing for an app without one. */
export function AppSettingsEntry({ app, render }: { app: HubApp; render: (Settings: Entry) => ReactNode }) {
  const [attempt, setAttempt] = useState(0);
  return <LoadBoundary key={`${keyOf(app)}-${attempt}`} app={app} what="settings" onRetry={() => setAttempt(n => n + 1)}>
    <Suspense fallback={<p className={d.hint} role="status">{`Loading ${app.title} settings…`}</p>}>{render(load(app, "settings"))}</Suspense>
  </LoadBoundary>;
}

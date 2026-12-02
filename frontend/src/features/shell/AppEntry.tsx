import { Component, Suspense, lazy, type ComponentType, type ReactNode } from "react";
import type { HubApp } from "./hubApps";
import { AppStop } from "./AppStop";
import d from "../dock/Dock.module.css";

/** The default export of an app's entry.js: the component the shell renders for it. */
export type Entry = ComponentType<any>;
const loads = new Map<string, Entry>();
// Dev server and tests have no /apps/<id>/entry.js: the app's source entry stands in. In a build the
// branch is removed, so the hub never holds an app's modules.
const sources: Record<string, () => Promise<{ default: Entry }>> = import.meta.env.DEV ? {
  kubernetes: () => import("../../apps/kubernetes/entry") as never,
  monitoring: () => import("../../apps/monitoring/entry") as never,
  email: () => import("../../apps/email/entry") as never,
  calendar: () => import("../../apps/calendar/entry") as never,
} : {};

const keyOf = (app: HubApp) => `${app.ui_entry}?v=${encodeURIComponent(app.version)}`;
function load(app: HubApp): Entry {
  const key = keyOf(app);
  let component = loads.get(key);
  if (!component) {
    component = lazy(() => (sources[app.id] ? sources[app.id]() : app.ui_entry.startsWith(`/apps/${app.id}/`) ? import(/* @vite-ignore */ key) as Promise<{ default: Entry }> : Promise.reject(new Error("The hub gave an entry outside the app's own folder."))));
    loads.set(key, component);
  }
  return component;
}
/** Forget a failed load so Try again asks the network again. */
export const forgetEntry = (app: HubApp) => void loads.delete(keyOf(app));

class LoadBoundary extends Component<{ app: HubApp; onRetry(): void; children: ReactNode }, { failed: boolean }> {
  state = { failed: false };
  static getDerivedStateFromError() { return { failed: true }; }
  render() {
    const { app, onRetry, children } = this.props;
    if (!this.state.failed) return children;
    return <AppStop title={`${app.title}'s screens did not load`} onRetry={() => { forgetEntry(app); this.setState({ failed: false }); onRetry(); }}
      text={`${app.title}'s screens did not load. Check your connection, then try again.`} />;
  }
}

/** Loads the app's UI when it is shown; `render` receives the entry's component. */
export function AppEntry({ app, onRetry, render }: { app: HubApp; onRetry(): void; render: (Entry: Entry) => ReactNode }) {
  return <LoadBoundary key={keyOf(app)} app={app} onRetry={onRetry}>
    <Suspense fallback={<p className={d.hint} role="status">{`Loading ${app.title}…`}</p>}>{render(load(app))}</Suspense>
  </LoadBoundary>;
}

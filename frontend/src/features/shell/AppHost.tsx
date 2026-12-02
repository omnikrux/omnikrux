import type { ReactNode } from "react";
import { AppEntry, type Entry } from "./AppEntry";
import { AppStop } from "./AppStop";
import type { HubApp } from "./hubApps";

/**
 * Shows one app: its UI when it runs, else the full-page reason. `down` is set when a call answered
 * "app not responding" before the hub's own list caught up.
 */
export function AppHost({ app, hubVersion, down, onRetry, onSettings, render }: {
  app: HubApp; hubVersion: string; down: boolean; onRetry(): void; onSettings(): void;
  render: (Entry: Entry) => ReactNode;
}) {
  if (app.state === "needs_newer_hub") {
    return <AppStop title={`${app.title} needs a newer hub`} onSettings={onSettings}
      text={`${app.id}-v${app.version} needs hub ${app.needs_hub} or newer, and this hub is ${hubVersion}. Update the hub image to load it.`} />;
  }
  if (app.state === "not_responding" || down) {
    const at = new Date(app.last_answer_at);
    const last = app.state === "not_responding" && !Number.isNaN(at.getTime()) ? ` The hub last reached the ${app.title} container at ${at.toLocaleTimeString([], { hour12: false })}.` : "";
    return <AppStop title={`${app.title} is not responding`} onRetry={onRetry} onSettings={onSettings}
      text={`${last.trim()} Nothing is shown until it answers again. Check that the container is running, then try again.`.trim()} />;
  }
  return <AppEntry app={app} onRetry={onRetry} render={render} />;
}

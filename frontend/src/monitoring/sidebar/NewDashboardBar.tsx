import { NEEDS_OPERATOR } from "../needsOperator";
import { useId } from "react";
import k from "../../features/chrome/key.module.css";
import type { Owner } from "../dashboards/create/currentOwner";
import s from "./Sidebar.module.css";

export const IMPORT_TITLE = "Import dashboards (I)";

/**
 * The L1 bar: New dashboard (N), Import (I), and a line saying where a new dashboard goes. With no
 * project yet there is nowhere for one to go, so New dashboard stays off; Import stays on (a
 * Grafana import can still go into a group, and the Import page explains the rest).
 */
export function NewDashboardBar({ owner, loaded, hasProjects, readOnly = false, onNew, onImport }: {
  /** The project or group the open page is about (`pageOwner`); null: picked in the dialog. */
  owner: Owner | null;
  /** The projects and groups have been read. */
  loaded: boolean;
  hasProjects: boolean;
  /** A Viewer: both buttons stay, off, with the reason. */
  readOnly?: boolean;
  onNew(from: HTMLElement): void;
  /** Opens Import for `owner` (none: picked there); `newTab` on Ctrl+click. */
  onImport(newTab: boolean): void;
}) {
  const note = useId();
  const off = !loaded || !hasProjects || readOnly;
  const line = readOnly ? NEEDS_OPERATOR : !loaded ? null
    : !hasProjects ? "Set up a project first."
    : owner ? <>New dashboards go to <b className={s.footOwner}>{owner.name}</b></>
    : "Pick where it goes when you create it.";
  return (
    <div className={s.foot}>
      <div className={s.l1}>
        <button type="button" className={s.newDashboard} aria-disabled={off || undefined} aria-describedby={note} aria-keyshortcuts="n"
          onClick={(e) => { if (!off) onNew(e.currentTarget); }}>
          <span className={s.newIcon} aria-hidden="true">+</span>
          New dashboard
          <span className={`${k.k} ${s.newKey}`} aria-hidden="true">N</span>
        </button>
        <button type="button" className={s.importButton} aria-label="Import" title={readOnly ? NEEDS_OPERATOR : IMPORT_TITLE} aria-keyshortcuts="i"
          aria-disabled={readOnly || undefined} onClick={(e) => { if (!readOnly) onImport(e.ctrlKey || e.metaKey); }}>
          <svg viewBox="0 0 16 16" aria-hidden="true"><path d="M8 2.5v7.5M4.75 7 8 10.25 11.25 7M3 13.5h10" /></svg>
        </button>
      </div>
      <p id={note} className={s.footNote} data-new-dashboard-note="" title={owner && hasProjects && loaded ? `New dashboards go to ${owner.name}` : undefined}>{line}</p>
    </div>
  );
}

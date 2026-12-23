// The dashboard's header, one row: where it lives and its title, its views, the time range,
// refreshing, Edit (or Copy to edit) and More actions; in edit mode, Undo, Discard and Save
// dashboard, and the title becomes a field (inside the same h1, so the page's landings still work).
import { useCallback, useEffect, useId, useLayoutEffect, useRef, useState, type KeyboardEvent, type MouseEvent, type ReactNode, type RefObject } from "react";
import { escapeCloses } from "../../focus";
import { NEEDS_OPERATOR } from "../../needsOperator";
import { closesOnLeave, menuKeys, POPUP, useCloseOutside } from "./popover";
import s from "./DashboardPage.module.css";

export type DashboardTab = "dashboard" | "json" | "versions";
export const TAB_LABELS: Record<DashboardTab, string> = { dashboard: "Dashboard", json: "JSON", versions: "Versions" };

export interface MenuAction {
  label: string;
  /** Absent: shown, but not available yet. */
  onSelect?(): void;
  danger?: boolean;
}

/**
 * A ⋯ button and its menu (the header's More actions, a tile's Panel actions). Esc goes back to
 * the button; choosing an item closes the menu first, so the item may send the keyboard elsewhere.
 */
export function ActionsMenu({ actions, buttonRef, label = "More actions", className, tabIndex, returnTo, note }: {
  actions: MenuAction[];
  /** One quiet line under the items (why some are missing). */
  note?: string;
  buttonRef?: RefObject<HTMLButtonElement | null>;
  label?: string;
  /** The button's look; the header's ⋯ otherwise. */
  className?: string;
  /** -1 on a tile: the tile is the Tab stop, and its keys do the same. */
  tabIndex?: number;
  /** Where the keyboard goes back to when the menu closes (a tile: its keys work at once); the button otherwise. */
  returnTo?(): void;
}) {
  const own = useRef<HTMLButtonElement>(null);
  const button = buttonRef ?? own;
  const root = useRef<HTMLDivElement>(null);
  const menu = useRef<HTMLDivElement>(null);
  const [open, setOpen] = useState(false);
  const close = useCallback((restore: boolean) => {
    setOpen(false);
    if (!restore) return;
    if (returnTo) returnTo();
    else button.current?.focus();
  }, [button, returnTo]);
  const closeQuietly = useCallback(() => close(false), [close]);
  useCloseOutside(open, root, closeQuietly);
  useLayoutEffect(() => {
    if (open) menu.current?.querySelector<HTMLElement>('[role="menuitem"]')?.focus();
  }, [open]);
  return (
    <div ref={root} className={s.popAnchor}>
      <button ref={button} type="button" className={className ?? s.iconButton} tabIndex={tabIndex} aria-label={label} aria-haspopup="menu" aria-expanded={open}
        onClick={() => (open ? close(true) : setOpen(true))}>
        <span aria-hidden="true">⋯</span>
      </button>
      {open && (
        <div {...POPUP} className={`${s.popup} ${s.popupEnd}`} onKeyDown={escapeCloses(() => close(true))} onBlur={closesOnLeave(closeQuietly)}>
          <div ref={menu} role="menu" aria-label={label} className={s.menu} onKeyDown={menuKeys}>
            {actions.map((a) => (
              <button key={a.label} type="button" role="menuitem" tabIndex={-1} className={s.menuItem}
                data-danger={a.danger || undefined} aria-disabled={a.onSelect ? undefined : true}
                onClick={() => { if (!a.onSelect) return; close(true); a.onSelect(); }}>
                {a.label}
              </button>
            ))}
          </div>
          {note && <p className={s.menuNote}>{note}</p>}
        </div>
      )}
    </div>
  );
}

interface Props {
  title: string;
  titleId: string;
  titleRef: RefObject<HTMLHeadingElement | null>;
  ownerName: string;
  onOwner(e: MouseEvent<HTMLAnchorElement>): void;
  readyMade: boolean;
  /** False: no access to change it, so no Edit or Copy to edit. */
  canEdit?: boolean;
  tabs: DashboardTab[];
  tab: DashboardTab;
  tabIds: (tab: DashboardTab) => { tab: string; panel: string };
  onTab(tab: DashboardTab): void;
  tabRefs: RefObject<Partial<Record<DashboardTab, HTMLButtonElement | null>>>;
  timeControl: ReactNode;
  refreshControl: ReactNode;
  editRef: RefObject<HTMLButtonElement | null>;
  /** Edit (a saved dashboard) or Copy to edit (a ready-made view); absent: not available yet. */
  onEdit?(): void;
  moreRef: RefObject<HTMLButtonElement | null>;
  actions: MenuAction[];
  /** After the title, such as the Editing pill. */
  badge?: ReactNode;
  /** Edit mode: these replace Edit and More actions. */
  editControls?: ReactNode;
  /** Right after the title in Tab order (an offered draft); it draws on its own row. */
  afterTitle?: ReactNode;
  /** Edit mode: the title is a field (the draft's), with why it can't stay as typed. */
  titleField?: TitleField;
}

export interface TitleField {
  value: string;
  onChange(title: string): void;
  inputRef: RefObject<HTMLInputElement | null>;
  /** Said under the field (a blank title, a change refused while the JSON doesn't apply); null: none. */
  problem: string | null;
}

/** The dashboard's title as a field, sized to its text and drawn like the heading. */
function TitleInput({ field, problemId }: { field: TitleField; problemId: string }) {
  return (
    <input ref={field.inputRef} className={s.titleInput} aria-label="Dashboard title" maxLength={120} value={field.value}
      size={Math.max(8, [...field.value].length + 1)} spellCheck={false}
      aria-invalid={field.problem !== null || undefined} aria-describedby={field.problem !== null ? problemId : undefined}
      onChange={(e) => field.onChange(e.target.value)} />
  );
}

const COPY_HINT = "Couldn't copy. Copy the address from the address bar instead.";

/** The old way, for a page without the clipboard API (plain http on a LAN): a hidden field, selected and copied. */
function copyByCommand(text: string): boolean {
  const field = document.createElement("textarea");
  field.value = text;
  field.setAttribute("readonly", "");
  field.style.position = "fixed";
  field.style.opacity = "0";
  document.body.appendChild(field);
  field.select();
  try { return document.execCommand("copy"); } catch { return false; } finally { field.remove(); }
}

/** Copies the address of the dashboard as it is now to the clipboard (never a download); true when it worked. */
export async function copyAddress(): Promise<boolean> {
  const clipboard = typeof navigator !== "undefined" ? navigator.clipboard : undefined;
  if (!clipboard) return copyByCommand(location.href);
  try { await clipboard.writeText(location.href); return true; } catch { return copyByCommand(location.href); }
}

/** The Copy link button: the address of the dashboard as it is now (range, refresh and variables included). */
export function CopyLink({ title = "Copy a link to this dashboard with its time range, refresh and variables" }: { title?: string }) {
  const [state, setState] = useState<"idle" | "copied" | "failed">("idle");
  const timer = useRef<ReturnType<typeof setTimeout> | null>(null);
  useEffect(() => () => { if (timer.current !== null) clearTimeout(timer.current); }, []);
  const say = (next: "copied" | "failed") => {
    setState(next);
    if (timer.current !== null) clearTimeout(timer.current);
    timer.current = setTimeout(() => setState("idle"), next === "failed" ? 6000 : 1500);
  };
  const copy = () => { void copyAddress().then((ok) => say(ok ? "copied" : "failed")); };
  return (
    <>
      <button type="button" className={`${s.edit} ${s.copyLink}`} onClick={copy}
        title={title}>
        Copy link
      </button>
      {/* Beside the button, not inside its name, so a screen reader announces the result. */}
      <span role="status" className={s.copyNote} data-tone={state === "failed" ? "warn" : undefined}>
        {state === "copied" ? "Link copied" : state === "failed" ? COPY_HINT : ""}
      </span>
    </>
  );
}

export function DashboardHeader(p: Props) {
  const problemId = useId();
  const field = p.titleField;
  // On a phone the edit bar keeps Save dashboard and one More button; the rest wait in this sheet.
  const [sheet, setSheet] = useState(false);
  const sheetButton = useRef<HTMLButtonElement>(null);
  // Arrow keys move between the views, like any tab list; Home and End go to the ends.
  const onTabKey = (e: KeyboardEvent<HTMLDivElement>) => {
    const at = p.tabs.indexOf(p.tab);
    const next = e.key === "ArrowRight" ? p.tabs[(at + 1) % p.tabs.length]
      : e.key === "ArrowLeft" ? p.tabs[(at - 1 + p.tabs.length) % p.tabs.length]
      : e.key === "Home" ? p.tabs[0] : e.key === "End" ? p.tabs[p.tabs.length - 1] : null;
    if (!next) return;
    e.preventDefault();
    p.onTab(next);
  };
  // Edit mode's controls come right after the title (row 1), so the keyboard reaches them before
  // the views (row 2). Viewing, they come last, after the views, as drawn. The views keep their
  // place in both, so switching modes never remounts them.
  const editing = p.editControls !== undefined;
  useEffect(() => { if (!editing) setSheet(false); }, [editing]);
  const controls = (
    <div className={s.controls} onKeyDown={(e) => { if (e.key === "Escape" && sheet) { e.stopPropagation(); setSheet(false); sheetButton.current?.focus(); } }}>
      {p.timeControl}
      {p.refreshControl}
      {p.editControls !== undefined && (
        <button ref={sheetButton} type="button" className={s.sheetButton} aria-expanded={sheet} aria-label="More controls"
          onClick={() => setSheet((v) => !v)}>
          <span aria-hidden="true">…</span>
        </button>
      )}
      {p.editControls ?? (
        <>
          <CopyLink />
          <button ref={p.editRef} type="button" className={s.edit} aria-keyshortcuts={p.readyMade || p.canEdit === false ? undefined : "e"}
            aria-disabled={p.onEdit && p.canEdit !== false ? undefined : true} title={p.canEdit === false ? NEEDS_OPERATOR : undefined}
            onClick={() => { if (p.canEdit !== false) p.onEdit?.(); }}>
            {p.readyMade ? "Copy to edit" : "Edit"}
          </button>
          <ActionsMenu actions={p.actions} buttonRef={p.moreRef} note={p.canEdit === false ? NEEDS_OPERATOR : undefined} />
        </>
      )}
    </div>
  );
  return (
    <header className={s.header} data-editing={editing ? "" : undefined} data-sheet={editing && sheet ? "" : undefined}>
      <div className={s.heading}>
        <p className={s.crumb}>
          <a href="#" className={s.owner} title={p.ownerName} onClick={(e) => { e.preventDefault(); p.onOwner(e); }}>{p.ownerName}</a>
          <span className={s.slash} aria-hidden="true">/</span>
        </p>
        <h1 id={p.titleId} ref={p.titleRef} tabIndex={-1} className={s.title} title={p.titleField ? undefined : p.title}
          data-editing={p.titleField ? "" : undefined}>
          {field ? <TitleInput field={field} problemId={problemId} /> : p.title}
        </h1>
        {p.readyMade && <span className={s.readyTag}>Ready-made</span>}
        {p.badge}
      </div>
      {editing && controls}
      {field && field.problem !== null && <p id={problemId} className={s.titleProblem}>{field.problem}</p>}
      {p.afterTitle}
      <div role="tablist" aria-label="Dashboard views" className={s.tabs} onKeyDown={onTabKey}>
        {p.tabs.map((t, i) => {
          const ids = p.tabIds(t);
          const on = t === p.tab;
          return (
            <button key={t} ref={(el) => { p.tabRefs.current[t] = el; }} id={ids.tab} type="button" role="tab" aria-selected={on}
              aria-controls={on ? ids.panel : undefined} tabIndex={on ? 0 : -1} aria-keyshortcuts={String(i + 1)}
              className={s.tab} onClick={() => p.onTab(t)}>
              {TAB_LABELS[t]}
            </button>
          );
        })}
      </div>
      {!editing && controls}
    </header>
  );
}

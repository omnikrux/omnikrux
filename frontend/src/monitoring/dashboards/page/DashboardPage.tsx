// A dashboard: header, Updated line, ready-made note, variables and the panel grid; the JSON tab
// (the document, edited live) and, for a saved dashboard, the Versions tab. Edit turns the grid
// into tiles and the header into Discard and Save dashboard (edit mode, kept per workspace tab).
// Time, variables, auto-refresh and the view tab live in the tab's view (replace navigations).
// "+ Add panel" (and `a`) open Add panel's search; what it adds goes into the edit draft. The
// suggestions column and Add panel share one suggestion source, read only while either is open.
// A link to a panel (`panel`) scrolls to it and flashes it; `editAlert` opens edit mode on that
// panel's Alert tab. A panel's alert badge and its Alert tab open the rule on the Alerts page.
// In edit mode the title is a field (Rename… opens edit mode there) and the workspace tab follows
// it; Undo and Ctrl+Z (outside text fields) step back through the session's changes. A saved copy
// of a ready-made view whose view changed since offers the newer version (`ReadyUpdateNote`): one
// draft edit, which Undo or Discard takes back, and whose save tells the server which version it took.
// When every panel that ran answered unreachable, one banner says so above the panels (which then
// name only their state) and auto-refresh waits until Try again, a new range or value, or an answer.
import { useCan } from "../../../api/useCan";
import { clockText } from "../../clockText";
import { MadeBy } from "../../MadeBy";
import { copyAddress } from "./DashboardHeader";
import { useCallback, useEffect, useId, useLayoutEffect, useMemo, useRef, useState, type MouseEvent, type RefObject } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { failure } from "../../../api/http";
import { isEditable, pressed } from "../../../features/chrome/shortcuts";
import { AddPanelSearch } from "../../build/AddPanelSearch";
import { useFlyIn } from "../../build/flyIn";
import { RailLayout, SuggestionsRail, type RailFocusRequest } from "../../build/SuggestionsRail";
import { useSuggestions } from "../../build/useSuggestions";
import { useToolReviews } from "../../alerts/reviews/useToolReviews";
import { focusMainFrom } from "../../focus";
import type { MonitoringPageProps } from "../../MonitoringApp";
import { Gone, keyboardIsFree } from "../../pages/Gone";
import { MONITORING_HOME, type MonitoringView } from "../../shell/tabState";
import { refreshAfterDashboardChange, useDashboard, useReadyMade, useReadyUpdate, type DashboardOut, type DashboardRequestError, type ReadyUpdateSave } from "../api";
import { useMonitoringTree } from "../../api/hooks";
import { takenTitle, titleTakenWords } from "../create/currentOwner";
import { focusHeadingOnArrival, forgetArrival, openMade, peekArrival, useCopyToEdit } from "../create/arrival";
import { CopyDashboardDialog } from "../create/CopyDashboardDialog";
import { DeleteDashboardDialog } from "../create/DeleteDashboardDialog";
import type { VarValue } from "../interpolate";
import type { NewPanel } from "../layout";
import type { DashboardSpec, RefreshSpec, TimeSpec, VariableSpec } from "../schema";
import { VariablesDialog } from "../editor/VariablesDialog";
import { DashboardGrid, type GridControls } from "../grid/DashboardGrid";
import { usePrefersReducedMotion } from "../motion";
import { DiscardDialog, EditControls, EditingPill, EditNotice, RemovedNote } from "../editor/EditBar";
import { canUndo, changedPanelIds, hasUnsavedWork, isDraftEdit, JSON_FIRST, reservedIds, type EditingState, type EditorAction, type EditorState } from "../editor/editorState";
import { sameJson } from "../sameJson";
import { SaveConflict } from "../editor/SaveConflict";
import { editSessions, JSON_SAVE_REFUSED, useDashboardEditor } from "../editor/useDashboardEditor";
import { DraftBanner, DraftsOffNotice, EditedElsewhere } from "../drafts/DraftBanner";
import { forgetSession, readyInDraft, useDraftOffer } from "../drafts/useDraft";
import { readDraft, removeDraft, type StoredDraft } from "../drafts/draftStore";
import { JsonTab, ReadyMadeJson } from "../json/JsonTab";
import { VersionsTab } from "../versions/VersionsTab";
import { useOrigin } from "../../transfer/api";
import { ExportLine, useExport } from "../../transfer/ExportButton";
import { OriginLine } from "../../transfer/OriginLine";
import { UPDATE_REFUSED, UpdateFromSourceDialog, updatedWords } from "../../transfer/UpdateFromSourceDialog";
import e from "../editor/EditBar.module.css";
import { DashboardHeader, type DashboardTab, type MenuAction } from "./DashboardHeader";
import { pageLetter } from "./keys";
import { laterDigest, READY_REMOVED, ReadyUpdateNote, rememberLater, SAVE_FIRST } from "./ReadyUpdateNote";
import { RefreshControl } from "./RefreshControl";
import { MIN_ZOOM_SECONDS, ZoomContext, zoomedOut, zoomedTime, type Zoom } from "../zoom";
import { TimeRangePicker } from "./TimeRangePicker";
import { PROJECTS_VAR, useDashboardContext, usePanelStatus, type DashboardViewState, type PanelStatusStore } from "./useDashboardContext";
import { VariablesBar } from "./VariablesBar";
import s from "./DashboardPage.module.css";

/** A phone-wide window (the header's menu then carries Refresh, Copy link and Edit). */
function usePhone(): boolean {
  const query = "(max-width: 719px)";
  const [on, setOn] = useState(() => typeof matchMedia === "function" && matchMedia(query).matches);
  useEffect(() => {
    if (typeof matchMedia !== "function") return;
    const m = matchMedia(query);
    const change = () => setOn(m.matches);
    m.addEventListener("change", change);
    return () => m.removeEventListener("change", change);
  }, []);
  return on;
}

/** The keyboard is nowhere: on <body>, or on something that just went away. */
const focusLost = () => { const a = document.activeElement; return a === null || a === document.body || !a.isConnected; };

/** When the data was last read: the oldest panel read of the current set, or Updating… while any loads. */
function UpdatedLine({ status }: { status: PanelStatusStore }) {
  const { updatedAt, updating } = usePanelStatus(status);
  const text = updating ? "Updating…" : updatedAt !== null ? `Read ${clockText(updatedAt)}` : null;
  return <span className={s.updated} data-updating={updating || undefined}>{text}</span>;
}

/**
 * Under a ready-made view's header: where it comes from, and what its project's Prometheus lacks.
 * `quiet`: no source answers, and the banner says so once; the notes (read from the same gone
 * tools, often in the same words) wait until a source answers again.
 */
function ReadyNote({ dashboard, quiet }: { dashboard: DashboardOut; quiet: boolean }) {
  const ready = useReadyMade(dashboard.owner_id);
  const notes = quiet ? [] : (ready.data?.find((r) => r.id === dashboard.id)?.notes ?? []);
  const tool = dashboard.id.endsWith(":logs") ? "Loki" : "Prometheus";
  return (
    <div className={s.readyNote}>
      <p className={s.readyLine}>Ready-made views are generated from what {dashboard.owner_name}'s {tool} has. Copy one to change it.</p>
      {notes.map((n) => <p key={n} className={s.readyLine}>{n}</p>)}
    </div>
  );
}

/**
 * A background re-read of the dashboard failed (window focus, after a save, after a refused save)
 * while the page already shows it: the page and any edit session stay, and this says why in place.
 */
export interface RereadFailure {
  error: DashboardRequestError;
  retrying: boolean;
  retry(): void;
}

/** Said above the tabs while the dashboard couldn't be read again; the page shows it as last read. */
function RereadNotice({ failed, buttonRef }: { failed: RereadFailure; buttonRef: RefObject<HTMLButtonElement | null> }) {
  if (failed.error.code === "not_found") {
    return (
      <div className={e.notice} data-kind="reread" role="alert">
        <p className={e.noticeLine}>This dashboard was deleted somewhere else. You see the last copy, and it can't be saved here.</p>
      </div>
    );
  }
  return (
    <div className={e.notice} data-kind="reread" role="alert">
      <p className={e.noticeLine}>Couldn't read this dashboard again, so it shows as last read. {failure(failed.error, "try again")}</p>
      <button ref={buttonRef} type="button" className={e.noticeAction} aria-disabled={failed.retrying || undefined}
        onClick={() => { if (!failed.retrying) failed.retry(); }}>
        {failed.retrying ? "Trying again…" : "Try again"}
      </button>
    </div>
  );
}

/** Said once when no source of the dashboard answers (D-d); each panel then names only its state. */
export const SOURCES_DOWN = "No source of this dashboard answers, so its panels can't be read.";

/**
 * Above the panels while every panel that ran answered unreachable: why (the first panel's words),
 * and Try again, which runs every panel and keeps the keyboard. Auto-refresh waits meanwhile.
 */
function SourcesDownBanner({ problem, onRetry, buttonRef }: { problem: string; onRetry(): void; buttonRef: RefObject<HTMLButtonElement | null> }) {
  return (
    <div className={s.sourcesDown} role="alert" data-sources-down="">
      <div className={s.sourcesDownText}>
        <p className={s.sourcesDownLine}>{SOURCES_DOWN}</p>
        {problem && <p className={s.sourcesDownReason}>{problem}</p>}
      </div>
      <button ref={buttonRef} type="button" className={s.retry} onClick={onRetry}>Try again</button>
    </div>
  );
}

/** The ready-made update this session applied (see `readyApplied`). */
type ReadyApplied = { before: DashboardSpec; save: ReadyUpdateSave; kept: boolean };
/** Whether the applied update is still in the draft `st`. */
const inDraft = (st: EditingState, applied: ReadyApplied) => applied.kept || st.past.includes(applied.before);

/** Under the title field when it can't stay as typed. */
const TITLE_BLANK ="Give the dashboard a title.";
/** How long the note about a removed panel stays (the next edit takes it away sooner). */
const REMOVED_NOTE_MS = 10_000;
/** How long "Saved …" stays. */
const SAVED_NOTE_MS = 4000;

function DashboardScreen({ view, tabId, dashboard, reread, nav, openInNewTab, activateTab, setTabTitle }: MonitoringPageProps & {
  view: DashboardViewState;
  dashboard: DashboardOut;
  reread: RereadFailure | null;
}) {
  const ready = dashboard.ready_made;
  const editButton = useRef<HTMLButtonElement>(null);
  const saveButton = useRef<HTMLButtonElement>(null);
  /**
   * The ready-made update this session applied: the draft it replaced, and what its save sends.
   * It stands while that draft is still among undo's steps, and for good (`kept`) once later steps
   * pushed it out of them (Undo can't reach it any more). Undo past it, or Discard, takes it back.
   */
  const [readyApplied, setReadyApplied] = useState<ReadyApplied | null>(null);
  const readyAppliedRef = useRef(readyApplied);
  readyAppliedRef.current = readyApplied;
  // A save's cluster reviews open over the saved dashboard; the keyboard comes back to Edit after.
  const editor = useDashboardEditor(dashboard.id, tabId, {
    reviewFocus: (stillEditing) => (stillEditing ? saveButton.current : editButton.current),
    readyFor: (st) => {
      const applied = readyAppliedRef.current;
      return applied !== null && inDraft(st, applied) ? applied.save : null;
    },
  });
  const editing = editor.state.mode === "edit" ? editor.state : null;
  const operator = useCan("monitoring", "operator");
  // In edit mode the page shows the draft; the saved document otherwise.
  const spec = editing ? editing.draft : dashboard.spec;
  const ctx = useDashboardContext(view, spec, dashboard.owner_kind, dashboard.owner_id);
  // Ready-made views have no versions (their ids answer 404 there).
  const tabs: DashboardTab[] = ready ? ["dashboard", "json"] : ["dashboard", "json", "versions"];
  const tab: DashboardTab = view.tab && tabs.includes(view.tab) ? view.tab : "dashboard";

  const base = useId();
  const titleId = `${base}-title`;
  const tabIds = useCallback((t: DashboardTab) => ({ tab: `${base}-tab-${t}`, panel: `${base}-panel-${t}` }), [base]);
  const title = useRef<HTMLHeadingElement>(null);
  const titleInput = useRef<HTMLInputElement>(null);
  const tabRefs = useRef<Partial<Record<DashboardTab, HTMLButtonElement | null>>>({});
  const timeButton = useRef<HTMLButtonElement>(null);
  const refreshButton = useRef<HTMLButtonElement>(null);
  const moreButton = useRef<HTMLButtonElement>(null);
  const discardButton = useRef<HTMLButtonElement>(null);
  const page = useRef<HTMLElement>(null);
  const [timeOpen, setTimeOpen] = useState(false);
  const variablesButton = useRef<HTMLButtonElement>(null);
  const [askVariables, setAskVariables] = useState(false);
  /** Asking before Discard drops changes; the keyboard goes back to the Discard it came from. */
  const [askDiscard, setAskDiscard] = useState<RefObject<HTMLButtonElement | null> | null>(null);
  /** The JSON tab's typing that hasn't paused yet: Save and Discard apply it first. */
  const flushJson = useRef<(() => EditorState | null) | null>(null);

  // A draft left behind (a reload, Browser Back, Keep draft and leave) is offered back when the
  // page opens without a live session; not while another tab has unsaved changes to this dashboard.
  const offer = useDraftOffer(dashboard.id, operator && !ready && editor.state.mode === "view"
    && ![...editSessions.values()].some((x) => x.mode === "edit" && x.dashboardId === dashboard.id && hasUnsavedWork(x)));
  // Editing replaces the offer: the stored draft became the session's, or new changes replace it.
  const { dismiss: dismissOffer } = offer;
  useEffect(() => { if (editing) dismissOffer(); }, [editing, dismissOffer]);

  // One edit session per dashboard in this window: another tab already editing it is where to go.
  const [elsewhere, setElsewhere] = useState<string | null>(null);
  const goElsewhere = useRef<HTMLButtonElement>(null);
  const editingTab = () => {
    for (const [t, x] of editSessions) if (t !== tabId && x.mode === "edit" && x.dashboardId === dashboard.id) return t;
    return null;
  };
  /**
   * Edit, or Restore draft: a stored draft is where editing starts (Discard draft starts afresh).
   * Its base stays the version it started from, so a save over a newer one is reviewed first.
   * False: another tab of this window edits it, and the page says so.
   */
  const startEditing = (offered: StoredDraft | null): boolean => {
    if (!operator) return false;
    const other = editingTab();
    setElsewhere(other);
    if (other) return false;
    const d = readDraft(dashboard.id) ?? offered;
    if (d) editor.restore(d, dashboard.spec, dashboard.owner_kind);
    else editor.dispatch({ type: "start", dashboardId: dashboard.id, version: dashboard.version, spec: dashboard.spec });
    // A draft that already holds the ready-made view's update says so, rather than offering it again.
    const held = d?.ready;
    if (held && (!newer || held.digest === newer.digest)) setReadyApplied({ before: dashboard.spec, save: held, kept: true });
    offer.dismiss();
    return true;
  };
  useLayoutEffect(() => { if (elsewhere) goElsewhere.current?.focus(); }, [elsewhere]);
  const restoreDraft = () => startEditing(offer.draft);
  // Edit while a draft is offered changes nothing but asks for a choice: the keyboard goes to
  // Restore draft, and the banner says so (Restore draft or Discard draft come first).
  const restoreButton = useRef<HTMLButtonElement>(null);
  const [askedDraft, setAskedDraft] = useState(false);
  const draftOffered = offer.draft !== null;
  useEffect(() => { if (!draftOffered) setAskedDraft(false); }, [draftOffered]);
  const askForDraft = (): boolean => {
    if (!draftOffered || editor.state.mode === "edit") return false;
    setAskedDraft(true);
    restoreButton.current?.focus();
    return true;
  };
  // Asked again on the press: a tab that is gone or stopped editing leaves editing to this one.
  const goToEditingTab = () => {
    const other = editingTab();
    if (other) activateTab(other);
    else startEditing(null);
  };
  // The draft exists nowhere else, so it is asked about like a discard in edit mode.
  const [askDraft, setAskDraft] = useState(false);
  const discardDraft = () => {
    setAskDraft(false);
    offer.discard();
    title.current?.focus({ preventScroll: true });
  };

  // The page opens with the keyboard on its title, unless the user is working elsewhere (Find, the tree).
  useEffect(() => { if (keyboardIsFree()) title.current?.focus({ preventScroll: true }); }, []);

  // Just made or copied here: in edit mode with the keyboard on + Add panel (and a word on what it
  // is), or as it is with the keyboard on its title. Read once: a later visit opens as usual.
  const [arrival] = useState(() => peekArrival(dashboard.id));
  const [arrivedWords, setArrivedWords] = useState("");
  const toAddTile = useRef(false);
  /** A copy of a ready-made view: the page opens at its top with the heading focused, so its note is in view. */
  const toTop = useRef(false);
  useEffect(() => {
    if (!arrival) return;
    forgetArrival(dashboard.id);
    if (arrival.edit && !ready && editor.state.mode === "view" && startEditing(null)) {
      if (arrival.status !== undefined) toTop.current = true;
      else toAddTile.current = true;
      setArrivedWords(arrival.status ?? "");
    } else {
      title.current?.focus({ preventScroll: true });
    }
    // Once, as the page opens.
  }, []);

  // View state changes replace the view: Back still goes to where the user came from.
  const replace = useCallback((patch: Partial<DashboardViewState>) => {
    nav.navigate((v) => (v.page === "dashboard" && v.id === view.id ? { ...v, ...patch } : v), "replace");
  }, [nav, view.id]);
  const setVar = useCallback((name: string, value: VarValue) => {
    nav.navigate((v) => (v.page === "dashboard" && v.id === view.id ? { ...v, vars: { ...v.vars, [name]: value } } : v), "replace");
  }, [nav, view.id]);
  // A link naming a variable this dashboard doesn't have is corrected: the address drops it.
  const known = new Set([PROJECTS_VAR, ...spec.variables.map((v) => v.name)]);
  const unknown = editing ? [] : Object.keys(view.vars ?? {}).filter((n) => !known.has(n));
  useEffect(() => {
    if (unknown.length > 0) nav.navigate((v) => v.page === "dashboard" && v.id === view.id && v.vars
      ? { ...v, vars: Object.fromEntries(Object.entries(v.vars).filter(([n]) => known.has(n))) } : v, "replace");
    // `unknown` is the only trigger (as JSON: a comma in a name can not merge two sets); the closure is the render that changed it.
  }, [JSON.stringify(unknown)]);
  const selectTab = useCallback((t: DashboardTab) => {
    setRailFocus(null); // a pending ask for the column's cards must not outlive the tab it was made on
    replace({ tab: t });
    tabRefs.current[t]?.focus();
  }, [replace]);
  const pickTime = (t: TimeSpec) => {
    setTimeOpen(false);
    replace({ time: t });
    timeButton.current?.focus();
  };
  // Drag to zoom: a new time range that Back undoes (a push). Zoom out doubles the range.
  // The note belongs to the range it widened: another range (a pick, Back) drops it.
  const [zoomNote, setNote] = useState<{ text: string; time: string }>({ text: "", time: "" });
  const setZoomNote = (text: string, time?: TimeSpec) => setNote({ text, time: JSON.stringify(time ?? null) });
  const zoom = useMemo<Zoom>(() => ({
    to: (range) => {
      const { time, widened } = zoomedTime(range);
      setZoomNote(widened ? `The smallest range shown is ${MIN_ZOOM_SECONDS} seconds.` : "", time);
      nav.navigate((v) => (v.page === "dashboard" && v.id === view.id ? { ...v, time } : v), "push");
    },
    out: () => {
      setZoomNote("");
      nav.navigate((v) => (v.page === "dashboard" && v.id === view.id && ctx.range ? { ...v, time: zoomedOut(ctx.range, Date.now() / 1000) } : v), "push");
    },
  }), [nav, view.id, ctx.range]);
  const closeTime = useCallback((restore: boolean) => {
    setTimeOpen(false);
    if (restore) timeButton.current?.focus();
  }, []);
  const refreshNow = useCallback(() => {
    ctx.refreshNow();
    refreshButton.current?.focus();
  }, [ctx]);
  // Copy to edit (a ready-made view): copied into its project as it is, then opened in edit mode.
  const opener = { tabId, nav, openInNewTab };
  const copyToEdit = useCopyToEdit(opener);
  // The copy starts at the variable values chosen here ("all", or the values; nothing chosen is left to its default).
  const selections = () => {
    const chosen: Record<string, "all" | string[]> = {};
    for (const v of ctx.variables) {
      if (v.selected === "all") chosen[v.spec.name] = "all";
      else if (v.selected.length > 0) chosen[v.spec.name] = [...v.selected];
    }
    return chosen;
  };
  const edit = ready ? () => copyToEdit.copy(dashboard.id, dashboard.owner_id, selections()) : () => { if (!askForDraft()) startEditing(null); };
  /** The title a save sent: a "name taken" refusal goes once the title is changed from it. */
  const titleSaved = useRef<string | null>(null);
  const save = () => {
    flushJson.current?.();
    titleSaved.current = editor.state.mode === "edit" ? editor.state.draft.title : null;
    return editor.save();
  };
  const saveRef = useRef(save);
  saveRef.current = save;
  // Changes, or JSON text that doesn't apply yet, are asked about first.
  const discard = (from: RefObject<HTMLButtonElement | null> = discardButton) => {
    const st = flushJson.current?.() ?? editor.state;
    if (hasUnsavedWork(st)) setAskDiscard(from);
    else editor.discard();
  };
  // Restoring a version under a draft or an edit session (here, another tab, another window) would
  // leave that draft based on a version that is no longer current: it is refused.
  const restoreBlocked = () => editor.state.mode === "edit" || readDraft(dashboard.id) !== null
    || [...editSessions.values()].some((x) => x.mode === "edit" && x.dashboardId === dashboard.id);

  // Add panel's search. Esc goes back to what opened it; an add puts the keyboard on the new tile
  // once the search has gone (an effect, so the dialog's own focus return comes first).
  const grid = useRef<GridControls | null>(null);
  const searchOpener = useRef<HTMLElement | null>(null);
  const [searching, setSearching] = useState(false);
  const [refused, setRefused] = useState<{ text: string; attempt: number } | null>(null);
  const [added, setAdded] = useState<{ kind: "panel"; id: string; title: string } | { kind: "empty" } | null>(null);
  const { launch, tileRef } = useFlyIn();
  const openSearch = useCallback((opener: HTMLElement | null) => {
    // The suggestions column hides while the search is open, so a card can't take the keyboard back.
    const inRail = opener?.closest("[data-suggestions-rail]") ?? null;
    searchOpener.current = inRail ? page.current?.querySelector<HTMLElement>("[data-add-tile]") ?? saveButton.current : opener;
    setRefused(null);
    setRailFocus(null); // the column unmounts: an ask still waiting for its cards would fire after Esc
    setSearching(true);
  }, []);

  // One suggestion source for the column and Add panel: read and previewed only while editing with
  // either open (never for a dashboard that is only viewed).
  const railOpen = editing !== null && editing.suggestions === "open";
  // A panel's settings take the rail's place (they would cover the panel being edited); closing
  // them brings the rail back.
  const [settingsOpen, setSettingsOpen] = useState(false);
  const railWanted = railOpen && tab === "dashboard" && !ctx.ownerFailure && !searching;
  const railShown = railWanted && !settingsOpen;
  const suggestions = useSuggestions({
    owner: editing !== null && (railWanted || searching) ? ctx.owner : null,
    ownerName: ctx.ownerName || dashboard.owner_name, vars: ctx.vars, range: ctx.range,
  });
  // The Suggestions button and `s` show the column and send the keyboard to its first unused card.
  const suggestionsButton = useRef<HTMLButtonElement>(null);
  const [railFocus, setRailFocus] = useState<RailFocusRequest | null>(null);
  // Whatever takes the column away (tab, owner failure, Add panel, Hide) drops an ask for its cards.
  useEffect(() => { if (!railShown) setRailFocus(null); }, [railShown]);
  const railAsks = useRef(0);
  const showSuggestions = (from: Element | null) => {
    if (editor.state.mode !== "edit") return;
    if (settingsOpen) grid.current?.closeSettings();
    if (editor.state.suggestions !== "open") editor.dispatch({ type: "suggestions", open: true });
    // Off the Dashboard tab the column opens there, without taking the keyboard later.
    if (tab === "dashboard" && !ctx.ownerFailure) setRailFocus({ seq: (railAsks.current += 1), from });
  };
  const toggleSuggestions = () => {
    if (railShown) editor.dispatch({ type: "suggestions", open: false });
    else showSuggestions(suggestionsButton.current);
  };
  /** While the JSON text doesn't apply, nothing is added (it would drop that text): the search stays open and says why. */
  const jsonBlocks = (action: EditorAction) => {
    const st = editor.state;
    return st.mode === "edit" && st.jsonText !== null && isDraftEdit(action);
  };
  const refusedByJson = (action: EditorAction) => {
    if (!jsonBlocks(action)) return false;
    grid.current?.announce(JSON_FIRST);
    setRefused((was) => ({ text: JSON_FIRST, attempt: (was?.attempt ?? 0) + 1 }));
    return true;
  };
  const addFromSearch = (panel: NewPanel, from: DOMRect) => {
    const action: EditorAction = { type: "insertPanel", panel, select: false };
    if (editor.state.mode !== "edit" || refusedByJson(action)) return;
    editor.dispatch(action);
    launch(panel.id, from);
    searchOpener.current = null;
    setSearching(false);
    setAdded({ kind: "panel", id: panel.id, title: panel.title.trim() || "Untitled panel" });
  };
  // The suggestions rail (D2): an add flies the card to its tile and leaves the keyboard in the rail.
  const [flying, setFlying] = useState<string | null>(null);
  const addFromRail = (panel: NewPanel, from: DOMRect): boolean => {
    const action: EditorAction = { type: "insertPanel", panel, select: false };
    // Refused while the JSON text doesn't apply: the rail says why in its own live region.
    if (editor.state.mode !== "edit" || jsonBlocks(action)) return false;
    editor.dispatch(action);
    launch(panel.id, from);
    setFlying(panel.id);
    return true;
  };
  useEffect(() => {
    if (flying === null) return;
    setFlying(null);
    const tile = Array.from(page.current?.querySelectorAll<HTMLElement>("[data-tile-id]") ?? []).find((t) => t.dataset.tileId === flying);
    if (tile) tileRef(flying)(tile);
  }, [flying, tileRef]);
  const toAddPanel = () => (page.current?.querySelector<HTMLElement>("[data-add-tile]") ?? saveButton.current)?.focus();

  // The title field: each change is a draft edit (one undo step while typing), refused while the
  // JSON text doesn't apply; a blank title is said under it (and refused by Save, like any problem).
  const [titleRefused, setTitleRefused] = useState(false);
  const retitle = (text: string) => {
    const action: EditorAction = { type: "setDashboard", key: "title", update: (d) => ({ ...d, title: text }) };
    setTitleRefused(jsonBlocks(action));
    editor.dispatch(action);
  };
  // Opening applies any JSON typing first, so the dialog starts from the draft as it really is.
  const openVariables = () => {
    flushJson.current?.();
    setAskVariables(true);
  };
  // The dialog never outlives the edit session (it would reopen on the next edit).
  const sessionOn = editing !== null;
  useEffect(() => { if (!sessionOn) setAskVariables(false); }, [sessionOn]);
  // The variables dialog: Apply is one edit (one undo step), refused while the JSON text doesn't apply.
  const applyVariables = (variables: VariableSpec[]): string | null => {
    const st = flushJson.current?.() ?? editor.state;
    if (st.mode === "edit" && st.jsonText !== null) return JSON_FIRST;
    editor.dispatch({ type: "setDashboard", update: (d) => ({ ...d, variables }) });
    setAskVariables(false);
    return null;
  };
  /** Undo was refused while the JSON text doesn't apply: said on screen until the JSON applies again. */
  const [undoRefused, setUndoRefused] = useState(false);
  // Once the JSON applies again (or editing ends) a refusal is over: a later broken text doesn't bring it back.
  const jsonPending = editing !== null && editing.jsonText !== null;
  useEffect(() => {
    if (jsonPending) return;
    setTitleRefused(false);
    setUndoRefused(false);
  }, [jsonPending]);
  const tree = useMonitoringTree().data;
  // Its own title kept as saved never clashes (twins that differ only in case predate the rule).
  const clash = editing && tree && editing.draft.title.trim() !== dashboard.title ? takenTitle(tree, { kind: dashboard.owner_kind, id: dashboard.owner_id }, editing.draft.title, dashboard.id) : null;
  const titleProblem = !editing ? null
    : titleRefused && jsonPending ? JSON_FIRST
    : editing.draft.title.trim() === "" ? TITLE_BLANK
    : clash !== null ? titleTakenWords(clash) : null;
  // The workspace tab shows the title being edited; the saved one again once editing ends.
  const draftTitle = editing ? editing.draft.title : null;
  useEffect(() => { setTabTitle?.(tabId, draftTitle); }, [setTabTitle, tabId, draftTitle]);
  useEffect(() => () => setTabTitle?.(tabId, null), [setTabTitle, tabId]);

  // Undo (the button, Ctrl+Z): what it did is said; the keyboard stays, or, when what held it went
  // away (an undone add, the note's Undo), goes to a panel that came back, else the first tile.
  const [said, setSaid] = useState({ text: "", seq: 0 });
  const say = (text: string) => setSaid((was) => ({ text, seq: was.seq + 1 }));
  const [undone, setUndone] = useState<{ ids: string[]; seq: number } | null>(null);
  const undo = () => {
    const st = flushJson.current?.() ?? editor.state;
    if (st.mode !== "edit") return;
    if (st.jsonText !== null) {
      setUndoRefused(true);
      return say(JSON_FIRST);
    }
    if (!canUndo(st)) return say("Nothing to undo.");
    const next = editor.dispatch({ type: "undo" });
    if (next.mode !== "edit") return;
    say("Undid the last change.");
    setUndone((was) => ({ ids: changedPanelIds(st.draft, next.draft), seq: (was?.seq ?? 0) + 1 }));
  };
  const undoRef = useRef(undo);
  undoRef.current = undo;
  /** The keyboard was left nowhere: on a panel of `ids`, else the first tile, the Add tile or Save dashboard. */
  const toGrid = useCallback((ids: readonly string[] = []) => {
    if (!focusLost()) return;
    for (const id of ids) if (grid.current?.focusPanel(id)) return;
    (page.current?.querySelector<HTMLElement>("[data-tile-id], [data-add-tile]") ?? saveButton.current ?? title.current)?.focus({ preventScroll: true });
  }, []);
  useLayoutEffect(() => { if (undone) toGrid(undone.ids); }, [undone, toGrid]);

  // A removed panel: said under the header with Undo, until the next edit or 10 s.
  const [removed, setRemoved] = useState<{ title: string; draft: DashboardSpec } | null>(null);
  const onRemoved = (removedTitle: string, draft: DashboardSpec) => setRemoved({ title: removedTitle, draft });
  const removedShown = editing !== null && removed !== null && editing.draft === removed.draft;
  useEffect(() => { if (removed && !removedShown) setRemoved(null); }, [removed, removedShown]);
  useEffect(() => {
    if (!removed) return;
    const timer = setTimeout(() => setRemoved(null), REMOVED_NOTE_MS);
    return () => clearTimeout(timer);
  }, [removed]);
  const noteWasShown = useRef(false);
  const inEdit = editing !== null;
  useLayoutEffect(() => {
    // Leaving edit mode puts the keyboard on Edit itself (below).
    if (noteWasShown.current && !removedShown && inEdit) toGrid();
    noteWasShown.current = removedShown;
  }, [removedShown, inEdit, toGrid]);
  // Hide suggestions: the keyboard goes to the Suggestions button that brings them back.
  const hideSuggestions = () => {
    (suggestionsButton.current ?? saveButton.current)?.focus();
    editor.dispatch({ type: "suggestions", open: false });
  };
  const emptyFromSearch = () => {
    if (editor.state.mode !== "edit" || refusedByJson({ type: "addPanel", panelType: "timeseries" })) return;
    searchOpener.current = null;
    setSearching(false);
    setAdded({ kind: "empty" });
  };
  useEffect(() => {
    if (!added) return;
    setAdded(null);
    const g = grid.current;
    if (!g) return;
    // Empty panel is M2's: settings open on Query with the keyboard in Query A.
    if (added.kind === "empty") {
      g.addEmpty();
      return;
    }
    const tile = g.focusPanel(added.id);
    if (tile) tileRef(added.id)(tile);
    g.announce(`Added "${added.title}". Enter opens its settings.`);
  }, [added, tileRef]);

  // Edit mode ended (saved or discarded): the keyboard goes to Edit, never to <body>.
  const isEditing = editing !== null;
  const wasEditing = useRef(isEditing);
  // Edit mode started where no grid takes the keyboard (the JSON tab, an owner failure): Edit
  // went away under it, so it goes to Save dashboard. With the grid, the first tile already has it.
  useLayoutEffect(() => {
    if (wasEditing.current && !isEditing) {
      setAskDiscard(null);
      if (conflictSeen.current) {
        conflictSeen.current = false;
        void refreshAfterDashboardChange(client);
      }
      setSearching(false);
      setRailFocus(null);
      editButton.current?.focus();
    } else if (!wasEditing.current && isEditing && focusLost()) {
      saveButton.current?.focus();
    }
    wasEditing.current = isEditing;
  }, [isEditing]);
  useLayoutEffect(() => {
    if (!isEditing) return;
    if (toTop.current) {
      toTop.current = false;
      page.current?.scrollIntoView?.({ block: "start" });
      title.current?.focus({ preventScroll: true });
      return;
    }
    if (!toAddTile.current) return;
    toAddTile.current = false;
    (page.current?.querySelector<HTMLElement>("[data-add-tile]") ?? saveButton.current)?.focus();
  }, [isEditing]);

  // A saved copy of a ready-made view: its newer version, asked for only for such a copy (the route
  // reads the project's tools), per saved version (a save asks again and shows nothing older meanwhile).
  const readyUpdate = useReadyUpdate(dashboard.id, dashboard.version, !ready && !!dashboard.ready_copy_of);
  const newer = readyUpdate.data ?? null;
  /** The view version this viewer said "Not now" to (remembered in this browser when it can be). */
  const [later, setLater] = useState(() => laterDigest(dashboard.id));
  const updateApplied = editing !== null && readyApplied !== null && inDraft(editing, readyApplied);
  useEffect(() => { if (!editing && readyApplied) setReadyApplied(null); }, [editing, readyApplied]);
  // The stored draft remembers the update it holds, so restoring it later doesn't offer it again.
  const draftWriter = editing?.writer ?? null;
  const heldUpdate = updateApplied && readyApplied ? readyApplied.save : null;
  useEffect(() => {
    if (draftWriter === null) return;
    if (heldUpdate) readyInDraft.set(draftWriter, heldUpdate);
    else readyInDraft.delete(draftWriter);
    // Kept past unmount: the draft may be written as the page goes (each session has its own writer).
  }, [draftWriter, heldUpdate]);
  // The update's step left undo's steps: Undo went past it (the draft is what it replaced), or the
  // step limit pushed it out, and then it stays in the draft until Discard.
  useLayoutEffect(() => {
    if (!editing || !readyApplied || readyApplied.kept || editing.past.includes(readyApplied.before)) return;
    setReadyApplied(sameJson(editing.draft, readyApplied.before) ? null : { ...readyApplied, kept: true });
  }, [editing, readyApplied]);
  const [updateRefused, setUpdateRefused] = useState<string | null>(null);
  const draftWork = editing !== null && hasUnsavedWork(editing);
  useEffect(() => { if (!draftWork) setUpdateRefused(null); }, [draftWork]);
  const readyNote = useRef<HTMLDivElement>(null);
  const [toReadyNote, setToReadyNote] = useState(0);
  // After the update the note says what to do next and takes the keyboard (after edit mode's own landing).
  useLayoutEffect(() => { if (toReadyNote > 0) readyNote.current?.focus(); }, [toReadyNote]);
  /**
   * Update to the newer version: edit mode if needed, then one draft edit with the merged document.
   * Refused while the JSON text doesn't apply, or the draft differs from the saved dashboard (the
   * update was merged into the saved one: applying it would drop those changes).
   */
  const updateToNewer = () => {
    if (!newer) return;
    const st = flushJson.current?.() ?? editor.state;
    if (st.mode === "edit" && st.jsonText !== null) return setUpdateRefused(JSON_FIRST);
    if (st.mode === "edit" && !sameJson(st.draft, dashboard.spec)) return setUpdateRefused(SAVE_FIRST);
    if (st.mode !== "edit" && (askForDraft() || !startEditing(null))) return;
    let before = null as DashboardSpec | null;
    let clean = true;
    const next = editor.dispatch({
      type: "setDashboard",
      update: (d) => {
        before = d;
        clean = sameJson(d, dashboard.spec);
        return clean ? newer.document : d;
      },
    });
    if (!clean) return setUpdateRefused(SAVE_FIRST);
    if (next.mode !== "edit" || before === null || next.draft === before) return;
    setUpdateRefused(null);
    setReadyApplied({ before, save: { digest: newer.digest, panels: newer.panels }, kept: false });
    setToReadyNote((n) => n + 1);
  };
  /** Not now: hidden for this version of the view; the keyboard goes to the title. */
  const notNow = () => {
    if (!newer) return;
    rememberLater(dashboard.id, newer.digest);
    setLater(newer.digest);
    title.current?.focus({ preventScroll: true });
  };
  // While no source answers the offer waits (the update's check couldn't read the tools either);
  // an update already in the draft still says what to do next (G17).
  const readyNoteShown = newer !== null && (updateApplied || (later !== newer.digest && ctx.sourcesDown === null));
  // The view's panel map names ids that stand for its panels here: no new panel takes one.
  const editingNow = editing !== null;
  useEffect(() => {
    if (!editingNow || !newer) return;
    const ids = [...Object.keys(newer.panels), ...Object.values(newer.panels)].filter((id) => id !== READY_REMOVED);
    editor.dispatch({ type: "reserve", ids });
    // The dispatch is stable for this dashboard and tab.
  }, [editingNow, newer]);
  const reserved = editing ? reservedIds(editing) : [];

  // A save says so for a few seconds.
  const [saved, setSaved] = useState<{ title: string; rulesFailed: boolean } | null>(null);
  const lastSaved = editor.lastSaved;
  useEffect(() => {
    if (lastSaved === null) return;
    const rulesFailed = lastSaved.alert_sync_failed === true;
    setSaved({ title: lastSaved.title, rulesFailed });
    // A failed rule update stays longer: it is the one thing the reader must not miss.
    const timer = setTimeout(() => setSaved(null), rulesFailed ? SAVED_NOTE_MS * 3 : SAVED_NOTE_MS);
    return () => clearTimeout(timer);
  }, [lastSaved]);

  // The conflict review closed because the draft itself was refused (422): the keyboard goes to
  // Show in JSON, or Save dashboard.
  const conflictShown = editor.conflict !== null;
  // A conflict means the saved dashboard moved on: when this edit ends, the tree and this page read it again.
  const conflictSeen = useRef(false);
  if (conflictShown) conflictSeen.current = true;
  const hadConflict = useRef(conflictShown);
  const showInJson = useRef<HTMLButtonElement>(null);
  useLayoutEffect(() => {
    if (hadConflict.current && !conflictShown && isEditing && focusLost()) (showInJson.current ?? saveButton.current)?.focus();
    hadConflict.current = conflictShown;
  }, [conflictShown, isEditing]);

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (!pageLetter(e)) return;
      if (pressed("dashboardViews", e)) {
        const t = tabs[Number(e.key) - 1];
        if (!t) return;
        e.preventDefault();
        selectTab(t);
      } else if (pressed("dashboardTime", e)) {
        e.preventDefault();
        setTimeOpen(true);
      } else if (pressed("dashboardRefresh", e)) {
        e.preventDefault();
        refreshNow();
      } else if (pressed("dashboardEdit", e) && !ready && !editing) {
        e.preventDefault();
        editButton.current?.focus();
        edit?.();
      } else if (pressed("suggestionsFocus", e) && editing && tab === "dashboard" && !ctx.ownerFailure && !isEditable(e.target)) {
        e.preventDefault();
        showSuggestions(document.activeElement);
      }
    };
    document.addEventListener("keydown", onKey);
    return () => document.removeEventListener("keydown", onKey);
  });

  // Ctrl+S (Cmd+S) while editing saves, from this page's fields too (F7). It is caught before the
  // page's own handlers (dialogs keep their keys to themselves): with a dialog open it saves
  // nothing, but the browser's Save dialog never opens either. Outside edit mode it's the browser's.
  useEffect(() => {
    if (!isEditing) return;
    const onSave = (e: KeyboardEvent) => {
      if (!pressed("dashboardSave", e) || e.defaultPrevented) return;
      const t = e.target;
      const here = t instanceof Node && !!page.current?.contains(t);
      if (!here && isEditable(t)) return;
      e.preventDefault();
      if (document.querySelector('[aria-modal="true"]') !== null || e.repeat) return;
      void saveRef.current();
    };
    document.addEventListener("keydown", onSave, true);
    return () => document.removeEventListener("keydown", onSave, true);
  }, [isEditing]);

  // Ctrl+Z (Cmd+Z) while editing undoes, with the keyboard on this page outside any text field: a
  // field (the title, a query, the JSON editor) keeps its own undo. Ctrl+Shift+Z is left alone.
  useEffect(() => {
    if (!isEditing) return;
    const onUndo = (e: KeyboardEvent) => {
      // A held key undoes once: with no redo, a repeat would run back through the whole session.
      if (!pressed("dashboardUndo", e) || e.shiftKey || e.defaultPrevented || e.repeat) return;
      const t = e.target;
      if (!(t instanceof Node) || !page.current?.contains(t) || isEditable(t)) return;
      if (document.querySelector('[aria-modal="true"]') !== null) return;
      e.preventDefault();
      undoRef.current();
    };
    document.addEventListener("keydown", onUndo);
    return () => document.removeEventListener("keydown", onUndo);
  }, [isEditing]);

  // Rename…: edit mode opens with the keyboard in the title field, its text selected. After the
  // grid's own landing (child effects run first), so this one wins.
  const renaming = useRef(false);
  const rename = () => { if (!askForDraft() && startEditing(null)) renaming.current = true; };
  useLayoutEffect(() => {
    const input = titleInput.current;
    if (!renaming.current || !input) return;
    renaming.current = false;
    input.focus();
    input.select();
  });

  // The owner read failed and Try again worked: its button went with the message, and the
  // keyboard goes to the title rather than <body>. The same when the read fails while the keyboard
  // is on Suggestions or in the rail: both go with the failure, before the page is painted.
  const ownerRetry = useRef<HTMLButtonElement>(null);
  const failed = ctx.ownerFailure !== null;
  const wasFailed = useRef(failed);
  useLayoutEffect(() => {
    if (wasFailed.current !== failed && focusLost()) title.current?.focus({ preventScroll: true });
    wasFailed.current = failed;
  }, [failed]);
  // No source answered and then one did: the banner's Try again went with it, and the keyboard
  // goes to the title rather than <body>. The other way round (the last source stopped answering
  // while the keyboard was on a panel's own Try again, which went with its box): the banner's.
  const downRetry = useRef<HTMLButtonElement>(null);
  const down = ctx.sourcesDown !== null;
  const wasDown = useRef(down);
  useLayoutEffect(() => {
    if (wasDown.current && !down && focusLost()) title.current?.focus({ preventScroll: true });
    if (!wasDown.current && down && focusLost()) (downRetry.current ?? title.current)?.focus({ preventScroll: true });
    wasDown.current = down;
  }, [down]);
  // The ready-made update's offer went while the keyboard was in it (no source answers now, so it
  // waits): the keyboard goes to the banner's Try again, else the title, never <body>.
  const wasNoteShown = useRef(readyNoteShown);
  useLayoutEffect(() => {
    if (wasNoteShown.current && !readyNoteShown && focusLost()) (downRetry.current ?? title.current)?.focus({ preventScroll: true });
    wasNoteShown.current = readyNoteShown;
  }, [readyNoteShown]);
  // The same for the dashboard's own re-read: its Try again went with the notice.
  const rereadRetry = useRef<HTMLButtonElement>(null);
  const rereadFailed = reread !== null;
  const wasRereadFailed = useRef(rereadFailed);
  useLayoutEffect(() => {
    if (wasRereadFailed.current && !rereadFailed && focusLost()) title.current?.focus({ preventScroll: true });
    wasRereadFailed.current = rereadFailed;
  }, [rereadFailed]);

  const openPage = (target: MonitoringView, e: MouseEvent<HTMLAnchorElement>) =>
    (e.ctrlKey || e.metaKey ? openInNewTab(target) : nav.navigate(target, "push"));
  // A panel's alert (its badge, its Alert tab): the rule on the Alerts page. The same function
  // across renders, so panels don't render again for it.
  const ways = useRef({ nav, openInNewTab });
  ways.current = { nav, openInNewTab };
  const openRule = useCallback((rule: string, newTab: boolean) => {
    const target: MonitoringView = { page: "alerts", rule };
    if (newTab) ways.current.openInNewTab(target);
    else ways.current.nav.navigate(target, "push");
  }, []);

  // A link to a panel: it is scrolled into view and flashes; with `editAlert`, edit mode opens on
  // its Alert tab with the keyboard on Threshold. Both are done once, then left out of the view
  // (replaced: Back still goes where the user came from); a later link to the same dashboard is a
  // view change here (the page stays), so it is acted on as it comes.
  const reduced = usePrefersReducedMotion();
  const [spotlight, setSpotlight] = useState<{ id: string; seq: number } | null>(null);
  const alertArrival = useRef<string | null>(null);
  /** Renders again so the Alert tab opens once the grid can take it. */
  const [, setAlertSeq] = useState(0);
  const linkKey = view.panel ? `${view.panel}:${view.editAlert ? "edit" : "view"}` : "";
  useEffect(() => {
    const id = view.panel;
    if (!id) return;
    const wantsAlert = view.editAlert === true;
    nav.navigate((v) => {
      if (v.page !== "dashboard" || v.id !== view.id) return v;
      const rest = { ...v };
      delete rest.panel;
      delete rest.editAlert;
      return wantsAlert && rest.tab !== undefined && rest.tab !== "dashboard" ? { ...rest, tab: undefined } : rest;
    }, "replace");
    if (!spec.panels.some((p) => p.id === id)) return;
    const el = Array.from(page.current?.querySelectorAll<HTMLElement>("[data-panel-id]") ?? []).find((x) => x.dataset.panelId === id);
    el?.scrollIntoView?.({ block: "center", behavior: reduced ? "auto" : "smooth" });
    setSpotlight((was) => ({ id, seq: (was?.seq ?? 0) + 1 }));
    if (!wantsAlert || ready) return;
    if (editor.state.mode === "edit" || startEditing(null)) {
      alertArrival.current = id;
      setAlertSeq((n) => n + 1);
    }
    // Acted on as each link arrives.
  }, [linkKey]);
  // Once edit mode is on and the grid can take it: the panel's settings, on its Alert tab.
  useLayoutEffect(() => {
    const id = alertArrival.current;
    if (id === null || editor.state.mode !== "edit" || !grid.current) return;
    alertArrival.current = null;
    grid.current.openPanel(id, "alert");
  });

  // A save refused for a panel's alert (a contact point that's gone): that panel's Alert tab, with
  // its words under the field and the keyboard there.
  const refusal = editor.saveError;
  useEffect(() => {
    if (!refusal || refusal.code !== "invalid_dashboard" || editor.state.mode !== "edit") return;
    const at = refusal.problems.map((p) => /^panels\[(\d+)\]\.alert(?:[.[]|$)/.exec(p.path)).find((m) => m !== null);
    const panel = at ? editor.state.draft.panels[Number(at[1])] : undefined;
    if (!panel) return;
    alertArrival.current = panel.id;
    setAlertSeq((n) => n + 1);
    // Once per refusal.
  }, [refusal]);
  // Save refused because an alert's threshold isn't a number: that panel's Alert tab, keyboard on
  // Threshold (each press of Save brings it back there).
  const alertRefused = editor.alertRefused;
  useEffect(() => {
    if (alertRefused === null || editor.state.mode !== "edit") return;
    alertArrival.current = alertRefused.panelId;
    setAlertSeq((n) => n + 1);
    // Once per refused save.
  }, [alertRefused]);
  const ownerView = { page: dashboard.owner_kind, id: dashboard.owner_id } as const;
  const openOwner = (e: MouseEvent<HTMLAnchorElement>) => openPage(ownerView, e);
  const [asking, setAsking] = useState<"copy" | "delete" | "update" | null>(null);
  // Export, Import into its owner and Update from source (an imported dashboard only).
  const exporter = useExport();
  const origin = useOrigin(dashboard.id, !ready).data ?? null;
  const ownerName = dashboard.owner_name || ctx.ownerName;
  /** What Update from source said last on the page once it was done. */
  const [updatedText, setUpdatedText] = useState<string | null>(null);
  /**
   * Update from source was refused (a draft or edit session). Its words stand only while the draft
   * or session does: worked out as the page draws, and only after a refusal (no draft read otherwise).
   */
  const [refusedUpdate, setRefusedUpdate] = useState(false);
  const showRefusal = refusedUpdate && restoreBlocked();
  // Once the draft or edit session is gone the refusal is over: a later one doesn't bring it back.
  useEffect(() => { if (refusedUpdate && !showRefusal) setRefusedUpdate(false); }, [refusedUpdate, showRefusal]);
  const askUpdate = () => {
    if (restoreBlocked()) {
      setUpdatedText(null);
      setRefusedUpdate(true);
      return;
    }
    setRefusedUpdate(false);
    setUpdatedText(null);
    updateReturn.current = moreButton.current;
    setAsking("update");
  };
  const reviews = useToolReviews();
  const updateReturn = useRef<HTMLElement | null>(null);
  const updateClosed = (updated: boolean, out?: DashboardOut, why?: "refused") => {
    if (!updated || !out) {
      updateReturn.current = moreButton.current;
      // Refused on confirm: a draft or edit session appeared meanwhile (never on a plain Cancel).
      setRefusedUpdate(why === "refused");
      setAsking(null);
      return;
    }
    // The page shows the new version on its Dashboard tab, with the keyboard there; a tool-run
    // alert the source dropped (or changed) opens its review after.
    const dashboardTab = tabRefs.current.dashboard ?? null;
    updateReturn.current = dashboardTab;
    setAsking(null);
    replace({ tab: "dashboard" });
    setRefusedUpdate(false);
    setUpdatedText(updatedWords(out.title));
    if (out.alert_changes.length > 0) reviews.enqueue(out.alert_changes, { focus: dashboardTab });
  };
  const copyAction: MenuAction = { label: "Copy dashboard…", onSelect: () => setAsking("copy") };
  // On a phone the header keeps tabs, the time range and this menu; the rest of the row waits here.
  const phone = usePhone();
  // The phone menu has no button to say the result beside, so it shows a short line and reads it out.
  const [linkSaid, setLinkSaid] = useState("");
  const linkTimer = useRef<ReturnType<typeof setTimeout> | null>(null);
  useEffect(() => () => { if (linkTimer.current !== null) clearTimeout(linkTimer.current); }, []);
  const sayLink = (text: string) => {
    setLinkSaid(text);
    if (linkTimer.current !== null) clearTimeout(linkTimer.current);
    linkTimer.current = setTimeout(() => setLinkSaid(""), 2500);
  };
  const phoneActions: MenuAction[] = !phone ? [] : [
    { label: "Refresh now", onSelect: refreshNow },
    { label: "Copy link", onSelect: () => { void copyAddress().then((ok) => sayLink(ok ? "Link copied" : "Couldn't copy")); } },
    { label: ready ? "Copy to edit" : "Edit", onSelect: operator && !copyToEdit.busy ? edit : undefined },
  ];
  const exportAction: MenuAction = { label: "Export as JSON", onSelect: () => { setUpdatedText(null); exporter.run("dashboard", dashboard.id, dashboard.title); } };
  const actions: MenuAction[] = [...phoneActions, ...(!operator ? [exportAction] : ready ? [copyAction, exportAction] : [
    { label: "Rename…", onSelect: rename },
    copyAction,
    exportAction,
    ...(ownerName ? [{ label: `Import a dashboard into ${ownerName}…`, onSelect: () => openInNewTab({ page: "import", target: { kind: dashboard.owner_kind, id: dashboard.owner_id } }) }] : []),
    ...(origin ? [{ label: "Update from source…", onSelect: askUpdate }] : []),
    { label: "Delete dashboard…", danger: true, onSelect: () => setAsking("delete") },
  ])];
  const client = useQueryClient();
  // Gone: its draft (whoever wrote it: the reader asked for it to go) and every edit session on
  // it, then the tab shows its owner, with the keyboard on the owner's heading.
  const deleted = () => {
    // The page and the dialog's opener go away: the keyboard waits on the workspace until the
    // owner's heading takes it, and stays there if that page can't be shown.
    focusMainFrom(page.current);
    removeDraft(dashboard.id);
    for (const [t, x] of [...editSessions]) {
      if (x.mode !== "edit" || x.dashboardId !== dashboard.id) continue;
      editSessions.delete(t);
      forgetSession(t);
    }
    focusHeadingOnArrival(dashboard.owner_kind, dashboard.owner_id);
    nav.navigate(ownerView, "replace");
    void refreshAfterDashboardChange(client, dashboard.id);
  };
  const ids = tabIds(tab);

  const { saveError, conflict } = editor;
  const otherError = saveError && saveError.code !== "version_conflict" ? saveError : null;
  const saveProblems = saveError?.code === "invalid_dashboard" ? saveError.problems : undefined;

  return (
    <ZoomContext.Provider value={editing ? undefined : zoom}>
    <section ref={page} className={s.page} aria-labelledby={titleId}>
      <DashboardHeader title={spec.title || dashboard.title} titleId={titleId} titleRef={title}
        ownerName={dashboard.owner_name || ctx.ownerName} onOwner={openOwner} readyMade={ready}
        tabs={tabs} tab={tab} tabIds={tabIds} onTab={selectTab} tabRefs={tabRefs}
        timeControl={<><TimeRangePicker time={ctx.time} open={timeOpen} onOpen={() => setTimeOpen(true)} onClose={closeTime} onPick={pickTime} buttonRef={timeButton}
          note={editing ? "For viewing only. The range isn't saved with the dashboard." : undefined} />
          {!editing && <button type="button" className={s.zoomOut} aria-label="Zoom out" title="Zoom out: twice the range" disabled={!ctx.range} onClick={zoom.out}><span aria-hidden="true">⊖</span></button>}
          {zoomNote.text && zoomNote.time === JSON.stringify(view.time ?? null) && <span className={s.zoomNote} role="status">{zoomNote.text}</span>}</>}
        refreshControl={<><RefreshControl value={ctx.refresh} fixed={ctx.fixedRange} paused={ctx.paused} onRefresh={refreshNow} buttonRef={refreshButton}
          onChange={(r: RefreshSpec) => {
            replace({ refresh: r });
            // In edit mode the interval is part of the draft, so Save keeps it with the dashboard.
            if (editor.state.mode === "edit") editor.dispatch({ type: "setDashboard", key: "refresh", update: (d) => ({ ...d, refresh: r }) });
          }} />{!editing && <UpdatedLine status={ctx.status} />}</>}
        editRef={editButton} canEdit={operator} onEdit={copyToEdit.busy ? undefined : edit} moreRef={moreButton} actions={actions}
        badge={editing ? <EditingPill /> : <MadeBy kind="dashboard" id={dashboard.id} />}
        titleField={editing ? { value: editing.draft.title, onChange: retitle, inputRef: titleInput, problem: titleProblem } : undefined}
        afterTitle={offer.draft && !editing
          ? <DraftBanner draft={offer.draft} current={dashboard.spec} version={dashboard.version} onRestore={restoreDraft} onDiscard={() => setAskDraft(true)}
              restoreRef={restoreButton} asked={askedDraft} />
          : undefined}
        editControls={editing
          ? <EditControls saving={editor.saving} unreadable={editing.jsonProblems.length > 0} onDiscard={() => discard()} onSave={() => { void save(); }} discardRef={discardButton} saveRef={saveButton}
              suggestions={tab === "dashboard" && !ctx.ownerFailure ? { open: railShown, onToggle: toggleSuggestions } : undefined} suggestionsRef={suggestionsButton}
              undo={{ can: canUndo(editing), onUndo: undo }}
              variables={{ onOpen: openVariables, buttonRef: variablesButton }} />
          : undefined} />
      {reread && <RereadNotice failed={reread} buttonRef={rereadRetry} />}
      {ctx.sourcesDown && <SourcesDownBanner problem={ctx.sourcesDown.problem} onRetry={ctx.refreshNow} buttonRef={downRetry} />}
      {operator && readyNoteShown && newer && (
        <ReadyUpdateNote title={newer.title} blocked={newer.blocked} applied={updateApplied} refused={updateRefused}
          onUpdate={updateToNewer} onLater={notNow} noteRef={readyNote} />
      )}
      {editing && !editor.draftsWork && <DraftsOffNotice />}
      {!editing && elsewhere && <EditedElsewhere buttonRef={goElsewhere} onGo={goToEditingTab} />}
      <p className={s.arrived} role="status">{editing ? arrivedWords : ""}</p>
      <p className={s.saved} role="status">{saved !== null ? `Saved "${saved.title}".${saved.rulesFailed ? " The alert rules could not be updated. They will retry." : ""}` : ""}</p>
      {removedShown && removed && <RemovedNote title={removed.title} onUndo={undo} />}
      {/* Spoken by the status line below; shown here so the refusal is seen too. */}
      {jsonPending && undoRefused && (
        <div className={e.notice} data-kind="json" data-undo-refused="">
          <p className={e.noticeLine}>{JSON_FIRST}</p>
        </div>
      )}
      <p className={s.linkSaid} role="status" aria-live="polite">{linkSaid}</p>
      <p className={s.said} role="status" aria-live="polite"><span key={said.seq}>{editing ? said.text : ""}</span></p>
      {copyToEdit.error && <p className={s.copyProblem} role="alert">{copyToEdit.error.text}</p>}
      <div className={s.transferLines}><ExportLine result={exporter.result} /></div>
      <p className={s.transferDone} role="status">{updatedText ?? ""}</p>
      {showRefusal && <p className={s.copyProblem} role="alert">{UPDATE_REFUSED}</p>}
      {editing && conflict !== null && (
        <SaveConflict version={conflict} saved={dashboard} draft={editing.draft} base={editing.base} saving={editor.saving} error={otherError}
          onSaveOver={(version, base) => { void editor.saveOver(version, base); }} />
      )}
      {editing && conflict === null && otherError && !(tab === "json" && otherError.message === JSON_SAVE_REFUSED)
        && !(otherError.code === "name_taken" && editing.draft.title !== titleSaved.current) && <EditNotice error={otherError} onShowJson={() => selectTab("json")} actionRef={showInJson} />}
      {asking === "copy" && (
        <CopyDashboardDialog dashboard={dashboard} restoreFocusTo={moreButton} onCancel={() => setAsking(null)}
          onCopied={(out) => { setAsking(null); openMade(out, { edit: false }, opener); }} />
      )}
      {asking === "update" && !ready && origin && (
        <UpdateFromSourceDialog dashboard={dashboard} origin={origin} restoreFocusTo={updateReturn} refuse={restoreBlocked} onClose={updateClosed} />
      )}
      {asking === "delete" && !ready && (
        <DeleteDashboardDialog dashboard={dashboard} restoreFocusTo={moreButton} onCancel={() => setAsking(null)} onDeleted={deleted} />
      )}
      {searching && editing && (
        <AddPanelSearch suggestions={suggestions} owner={ctx.owner} ownerName={ctx.ownerName || dashboard.owner_name} ownerKind={dashboard.owner_kind}
          vars={ctx.vars} range={ctx.range} draft={editing.draft} reserved={reserved} refused={refused}
          onAdd={addFromSearch} onEmpty={emptyFromSearch} onClose={() => setSearching(false)} restoreFocusTo={searchOpener} />
      )}
      {askVariables && editing && (
        <VariablesDialog draft={editing.draft} ownerKind={dashboard.owner_kind} owner={ctx.owner} restoreFocusTo={variablesButton}
          onCancel={() => setAskVariables(false)} onApply={applyVariables} />
      )}
      {askDraft && offer.draft && (
        <DiscardDialog title={dashboard.title} restoreFocusTo={title}
          onCancel={() => setAskDraft(false)} onDiscard={discardDraft} />
      )}
      {askDiscard && editing && (
        <DiscardDialog title={editing.base.title || dashboard.title} restoreFocusTo={askDiscard}
          onCancel={() => setAskDiscard(null)} onDiscard={() => editor.discard()} />
      )}
      {!ready && <OriginLine dashboardId={dashboard.id} />}
      {ready && <ReadyNote dashboard={dashboard} quiet={ctx.sourcesDown !== null} />}
      <div role="tabpanel" id={ids.panel} aria-labelledby={ids.tab} className={s.content}>
        {tab === "dashboard" && ctx.ownerFailure && (
          <div className={s.ownerFailure} role="alert">
            <p className={s.ownerProblem}>{ctx.ownerFailure.message}</p>
            <button ref={ownerRetry} type="button" className={s.retry} aria-disabled={ctx.ownerFailure.retrying || undefined}
              onClick={() => { if (!ctx.ownerFailure?.retrying) ctx.ownerFailure?.retry(); }}>
              {ctx.ownerFailure.retrying ? "Trying again…" : "Try again"}
            </button>
          </div>
        )}
        {tab === "dashboard" && editing && editing.jsonProblems.length > 0 && (
          <div className={`${e.notice} ${s.jsonWarning}`} data-kind="json" role="status">
            <p className={e.noticeLine}>The JSON has a problem, so the dashboard shows the last valid version. Fix it on the JSON tab.</p>
            <button type="button" className={e.noticeAction} onClick={() => selectTab("json")}>Go to JSON</button>
          </div>
        )}
        {tab === "dashboard" && !ctx.ownerFailure && (
          <>
            <VariablesBar projects={ctx.projects} projectsLoading={ctx.owner === null} variables={ctx.variables}
              onVar={setVar} onProjects={(value) => setVar(PROJECTS_VAR, value)} onRetry={ctx.retryVariable}
              onOpenProject={(p, e) => openPage({ page: "project", id: p.id }, e)} />
            <RailLayout rail={editing && railShown ? (
              <SuggestionsRail suggestions={suggestions} ownerName={ctx.ownerName || dashboard.owner_name}
                ownerKind={dashboard.owner_kind} draft={editing.draft} reserved={reserved}
                onAdd={addFromRail} onClose={hideSuggestions} onEscape={toAddPanel}
                focusRequest={railFocus} onFocused={() => setRailFocus(null)} />
            ) : null}>
            <DashboardGrid dashboardId={dashboard.id} panels={spec.panels} owner={ctx.owner} ownerName={ctx.ownerName}
              vars={ctx.vars} range={ctx.range} waiting={ctx.waiting} blocked={ctx.blocked} blockedDown={ctx.blockedDown} missingWords={ctx.missingWords} refreshSeq={ctx.refreshSeq} status={ctx.status}
              editor={editing ? {
                state: editing, dispatch: editor.dispatch, ownerKind: dashboard.owner_kind, onLeave: () => saveButton.current?.focus(),
                saveProblems, openRule, onRemoved,
              } : undefined}
              onAddPanel={editing ? openSearch : undefined} controls={grid}
              board={editing !== null && editing.suggestions === "open" && editing.draft.panels.length === 0}
              openRule={openRule} spotlight={spotlight} onSettings={setSettingsOpen} />
            </RailLayout>
          </>
        )}
        {tab === "json" && (ready || !operator
          ? <ReadyMadeJson spec={dashboard.spec} canCopy={operator} onCopy={copyToEdit.busy ? undefined : edit} />
          : <JsonTab dashboard={dashboard} editing={editing} dispatch={editor.dispatch} onStartEditing={() => !askForDraft() && startEditing(null)}
              onSave={save} lastSaved={editor.lastSaved} discardRef={discardButton} problemFocus={editor.jsonRefusals}
              saving={editor.saving} flushRef={flushJson} />)}
        {tab === "versions" && !ready && (
          <VersionsTab dashboard={dashboard} restoreBlocked={restoreBlocked} onRestored={() => selectTab("dashboard")} />
        )}
      </div>
    </section>
    </ZoomContext.Provider>
  );
}

/** The dashboard couldn't be read at all: why, and Try again (with the keyboard, when it is free). */
function PageFailure({ error, onRetry }: { error: DashboardRequestError; onRetry(): void }) {
  const button = useRef<HTMLButtonElement>(null);
  useEffect(() => { if (keyboardIsFree()) button.current?.focus(); }, []);
  return (
    <section className={s.page}>
      <p className={s.pageProblem} role="alert">{failure(error, "try again")}</p>
      <button ref={button} type="button" className={s.retryPage} onClick={onRetry}>Try again</button>
    </section>
  );
}

/**
 * `PAGES.dashboard`: reads the dashboard, then shows it; a dashboard that is gone says so. Once it
 * is shown, a failed re-read never replaces the page (or its edit session): it is said in place.
 */
export default function DashboardPage(props: MonitoringPageProps) {
  const id = props.view.page === "dashboard" ? props.view.id : "";
  const dash = useDashboard(id);
  const { refetch } = dash;
  const retry = useCallback(() => { void refetch(); }, [refetch]);
  if (props.view.page !== "dashboard") return null;
  const view = props.view;
  if (dash.isPending) {
    return <section className={s.page} aria-busy="true"><p className={s.pageNote}>Loading the dashboard…</p></section>;
  }
  if (dash.data === undefined) {
    if (dash.error?.code === "not_found") return <Gone what="dashboard" onHome={() => props.nav.navigate(MONITORING_HOME, "push")} />;
    return <PageFailure error={dash.error as DashboardRequestError} onRetry={retry} />;
  }
  const reread = dash.isError ? { error: dash.error, retrying: dash.isFetching, retry } : null;
  return <DashboardScreen key={view.id} {...props} view={view} dashboard={dash.data} reread={reread} />;
}

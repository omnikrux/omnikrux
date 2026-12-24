/**
 * The one list of keyboard shortcuts. The table reads its row keys here, the inspector its tool
 * keys, the palette its keycaps, the dock and the log pane their keys, the shortcut bar its strip
 * and the "?" sheet every group. A key can mean something else on another kind (`s` is a shell on
 * a pod, scale on a deployment, a node shell on a node), so row keys name their kinds. Keys typed
 * in a field, the editor or a terminal are never shortcuts (`isEditable`).
 */

export type ShortcutId =
  | "apps" | "assistant" | "chatSend" | "chatNewLine" | "chatStop" | "chatEditLast" | "chatSearch" | "chatNew" | "terminal" | "splitRight" | "splitDown" | "nextPane" | "newTab" | "closeTab" | "nextTab" | "previousTab" | "back" | "forward"
  | "move"
  | "moveKind"
  | "details"
  | "close"
  | "yaml"
  | "detailTab"
  | "edit"
  | "reviewEdit"
  | "delete"
  | "logs"
  | "previousLogs"
  | "shell"
  | "portForward"
  | "scale"
  | "restart"
  | "workloadLogs"
  | "cordon"
  | "uncordon"
  | "drain"
  | "nodeShell"
  | "reveal"
  | "filter"
  | "newYaml"
  | "kinds"
  | "palette"
  | "help"
  | "searchLogs"
  | "nextMatch"
  | "previousMatch"
  | "jumpLive"
  | "layout"
  | "pinLogs" | "enterLogs" | "deleteFocused" | "backToTable" | "scrollLog" | "logEnds" | "pinFollow"
  | "leaveLogs"
  | "sessionTabs"
  | "confirmReview"
  | "monitoringFind" | "monitoringTree" | "monitoringNewDashboard" | "monitoringImport"
  | "dashboardEdit" | "dashboardViews" | "dashboardTime" | "dashboardRefresh" | "dashboardSave" | "dashboardUndo"
  | "panelFocus" | "panelMove" | "panelResize" | "panelSettings" | "panelAdd" | "panelRemove" | "panelDuplicate" | "panelLeave"
  | "queryRun" | "chartCrosshair" | "tableSort" | "logLabels" | "addPanelPick" | "suggestionsFocus"
  | "exploreQuery" | "exploreBrowse" | "exploreLogs" | "exploreTime" | "exploreRun" | "exploreEnter" | "exploreAdd" | "exploreWindow" | "exploreShowAll"
  | "emailSearch" | "emailUndo" | "emailSend" | "emailStep" | "emailReply" | "emailArchive" | "emailDelete" | "emailFlag"
  | "calendarViews" | "calendarToday" | "calendarStep" | "calendarNew"
  | "alertsViews" | "alertsMove" | "alertSilence" | "alertsDetails" | "alertsList" | "alertsSave";

export interface Shortcut {
  id: ShortcutId;
  /** As drawn on the keycaps. */
  keys: string[];
  /** The keycaps on macOS, where they differ. */
  macKeys?: string[];
  /**
   * Where it works: on a table row (and in its open details), anywhere on the page, in a log pane,
   * in the dock, in the Monitoring app, on a Monitoring dashboard, in Explore or on the Alerts page.
   * Also the "?" sheet's group.
   */
  scope: "row" | "global" | "logs" | "dock" | "shell" | "monitoring" | "dashboard" | "explore" | "alerts" | "email" | "calendar" | "agents" | "chat";
  /** The kinds it acts on; absent: every kind (a row key still needs the row to offer it). */
  kinds?: string[];
  /** `KeyboardEvent.key` values that trigger it, where something reads them from here. */
  match?: string[];
  /** `KeyboardEvent.code` values that trigger it too (Ctrl \ on layouts where \ needs AltGr). */
  code?: string[];
  /** Changes something: refused without Operator, so it is left off the bar for a person who only looks. */
  operator?: true;
  /** Needs Ctrl (or Cmd) held; every other shortcut works only without them. */
  ctrl?: boolean;
  /** Needs Alt held exactly; Ctrl+Alt (AltGr) never matches an Alt-only shortcut. */
  alt?: boolean;
  /** Needs Shift held (so Caps Lock's capital letter does not match). */
  shift?: boolean;
  /** For the strip along the bottom; absent: sheet only. */
  bar?: string;
}

const SCALABLE = ["deployments.apps", "statefulsets.apps", "replicasets.apps"];
const RESTARTABLE = ["deployments.apps", "statefulsets.apps", "daemonsets.apps"];
const ARROWS = ["ArrowLeft", "ArrowRight", "ArrowUp", "ArrowDown"];

export const SHORTCUTS: readonly Shortcut[] = [
  { id:"assistant",scope:"shell",keys:["Alt A"],code:["KeyA"],alt:true },
  // The Chat page. Alt S and Alt N are free in the browsers, the shell and OmniKrux.
  { id:"chatSend",scope:"chat",keys:["Enter"],match:["Enter"] },
  { id:"chatNewLine",scope:"chat",keys:["Shift Enter"],match:["Enter"],shift:true },
  { id:"chatStop",scope:"chat",keys:["Esc"],match:["Escape"] },
  { id:"chatEditLast",scope:"chat",keys:["\u2191"],match:["ArrowUp"] },
  { id:"chatSearch",scope:"chat",keys:["Alt S"],code:["KeyS"],alt:true },
  { id:"chatNew",scope:"chat",keys:["Alt N"],code:["KeyN"],alt:true },
  // The agent terminal. None of these is a key Claude Code, Codex, a shell or the browser uses on its own (checked: Ctrl C D Z L R A E U W K and Alt B F D, Tab, Esc).
  { id:"terminal",scope:"shell",keys:["Ctrl `"],code:["Backquote"],ctrl:true },
  { id:"splitRight",scope:"agents",keys:["Ctrl Shift \\"],code:["Backslash"],ctrl:true,shift:true },
  { id:"splitDown",scope:"agents",keys:["Ctrl Shift Enter"],match:["Enter"],ctrl:true,shift:true },
  { id:"nextPane",scope:"agents",keys:["Ctrl Shift `"],code:["Backquote"],ctrl:true,shift:true },
  { id:"apps",scope:"shell",keys:["Alt 1–9"],alt:true },
  { id:"newTab",scope:"shell",keys:["Alt T"],code:["KeyT"],alt:true },
  { id:"closeTab",scope:"shell",keys:["Alt W"],code:["KeyW"],alt:true },
  { id:"nextTab",scope:"shell",keys:["Alt PgDn"],match:["PageDown"],alt:true },
  { id:"previousTab",scope:"shell",keys:["Alt PgUp"],match:["PageUp"],alt:true },
  { id:"back",scope:"shell",keys:["Alt ←"],match:["ArrowLeft"],alt:true },
  { id:"forward",scope:"shell",keys:["Alt →"],match:["ArrowRight"],alt:true },
  { id:"moveKind",scope:"shell",keys:["←","→"],match:["ArrowLeft","ArrowRight"] },
  // Rows: moving and the details, on every kind.
  { id: "move", scope: "row", keys: ["↑", "↓"], match: ["ArrowUp", "ArrowDown"], bar: "move" },
  { id: "details", scope: "row", keys: ["Enter"], match: ["Enter", "d"], bar: "details" },
  { id: "close", scope: "row", keys: ["Esc"], match: ["Escape"] },
  { id: "yaml", scope: "row", keys: ["y"], match: ["y"] },
  { id: "detailTab", scope: "row", keys: ["1–4"], match: ["1", "2", "3", "4"] },
  { id: "edit", scope: "row", keys: ["e"], match: ["e"] },
  { id: "reviewEdit", scope: "row", keys: ["Ctrl Enter"], macKeys: ["⌘ Enter"], match: ["Enter"], ctrl: true },
  { id: "delete", operator: true, scope: "row", keys: ["Ctrl D"], match: ["d", "D"], ctrl: true },
  // Rows: what each kind's keys mean.
  { id: "logs", scope: "row", kinds: ["pods"], keys: ["l"], match: ["l"], bar: "logs" },
  { id: "pinLogs", scope: "row", kinds: ["pods"], keys: ["Shift L"], match: ["L", "l"], shift: true, bar: "pin a log" },
  // Not a row action: Shell moves the keyboard into the logs.
  { id: "enterLogs", scope: "row", keys: ["Alt ↓"], match: ["ArrowDown"], alt: true, bar: "into the logs" },
  { id: "previousLogs", scope: "row", kinds: ["pods"], keys: ["p"], match: ["p"], bar: "previous logs" },
  { id: "shell", operator: true, scope: "row", kinds: ["pods"], keys: ["s"], match: ["s"], bar: "shell" },
  { id: "scale", operator: true, scope: "row", kinds: SCALABLE, keys: ["s"], match: ["s"], bar: "scale" },
  { id: "restart", operator: true, scope: "row", kinds: RESTARTABLE, keys: ["r"], match: ["r"], bar: "restart" },
  { id: "workloadLogs", scope: "row", kinds: RESTARTABLE, keys: ["l"], match: ["l"], bar: "logs" },
  { id: "portForward", operator: true, scope: "row", kinds: ["pods", "services"], keys: ["f"], match: ["f"], bar: "port-forward" },
  { id: "cordon", operator: true, scope: "row", kinds: ["nodes"], keys: ["c"], match: ["c"], bar: "cordon" },
  { id: "uncordon", operator: true, scope: "row", kinds: ["nodes"], keys: ["u"], match: ["u"] },
  { id: "drain", operator: true, scope: "row", kinds: ["nodes"], keys: ["r"], match: ["r"], bar: "drain" },
  { id: "nodeShell", operator: true, scope: "row", kinds: ["nodes"], keys: ["s"], match: ["s"], bar: "node shell" },
  // Ruling R38: on a secret's row, x opens the Describe tab on its first key; on a key, x reveals it.
  { id: "reveal", operator: true, scope: "row", kinds: ["secrets"], keys: ["x"], match: ["x"], bar: "reveal" },
  // Anywhere outside a field, the editor or a terminal.
  { id: "kinds", scope: "global", keys: [":"], match: [":"], bar: "kinds" },
  { id: "palette", scope: "global", keys: ["Ctrl K"], match: ["k", "K"], ctrl: true, bar: "commands" },
  { id: "filter", scope: "global", keys: ["/"], match: ["/"], bar: "filter" },
  { id: "newYaml", scope: "global", keys: ["n"], match: ["n"] },
  { id: "help", scope: "global", keys: ["?"], match: ["?"] },
  { id: "deleteFocused", operator: true, scope: "global", keys: ["Ctrl Del"], macKeys: ["⌘ ⌫"] },
  // In an open review (a change, a bulk delete, a debug container or node shell ask).
  { id: "confirmReview", scope: "global", keys: ["Ctrl Enter"], macKeys: ["⌘ Enter"], match: ["Enter"], ctrl: true },
  // In the logs zone: a log pane, or anything else in the dock.
  { id: "scrollLog", scope: "logs", keys: ["↑ ↓", "PgUp PgDn"] },
  { id: "logEnds", scope: "logs", keys: ["Home", "End"] },
  { id: "sessionTabs", scope: "logs", keys: ["←", "→"] },
  { id: "searchLogs", scope: "logs", keys: ["Ctrl F"], match: ["f", "F"], ctrl: true, bar: "search logs" },
  { id: "nextMatch", scope: "logs", keys: ["Enter"] },
  { id: "previousMatch", scope: "logs", keys: ["Shift", "Enter"] },
  { id: "jumpLive", scope: "logs", keys: ["G"], match: ["G"] },
  { id: "pinFollow", scope: "logs", keys: ["Shift L"], match: ["L", "l"], shift: true },
  { id: "backToTable", scope: "logs", keys: ["Esc"], match: ["Escape"] },
  { id: "leaveLogs", scope: "logs", keys: ["Alt ↑"], match: ["ArrowUp"], alt: true },
  // In the dock.
  { id: "layout", scope: "dock", keys: ["Ctrl \\"], match: ["\\"], code: ["Backslash"], ctrl: true },
  // In the Monitoring app; the "?" sheet lists them only there.
  // Ctrl K comes here too while Monitoring is shown (Shell sends it to Monitoring's Find).
  { id: "monitoringFind", scope: "monitoring", keys: ["/", "Ctrl K"], macKeys: ["/", "⌘ K"], match: ["/"] },
  { id: "monitoringTree", scope: "monitoring", keys: ["↑ ↓", "← →", "Enter"] },
  { id: "monitoringNewDashboard", scope: "monitoring", keys: ["N"], match: ["n", "N"] },
  { id: "monitoringImport", scope: "monitoring", keys: ["I"], match: ["i", "I"] },
  // On a dashboard. Ctrl S and Ctrl Enter also work from its fields while editing; letters never do.
  { id: "dashboardEdit", scope: "dashboard", keys: ["e"], match: ["e"] },
  { id: "dashboardViews", scope: "dashboard", keys: ["1–3"], match: ["1", "2", "3"] },
  { id: "dashboardTime", scope: "dashboard", keys: ["t"], match: ["t"] },
  { id: "dashboardRefresh", scope: "dashboard", keys: ["r"], match: ["r"] },
  { id: "dashboardSave", scope: "dashboard", keys: ["Ctrl S"], macKeys: ["⌘ S"], match: ["s", "S"], ctrl: true },
  { id: "dashboardUndo", scope: "dashboard", keys: ["Ctrl Z"], macKeys: ["⌘ Z"], match: ["z", "Z"], ctrl: true },
  { id: "panelFocus", scope: "dashboard", keys: ["← → ↑ ↓"], match: ARROWS },
  { id: "panelMove", scope: "dashboard", keys: ["Shift ← → ↑ ↓"], match: ARROWS, shift: true },
  { id: "panelResize", scope: "dashboard", keys: ["Ctrl Shift ← → ↑ ↓"], macKeys: ["⌘ Shift ← → ↑ ↓"], match: ARROWS, ctrl: true, shift: true },
  { id: "panelSettings", scope: "dashboard", keys: ["Enter"], match: ["Enter"] },
  { id: "panelAdd", scope: "dashboard", keys: ["a"], match: ["a"] },
  { id: "addPanelPick", scope: "dashboard", keys: ["↑ ↓ ← →", "Enter"], match: ["ArrowUp", "ArrowDown", "ArrowLeft", "ArrowRight", "Enter"] },
  { id: "suggestionsFocus", scope: "dashboard", keys: ["s"], match: ["s"] },
  // Matched with isDeleteKey, like deleteFocused.
  { id: "panelRemove", scope: "dashboard", keys: ["Ctrl Del"], macKeys: ["⌘ ⌫"] },
  { id: "panelDuplicate", scope: "dashboard", keys: ["d"], match: ["d"] },
  { id: "panelLeave", scope: "dashboard", keys: ["Esc"], match: ["Escape"] },
  { id: "queryRun", scope: "dashboard", keys: ["Ctrl Enter"], macKeys: ["⌘ Enter"], match: ["Enter"], ctrl: true },
  { id: "chartCrosshair", scope: "dashboard", keys: ["← →"], match: ["ArrowLeft", "ArrowRight"] },
  { id: "tableSort", scope: "dashboard", keys: ["Enter"], match: ["Enter"] },
  { id: "logLabels", scope: "dashboard", keys: ["Enter"], match: ["Enter"] },
  { id: "exploreQuery", scope: "explore", keys: ["q"], match: ["q"] },
  { id: "exploreBrowse", scope: "explore", keys: ["b"], match: ["b"] },
  { id: "exploreLogs", scope: "explore", keys: ["l"], match: ["l"] },
  { id: "exploreTime", scope: "explore", keys: ["t"], match: ["t"] },
  { id: "exploreRun", scope: "explore", keys: ["Ctrl Enter"], macKeys: ["⌘ Enter"], match: ["Enter"], ctrl: true },
  { id: "exploreEnter", scope: "explore", keys: ["Enter"], match: ["Enter"] },
  { id: "exploreAdd", scope: "explore", keys: ["a"], match: ["a"] },
  { id: "exploreWindow", scope: "explore", keys: ["Shift ← →"], match: ["ArrowLeft", "ArrowRight"], shift: true },
  { id: "exploreShowAll", scope: "explore", keys: ["Esc"], match: ["Escape"] },
  { id: "alertsViews", scope: "alerts", keys: ["1–4"], match: ["1", "2", "3", "4"] },
  { id: "alertsMove", scope: "alerts", keys: ["↑ ↓"], match: ["ArrowUp", "ArrowDown"] },
  { id: "alertSilence", scope: "alerts", keys: ["s"], match: ["s"] },
  { id: "alertsDetails", scope: "alerts", keys: ["Enter"], match: ["Enter"] },
  { id: "alertsList", scope: "alerts", keys: ["Esc"], match: ["Escape"] },
  { id: "alertsSave", scope: "alerts", keys: ["Ctrl Enter"], macKeys: ["⌘ Enter"], match: ["Enter"], ctrl: true },
  // Email and Calendar read their own keys (EmailApp.tsx, Dialog.tsx, CalendarApp.tsx); listed here for the "?" sheet only.
  { id: "emailSearch", scope: "email", keys: ["/"] },
  { id: "emailUndo", scope: "email", keys: ["z"] },
  { id: "emailSend", scope: "email", keys: ["Ctrl Enter"], macKeys: ["⌘ Enter"] },
  { id: "emailStep", scope: "email", keys: ["j", "k"] },
  { id: "emailReply", scope: "email", keys: ["r", "a"] },
  { id: "emailArchive", scope: "email", keys: ["e"] },
  { id: "emailDelete", scope: "email", keys: ["#"] },
  { id: "emailFlag", scope: "email", keys: ["s"] },
  { id: "calendarViews", scope: "calendar", keys: ["w", "m", "d", "a"] },
  { id: "calendarToday", scope: "calendar", keys: ["t"] },
  { id: "calendarStep", scope: "calendar", keys: ["p", "n"] },
  { id: "calendarNew", scope: "calendar", keys: ["c"] },
];

const BY_ID = new Map(SHORTCUTS.map((s) => [s.id, s]));

function byId(id: ShortcutId): Shortcut {
  return BY_ID.get(id)!;
}

/** Whether a shortcut acts on rows of this kind. */
export function appliesTo(s: Shortcut, kindKey: string): boolean {
  return s.kinds === undefined || s.kinds.includes(kindKey);
}

/** Every shortcut that means something while this kind is on screen, in the registry's order. */
export function shortcutsFor(kindKey: string): Shortcut[] {
  return SHORTCUTS.filter((s) => appliesTo(s, kindKey));
}

/** Where the keyboard is: the table, the dock (logs and its controls), or a shell's terminal. */
export type KeyboardZone = "table" | "logs" | "shell";

export interface BarItem { id: ShortcutId; keys: readonly string[]; text: string }

/** A Mac (and iPhone or iPad): where the keycaps show \u2318 and \u232b. */
export function isMac(): boolean {
  return /Mac|iPhone|iPad/.test(navigator.platform || navigator.userAgent);
}

/** The keycaps drawn for a shortcut, e.g. ["Ctrl D"]; macOS shows `macKeys` where given. */
export function keysFor(s: Shortcut | ShortcutId, mac: boolean = isMac()): readonly string[] {
  const sc = typeof s === "string" ? byId(s) : s;
  return mac && sc.macKeys ? sc.macKeys : sc.keys;
}

/** Kinds with no delete: a Helm release is removed by Helm, an event expires by itself. */
export const NO_DELETE: ReadonlySet<string> = new Set(["helm-releases", "events"]);

const item = (id: ShortcutId, mac: boolean, text: string, keys?: readonly string[]): BarItem => ({ id, keys: keys ?? keysFor(id, mac), text });

/**
 * The strip along the bottom for a keyboard zone. Table: this kind's keys, into the logs, delete,
 * then the page's own. Logs: what works inside the dock. Shell: only the way out, since every
 * other key (Esc too) is the terminal's.
 */
export function barFor(kindKey: string | undefined, zone: KeyboardZone, mac: boolean = isMac(), readOnly = false): BarItem[] {
  if (zone === "shell") return [item("leaveLogs", mac, "back to the table")];
  if (zone === "logs") {
    return [
      item("scrollLog", mac, "scroll"),
      item("logEnds", mac, "top / live end"),
      item("sessionTabs", mac, "switch tab"),
      item("searchLogs", mac, "search"),
      item("pinFollow", mac, "pin this log"),
      item("deleteFocused", mac, "close the tab"),
      item("backToTable", mac, "back to the table", ["Esc", "Alt \u2191"]),
    ];
  }
  // Someone without Operator is not shown the keys that would be refused.
  const rows = kindKey === undefined ? [] : shortcutsFor(kindKey).filter((s) => s.scope === "row" && s.bar !== undefined && s.id !== "enterLogs" && !(readOnly && s.operator));
  return [
    ...rows.map((s) => item(s.id, mac, s.bar!)),
    item("enterLogs", mac, "into the logs"),
    // One delete key is named: Ctrl D, the one the button shows. Ctrl Del still works and is in "?".
    ...(readOnly || (kindKey !== undefined && NO_DELETE.has(kindKey)) ? [] : [item("delete", mac, "delete")]),
    item("kinds", mac, "kinds"),
    item("palette", mac, "commands"),
    item("filter", mac, "filter"),
  ];
}

type Pressed = { key: string; code?: string; ctrlKey: boolean; metaKey: boolean; altKey: boolean; shiftKey?: boolean };

/** Match the key or physical code, with Alt and Ctrl (or Cmd) held exactly when required. */
export function pressed(id: ShortcutId, e: Pressed): boolean {
  const s = byId(id);
  if (e.altKey !== !!s.alt || !!s.ctrl !== (e.ctrlKey || e.metaKey) || (s.alt && e.shiftKey)) return false;
  if (s.shift && e.shiftKey !== true) return false;
  // Shift with a lower-case letter (Caps Lock on, or automation) is Shift+letter, never the plain key.
  if (!s.shift && e.shiftKey && e.key.length === 1 && e.key !== e.key.toUpperCase()) return false;
  return (s.match?.includes(e.key) ?? false) || (e.code !== undefined && (s.code?.includes(e.code) ?? false));
}

/** Ctrl+Delete, or Cmd+Backspace: both on every platform, only the keycaps differ. */
export function isDeleteKey(e: Pressed): boolean {
  if (e.altKey || e.shiftKey) return false;
  return (e.key === "Delete" && e.ctrlKey && !e.metaKey) || (e.key === "Backspace" && e.metaKey && !e.ctrlKey);
}

/**
 * The row shortcut a key press means on a row of this kind, among the actions the row offers
 * (`available`); moving and closing are always there. `s` scales a deployment and opens a shell in
 * a pod: only one of them is ever available.
 */
export function rowShortcut(e: Pressed, kindKey: string, available: readonly string[]): ShortcutId | undefined {
  if (isDeleteKey(e)) return available.includes("delete") ? "delete" : undefined;
  return SHORTCUTS.find(
    (s) =>
      s.scope === "row" &&
      s.id !== "enterLogs" &&
      appliesTo(s, kindKey) &&
      (s.id === "move" || s.id === "close" || available.includes(s.id)) &&
      pressed(s.id, e),
  )?.id;
}

/**
 * The change tool a key press means, among the tools the open details offer (`r` restarts a
 * deployment and drains a node). Ctrl D is the one with a modifier.
 */
export function toolShortcut(e: Pressed, available: readonly ShortcutId[]): ShortcutId | undefined {
  if (isDeleteKey(e)) return available.includes("delete") ? "delete" : undefined;
  return available.find((id) => pressed(id, e));
}

export function capsOf(id: ShortcutId): readonly string[] {
  return keysFor(id);
}

/** A terminal (xterm): every key typed there is the shell's, Ctrl K and Ctrl F included. */
export function inTerminal(el: EventTarget | null): boolean {
  return el instanceof Element && el.closest(".xterm") !== null;
}

/** Keys typed into a field, the YAML editor (contenteditable) or a terminal belong to it. */
export function isEditable(el: EventTarget | null): boolean {
  if (inTerminal(el)) return true;
  if (!(el instanceof HTMLElement)) return false;
  if (el.tagName === "INPUT" || el.tagName === "TEXTAREA" || el.tagName === "SELECT") return true;
  return el.isContentEditable || el.closest('[contenteditable=""], [contenteditable="true"], [contenteditable="plaintext-only"]') !== null;
}

/**
 * Whether a page-wide key may act: not typed into something, not under a modal dialog. `inFields`:
 * an Alt chord that no field uses (the tab keys) acts from a field too, but never from a terminal.
 */
export function pageKey(e: KeyboardEvent, inFields = false): boolean {
  const typing = (el: EventTarget | null) => (inFields ? inTerminal(el) : isEditable(el));
  if (e.defaultPrevented || typing(e.target) || typing(document.activeElement)) return false;
  return document.querySelector('[aria-modal="true"]') === null;
}

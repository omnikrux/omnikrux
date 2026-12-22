import { APPS } from "../shell/apps";
import type { AppId } from "../shell/workspace";
/**
 * The one list of keyboard shortcuts. The table reads its row keys here, the inspector its tool
 * keys, the palette its keycaps, the dock and the log pane their keys, the shortcut bar its strip
 * and the "?" sheet every group. A key can mean something else on another kind (`s` is a shell on
 * a pod, scale on a deployment, a node shell on a node), so row keys name their kinds. Keys typed
 * in a field, the editor or a terminal are never shortcuts (`isEditable`).
 */

export type ShortcutId =
  | "apps" | "assistant" | "newTab" | "closeTab" | "nextTab" | "previousTab" | "back" | "forward"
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
  | "emailSearch" | "emailUndo" | "emailSend"
  | "calendarViews" | "calendarToday" | "calendarStep" | "calendarNew"
  | "alertsViews" | "alertsMove" | "alertSilence" | "alertsDetails" | "alertsList" | "alertsSave";

export interface Shortcut {
  id: ShortcutId;
  /** As drawn on the keycaps. */
  keys: string[];
  /** The keycaps on macOS, where they differ. */
  macKeys?: string[];
  /** For the "?" sheet. */
  label: string;
  /**
   * Where it works: on a table row (and in its open details), anywhere on the page, in a log pane,
   * in the dock, in the Monitoring app, on a Monitoring dashboard, in Explore or on the Alerts page.
   * Also the "?" sheet's group.
   */
  scope: "row" | "global" | "logs" | "dock" | "shell" | "monitoring" | "dashboard" | "explore" | "alerts" | "email" | "calendar";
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
  { id:"assistant",scope:"shell",keys:["Alt A"],code:["KeyA"],label:"Open or minimize the assistant",alt:true },
  { id:"apps",scope:"shell",keys:["Alt 1–9"],label:`Switch app (${APPS.map(a=>`${a.label} ${a.key}`).join(", ")})`,alt:true },
  { id:"newTab",scope:"shell",keys:["Alt T"],label:"New tab",code:["KeyT"],alt:true },
  { id:"closeTab",scope:"shell",keys:["Alt W"],label:"Close tab",code:["KeyW"],alt:true },
  { id:"nextTab",scope:"shell",keys:["Alt PgDn"],label:"Next tab",match:["PageDown"],alt:true },
  { id:"previousTab",scope:"shell",keys:["Alt PgUp"],label:"Previous tab",match:["PageUp"],alt:true },
  { id:"back",scope:"shell",keys:["Alt ←"],label:"Back in this tab",match:["ArrowLeft"],alt:true },
  { id:"forward",scope:"shell",keys:["Alt →"],label:"Forward in this tab",match:["ArrowRight"],alt:true },
  { id:"moveKind",scope:"shell",keys:["←","→"],label:"Move between kinds",match:["ArrowLeft","ArrowRight"] },
  // Rows: moving and the details, on every kind.
  { id: "move", scope: "row", keys: ["↑", "↓"], match: ["ArrowUp", "ArrowDown"], label: "Move between rows", bar: "move" },
  { id: "details", scope: "row", keys: ["Enter"], match: ["Enter", "d"], label: "Open or close the details (d too)", bar: "details" },
  { id: "close", scope: "row", keys: ["Esc"], match: ["Escape"], label: "Close the details" },
  { id: "yaml", scope: "row", keys: ["y"], match: ["y"], label: "Open the details on the YAML tab" },
  { id: "detailTab", scope: "row", keys: ["1–4"], match: ["1", "2", "3", "4"], label: "While the details are open: Describe, YAML, Events or Metrics (y opens YAML too)" },
  { id: "edit", scope: "row", keys: ["e"], match: ["e"], label: "Edit the YAML" },
  { id: "reviewEdit", scope: "row", keys: ["Ctrl Enter"], macKeys: ["⌘ Enter"], match: ["Enter"], ctrl: true, label: "In the YAML editor: review the changes (Esc leaves the editor; ← → between Review changes and Discard)" },
  { id: "delete", operator: true, scope: "row", keys: ["Ctrl Del"], macKeys: ["⌘ ⌫"], match: ["d", "D"], ctrl: true, label: "Delete" },
  // Rows: what each kind's keys mean.
  { id: "logs", scope: "row", kinds: ["pods"], keys: ["l"], match: ["l"], label: "Logs of the selected pod (they follow the row you select)", bar: "logs" },
  { id: "pinLogs", scope: "row", kinds: ["pods"], keys: ["Shift L"], match: ["L", "l"], shift: true, label: "Pin the selected pod's log as its own tab", bar: "pin a log" },
  // Not a row action: Shell moves the keyboard into the logs.
  { id: "enterLogs", scope: "row", keys: ["Alt ↓"], match: ["ArrowDown"], alt: true, label: "Move the keyboard into the logs", bar: "into the logs" },
  { id: "previousLogs", scope: "row", kinds: ["pods"], keys: ["p"], match: ["p"], label: "Previous logs (the run before the last restart)", bar: "previous logs" },
  { id: "shell", operator: true, scope: "row", kinds: ["pods"], keys: ["s"], match: ["s"], label: "Shell in the selected pod", bar: "shell" },
  { id: "scale", operator: true, scope: "row", kinds: SCALABLE, keys: ["s"], match: ["s"], label: "Scale", bar: "scale" },
  { id: "restart", operator: true, scope: "row", kinds: RESTARTABLE, keys: ["r"], match: ["r"], label: "Restart every pod", bar: "restart" },
  { id: "workloadLogs", scope: "row", kinds: RESTARTABLE, keys: ["l"], match: ["l"], label: "Logs of all its pods", bar: "logs" },
  { id: "portForward", operator: true, scope: "row", kinds: ["pods", "services"], keys: ["f"], match: ["f"], label: "Port-forward", bar: "port-forward" },
  { id: "cordon", operator: true, scope: "row", kinds: ["nodes"], keys: ["c"], match: ["c"], label: "Cordon the node", bar: "cordon" },
  { id: "uncordon", operator: true, scope: "row", kinds: ["nodes"], keys: ["u"], match: ["u"], label: "Uncordon the node" },
  { id: "drain", operator: true, scope: "row", kinds: ["nodes"], keys: ["r"], match: ["r"], label: "Drain the node", bar: "drain" },
  { id: "nodeShell", operator: true, scope: "row", kinds: ["nodes"], keys: ["s"], match: ["s"], label: "Shell on the node", bar: "node shell" },
  // Ruling R38: on a secret's row, x opens the Describe tab on its first key; on a key, x reveals it.
  { id: "reveal", scope: "row", kinds: ["secrets"], keys: ["x"], match: ["x"], label: "Go to the secret's keys, then reveal the focused one", bar: "reveal" },
  // Anywhere outside a field, the editor or a terminal.
  { id: "kinds", scope: "global", keys: [":"], match: [":"], label: "Jump to any kind", bar: "kinds" },
  { id: "palette", scope: "global", keys: ["Ctrl K"], match: ["k", "K"], ctrl: true, label: "Commands: kinds, views and the selected row's actions", bar: "commands" },
  { id: "filter", scope: "global", keys: ["/"], match: ["/"], label: "Filter rows", bar: "filter" },
  { id: "newYaml", scope: "global", keys: ["n"], match: ["n"], label: "New from YAML, on a resource list" },
  { id: "help", scope: "global", keys: ["?"], match: ["?"], label: "Show all shortcuts" },
  { id: "deleteFocused", operator: true, scope: "global", keys: ["Ctrl Del"], macKeys: ["⌘ ⌫"], label: "Delete what has the focus: a resource row (reviewed first) or a dock tab" },
  // In an open review (a change, a bulk delete, a debug container or node shell ask).
  { id: "confirmReview", scope: "global", keys: ["Ctrl Enter"], macKeys: ["⌘ Enter"], match: ["Enter"], ctrl: true, label: "Confirm the open review (Enter on its focused button too)" },
  // In the logs zone: a log pane, or anything else in the dock.
  { id: "scrollLog", scope: "logs", keys: ["↑ ↓", "PgUp PgDn"], label: "Scroll the log by a line or a page" },
  { id: "logEnds", scope: "logs", keys: ["Home", "End"], label: "Top of the log, or its live end (G too)" },
  { id: "sessionTabs", scope: "logs", keys: ["←", "→"], label: "Switch between dock tabs" },
  { id: "searchLogs", scope: "logs", keys: ["Ctrl F"], match: ["f", "F"], ctrl: true, label: "Search logs", bar: "search logs" },
  { id: "nextMatch", scope: "logs", keys: ["Enter"], label: "Next match" },
  { id: "previousMatch", scope: "logs", keys: ["Shift", "Enter"], label: "Previous match" },
  { id: "jumpLive", scope: "logs", keys: ["G"], match: ["G"], label: "Jump to live" },
  { id: "pinFollow", scope: "logs", keys: ["Shift L"], match: ["L", "l"], shift: true, label: "Pin the follow log's pod as its own tab" },
  { id: "backToTable", scope: "logs", keys: ["Esc"], match: ["Escape"], label: "Back to the table, same row (never closes a log)" },
  { id: "leaveLogs", scope: "logs", keys: ["Alt ↑"], match: ["ArrowUp"], alt: true, label: "Back to the table, from a log or a shell" },
  // In the dock.
  { id: "layout", scope: "dock", keys: ["Ctrl \\"], match: ["\\"], code: ["Backslash"], ctrl: true, label: "Switch the bottom dock between one pane and side by side" },
  // In the Monitoring app; the "?" sheet lists them only there.
  // Ctrl K comes here too while Monitoring is shown (Shell sends it to Monitoring's Find).
  { id: "monitoringFind", scope: "monitoring", keys: ["/", "Ctrl K"], macKeys: ["/", "⌘ K"], match: ["/"], label: "Find a project, group, source, dashboard or ready-made view" },
  { id: "monitoringTree", scope: "monitoring", keys: ["↑ ↓", "← →", "Enter"], label: "In the sidebar: move, close or open a group, open the item" },
  { id: "monitoringNewDashboard", scope: "monitoring", keys: ["N"], match: ["n", "N"], label: "New dashboard" },
  { id: "monitoringImport", scope: "monitoring", keys: ["I"], match: ["i", "I"], label: "Import dashboards" },
  // On a dashboard. Ctrl S and Ctrl Enter also work from its fields while editing; letters never do.
  { id: "dashboardEdit", scope: "dashboard", keys: ["e"], match: ["e"], label: "Edit the dashboard" },
  { id: "dashboardViews", scope: "dashboard", keys: ["1–3"], match: ["1", "2", "3"], label: "Dashboard, JSON or Versions" },
  { id: "dashboardTime", scope: "dashboard", keys: ["t"], match: ["t"], label: "Pick the time range" },
  { id: "dashboardRefresh", scope: "dashboard", keys: ["r"], match: ["r"], label: "Refresh now" },
  { id: "dashboardSave", scope: "dashboard", keys: ["Ctrl S"], macKeys: ["⌘ S"], match: ["s", "S"], ctrl: true, label: "While editing (in fields too): save the dashboard" },
  { id: "dashboardUndo", scope: "dashboard", keys: ["Ctrl Z"], macKeys: ["⌘ Z"], match: ["z", "Z"], ctrl: true, label: "While editing: undo the last change" },
  { id: "panelFocus", scope: "dashboard", keys: ["← → ↑ ↓"], match: ARROWS, label: "While editing: move between panels" },
  { id: "panelMove", scope: "dashboard", keys: ["Shift ← → ↑ ↓"], match: ARROWS, shift: true, label: "While editing: move the panel one step" },
  { id: "panelResize", scope: "dashboard", keys: ["Ctrl Shift ← → ↑ ↓"], macKeys: ["⌘ Shift ← → ↑ ↓"], match: ARROWS, ctrl: true, shift: true, label: "While editing: make the panel narrower, wider, shorter or taller" },
  { id: "panelSettings", scope: "dashboard", keys: ["Enter"], match: ["Enter"], label: "While editing: open the panel's settings" },
  { id: "panelAdd", scope: "dashboard", keys: ["a"], match: ["a"], label: "While editing: add a panel (type what you want to see)" },
  { id: "addPanelPick", scope: "dashboard", keys: ["↑ ↓ ← →", "Enter"], match: ["ArrowUp", "ArrowDown", "ArrowLeft", "ArrowRight", "Enter"], label: "In Add panel: move between results by row or card and add one (Ctrl+End: Empty panel; Esc clears, then closes)" },
  { id: "suggestionsFocus", scope: "dashboard", keys: ["s"], match: ["s"], label: "While editing: show the suggestions and go to them" },
  // Matched with isDeleteKey, like deleteFocused.
  { id: "panelRemove", scope: "dashboard", keys: ["Ctrl Del"], macKeys: ["⌘ ⌫"], label: "While editing: remove the panel from the draft" },
  { id: "panelDuplicate", scope: "dashboard", keys: ["d"], match: ["d"], label: "While editing: duplicate the panel" },
  { id: "panelLeave", scope: "dashboard", keys: ["Esc"], match: ["Escape"], label: "Close the panel's settings, then go to Save dashboard" },
  { id: "queryRun", scope: "dashboard", keys: ["Ctrl Enter"], macKeys: ["⌘ Enter"], match: ["Enter"], ctrl: true, label: "In a query: run it now; in the JSON: review the changes" },
  { id: "chartCrosshair", scope: "dashboard", keys: ["← →"], match: ["ArrowLeft", "ArrowRight"], label: "On a chart: move the crosshair; Esc hides it" },
  { id: "tableSort", scope: "dashboard", keys: ["Enter"], match: ["Enter"], label: "On a table column: sort by it" },
  { id: "logLabels", scope: "dashboard", keys: ["Enter"], match: ["Enter"], label: "On a log line: show its labels" },
  { id: "exploreQuery", scope: "explore", keys: ["q"], match: ["q"], label: "Go to the query" },
  { id: "exploreBrowse", scope: "explore", keys: ["b"], match: ["b"], label: "Go to the metric or log stream list" },
  { id: "exploreLogs", scope: "explore", keys: ["l"], match: ["l"], label: "Go to the log lines" },
  { id: "exploreTime", scope: "explore", keys: ["t"], match: ["t"], label: "Pick the time range" },
  { id: "exploreRun", scope: "explore", keys: ["Ctrl Enter"], macKeys: ["⌘ Enter"], match: ["Enter"], ctrl: true, label: "In the query: run it now" },
  { id: "exploreEnter", scope: "explore", keys: ["Enter"], match: ["Enter"], label: "In the query: run it (Shift+Enter starts a new line)" },
  { id: "exploreAdd", scope: "explore", keys: ["a"], match: ["a"], label: "Add the query to a dashboard" },
  { id: "exploreWindow", scope: "explore", keys: ["Shift ← →"], match: ["ArrowLeft", "ArrowRight"], shift: true, label: "On the chart: select a time window for the log lines" },
  { id: "exploreShowAll", scope: "explore", keys: ["Esc"], match: ["Escape"], label: "On the chart: show all log lines again" },
  { id: "alertsViews", scope: "alerts", keys: ["1–3"], match: ["1", "2", "3"], label: "Rules, Silences or Contact points" },
  { id: "alertsMove", scope: "alerts", keys: ["↑ ↓"], match: ["ArrowUp", "ArrowDown"], label: "In the rule list: move and show the rule" },
  { id: "alertSilence", scope: "alerts", keys: ["s"], match: ["s"], label: "Silence the selected alert" },
  { id: "alertsDetails", scope: "alerts", keys: ["Enter"], match: ["Enter"], label: "In the rule list: go to the rule's details" },
  { id: "alertsList", scope: "alerts", keys: ["Esc"], match: ["Escape"], label: "In the details: back to the rule list" },
  { id: "alertsSave", scope: "alerts", keys: ["Ctrl Enter"], macKeys: ["⌘ Enter"], match: ["Enter"], ctrl: true, label: "In a rule, silence or contact point form: save it" },
  // Email and Calendar read their own keys (EmailApp.tsx, Dialog.tsx, CalendarApp.tsx); listed here for the "?" sheet only.
  { id: "emailSearch", scope: "email", keys: ["/"], label: "Search mail" },
  { id: "emailUndo", scope: "email", keys: ["z"], label: "Undo an Archive or Move, while its notice shows" },
  { id: "emailSend", scope: "email", keys: ["Ctrl Enter"], macKeys: ["⌘ Enter"], label: "In a message or a dialog: send or confirm" },
  { id: "calendarViews", scope: "calendar", keys: ["w", "m", "d", "a"], label: "Week, month, day or agenda view" },
  { id: "calendarToday", scope: "calendar", keys: ["t"], label: "Go to today" },
  { id: "calendarStep", scope: "calendar", keys: ["p", "n"], label: "Previous or next period" },
  { id: "calendarNew", scope: "calendar", keys: ["c"], label: "New event" },
];

const BY_ID = new Map(SHORTCUTS.map((s) => [s.id, s]));

function byId(id: ShortcutId): Shortcut {
  return BY_ID.get(id)!;
}

/** Whether a shortcut acts on rows of this kind. */
function appliesTo(s: Shortcut, kindKey: string): boolean {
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

export type ShortcutGroup = readonly [title: string, rows: readonly Shortcut[]];

const GROUP_TITLES: Record<Shortcut["scope"], string> = { shell: "Apps and tabs", row: "Table", global: "Anywhere", logs: "Logs", dock: "Dock", monitoring: "Monitoring", dashboard: "Dashboards", explore: "Explore", alerts: "Alerts", email: "Email", calendar: "Calendar" };

/**
 * The "?" sheet: every group, each with its shortcuts; `kindKey` narrows the row keys to that kind's.
 * Email, Calendar, Audit and Settings list only the app switch and "?". `installed`: the app ids this hub runs.
 * The Monitoring, Dashboards, Explore and Alerts groups are there only while Monitoring is shown (`app`).
 * Monitoring has no table, kinds or palette: its sheet leaves out the Table group and those rows
 * ("/" and Ctrl K are its Find), and lists Alt+Down (into the logs) under Anywhere.
 */
export function allGroups(kindKey?: string, app?: AppId, installed?: readonly string[]): ShortcutGroup[] {
  const monitoring = app === "monitoring";
  // Email, Calendar, Audit and Settings have no table keys: the app switch and "?" work everywhere, plus the app's own.
  const plain = ["today", "email", "calendar", "infra", "compliance", "secops", "audit", "settings"].includes(app!);
  const scopes: Shortcut["scope"][] = app === "email" ? ["shell", "email", "global"] : app === "calendar" ? ["shell", "calendar", "global"] : plain ? ["shell", "global"] : monitoring ? ["shell", "monitoring", "dashboard", "explore", "alerts", "global", "logs", "dock"] : ["shell", "row", "logs", "global", "dock"];
  // Monitoring has no table, kinds, palette, dock or reviews, and the apps beside it only the switch and "?".
  const shown = (s: Shortcut, scope: Shortcut["scope"]) => s.scope === scope && (plain
    ? scope === "email" || scope === "calendar" || s.id === "apps" || s.id === "help" || s.id === "assistant" || s.id === "palette"
    : !monitoring || !["moveKind", "kinds", "palette", "filter", "newYaml", "deleteFocused", "confirmReview"].includes(s.id));
  // An app this hub does not run has no key to list.
  const label = (s: Shortcut) => s.id === "apps" && installed
    ? { ...s, label: `Switch app (${APPS.filter((a) => !HUB_RUN.has(a.id) || installed.includes(a.id)).map((a) => `${a.label} ${a.key}`).join(", ")})` }
    : s;
  return scopes.map((scope) => [
    GROUP_TITLES[scope],
    SHORTCUTS.filter((s) => shown(s, scope) && (kindKey === undefined || appliesTo(s, kindKey))).map(label),
  ]);
}

/** The apps the hub may or may not run (Audit and Settings are the hub's own). */
const HUB_RUN = new Set<AppId>(["kubernetes", "monitoring", "email", "calendar", "infra", "compliance", "secops"]);

/** Every group with every shortcut, whatever the kind. */
export const ALL_GROUPS: readonly ShortcutGroup[] = allGroups();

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

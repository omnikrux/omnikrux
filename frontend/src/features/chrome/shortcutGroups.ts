import { APPS } from "../shell/apps";
import type { AppId } from "../shell/workspace";
import { appliesTo, SHORTCUTS, type Shortcut, type ShortcutId } from "./shortcuts";

/** What each shortcut does, as the "?" sheet says it. A missing id fails the type check. */
const LABELS: Record<ShortcutId, string> = {
  apps: `Switch app (${APPS.filter(a=>a.key).map(a=>`${a.label} ${a.key}`).join(", ")})`,
  assistant: "Open or minimize the OmniKrux assistant",
  chatSend: "Chat: send the message",
  chatNewLine: "Chat: new line in the message",
  chatStop: "Chat: stop the answer (closes a menu first)",
  chatEditLast: "Chat: in an empty box, edit your last message",
  chatSearch: "Chat: search your chats",
  chatNew: "Chat: start a new chat",
  terminal: "Open or minimize the agent terminal window",
  splitRight: "Agent terminal: split the pane to the right",
  splitDown: "Agent terminal: split the pane downward",
  nextPane: "Agent terminal: go to the next pane",
  newTab: "New tab",
  closeTab: "Close tab",
  nextTab: "Next tab",
  previousTab: "Previous tab",
  back: "Back in this tab",
  forward: "Forward in this tab",
  move: "Move between rows",
  moveKind: "Move between kinds",
  details: "Open or close the details (d too)",
  close: "Close the details",
  yaml: "Open the details on the YAML tab",
  detailTab: "While the details are open: Describe, YAML, Events or Metrics (y opens YAML too)",
  edit: "Edit the YAML",
  reviewEdit: "In the YAML editor: review the changes (Esc leaves the editor; ← → between Review changes and Discard)",
  delete: "Delete",
  logs: "Logs of the selected pod (they follow the row you select)",
  previousLogs: "Previous logs (the run before the last restart)",
  shell: "Shell in the selected pod",
  portForward: "Port-forward",
  scale: "Scale",
  restart: "Restart every pod",
  workloadLogs: "Logs of all its pods",
  cordon: "Cordon the node",
  uncordon: "Uncordon the node",
  drain: "Drain the node",
  nodeShell: "Shell on the node",
  reveal: "Go to the secret's keys, then reveal the focused one",
  filter: "Filter rows",
  newYaml: "New from YAML, on a resource list",
  kinds: "Jump to any kind",
  palette: "Commands: kinds, views and the selected row's actions",
  help: "Show all shortcuts",
  searchLogs: "Search logs",
  nextMatch: "Next match",
  previousMatch: "Previous match",
  jumpLive: "Jump to live",
  layout: "Switch the bottom dock between one pane and side by side",
  pinLogs: "Pin the selected pod's log as its own tab",
  enterLogs: "Move the keyboard into the logs",
  deleteFocused: "Delete what has the focus: a resource row (reviewed first) or a dock tab",
  backToTable: "Back to the table, same row (never closes a log)",
  scrollLog: "Scroll the log by a line or a page",
  logEnds: "Top of the log, or its live end (G too)",
  pinFollow: "Pin the follow log's pod as its own tab",
  leaveLogs: "Back to the table, from a log or a shell",
  sessionTabs: "Switch between dock tabs",
  confirmReview: "Confirm the open review (Enter on its focused button too)",
  monitoringFind: "Find a project, group, dashboard or source",
  monitoringTree: "In the sidebar: move, close or open a group, open the item",
  monitoringNewDashboard: "New dashboard",
  monitoringImport: "Import dashboards",
  dashboardEdit: "Edit the dashboard",
  dashboardViews: "Dashboard, JSON or Versions",
  dashboardTime: "Pick the time range",
  dashboardRefresh: "Refresh now",
  dashboardSave: "While editing (in fields too): save the dashboard",
  dashboardUndo: "While editing: undo the last change",
  panelFocus: "While editing: move between panels",
  panelMove: "While editing: move the panel one step",
  panelResize: "While editing: make the panel narrower, wider, shorter or taller",
  panelSettings: "While editing: open the panel's settings",
  panelAdd: "While editing: add a panel (type what you want to see)",
  panelRemove: "While editing: remove the panel from the draft",
  panelDuplicate: "While editing: duplicate the panel",
  panelLeave: "Close the panel's settings, then go to Save dashboard",
  queryRun: "In a query: run it now; in the JSON: review the changes",
  chartCrosshair: "On a chart: move the crosshair; Esc hides it",
  tableSort: "On a table column: sort by it",
  logLabels: "On a log line: show its labels",
  addPanelPick: "In Add panel: move between results by row or card and add one (Ctrl+End: Empty panel; Esc clears, then closes)",
  suggestionsFocus: "While editing: show the suggestions and go to them",
  exploreQuery: "Go to the query",
  exploreBrowse: "Go to the metric or log stream list",
  exploreLogs: "Go to the log lines",
  exploreTime: "Pick the time range",
  exploreRun: "In the query: run it now",
  exploreEnter: "In the query: run it (Shift+Enter starts a new line)",
  exploreAdd: "Add the query to a dashboard",
  exploreWindow: "On the chart: select a time window for the log lines",
  exploreShowAll: "On the chart: show all log lines again",
  emailSearch: "Search mail",
  emailUndo: "Undo an Archive or Move, while its notice shows",
  emailSend: "In a message or a dialog: send or confirm",
  emailStep: "Next or previous conversation",
  emailReply: "Reply, or reply all (needs Operator)",
  emailArchive: "Archive the open conversation (needs Operator)",
  emailDelete: "Delete the open conversation (needs Operator)",
  emailFlag: "Flag or unflag the open conversation (needs Operator)",
  calendarViews: "Week, month, day or agenda view",
  calendarToday: "Go to today",
  calendarStep: "Previous or next period",
  calendarNew: "New event",
  alertsViews: "Rules, Incidents, Silences or Contact points",
  alertsMove: "In the rule list: move and show the rule",
  alertSilence: "Silence the selected alert",
  alertsDetails: "In the rule list: go to the rule's details",
  alertsList: "In the details: back to the rule list",
  alertsSave: "In a rule, silence or contact point form: save it",
};

export type ShortcutGroup = readonly [title: string, rows: readonly (Shortcut & { label: string })[]];

const GROUP_TITLES: Record<Shortcut["scope"], string> = { shell: "Apps and tabs", row: "Table", global: "Anywhere", logs: "Logs", dock: "Dock", monitoring: "Monitoring", dashboard: "Dashboards", explore: "Explore", alerts: "Alerts", email: "Email", calendar: "Calendar", agents: "Agent terminal", chat: "Chat" };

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
  const plain = ["today", "email", "calendar", "infra", "compliance", "secops", "agents", "assistant", "audit", "settings", "incidents", "changes"].includes(app!);
  const scopes: Shortcut["scope"][] = app === "email" ? ["shell", "email", "global"] : app === "calendar" ? ["shell", "calendar", "global"] : app === "agents" ? ["shell", "agents", "global"] : app === "assistant" ? ["shell", "chat", "global"] : plain ? ["shell", "global"] : monitoring ? ["shell", "monitoring", "dashboard", "explore", "alerts", "global", "logs", "dock"] : ["shell", "row", "logs", "global", "dock"];
  // Monitoring has no table, kinds, palette, dock or reviews, and the apps beside it only the switch and "?".
  const shown = (s: Shortcut, scope: Shortcut["scope"]) => s.scope === scope && (s.id !== "terminal" || !installed || installed.includes("agents")) && (plain
    ? scope === "email" || scope === "calendar" || scope === "agents" || scope === "chat" || s.id === "terminal" || s.id === "apps" || s.id === "help" || s.id === "assistant" || s.id === "palette"
    : !monitoring || !["moveKind", "kinds", "palette", "filter", "newYaml", "deleteFocused", "confirmReview"].includes(s.id));
  // An app this hub does not run has no key to list.
  const label = (s: Shortcut) => ({ ...s, label: s.id === "apps" && installed ? `Switch app (${APPS.filter((a) => a.key && (!HUB_RUN.has(a.id) || installed.includes(a.id))).map((a) => `${a.label} ${a.key}`).join(", ")})` : LABELS[s.id] });
  return scopes.map((scope) => [
    GROUP_TITLES[scope],
    SHORTCUTS.filter((s) => shown(s, scope) && (kindKey === undefined || appliesTo(s, kindKey))).map(label),
  ]);
}

/** The apps the hub may or may not run (Audit and Settings are the hub's own). */
const HUB_RUN = new Set<AppId>(["kubernetes", "monitoring", "email", "calendar", "infra", "compliance", "secops", "agents", "assistant"]);

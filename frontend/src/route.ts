// The backend's kind keys: a DNS subdomain (kubectl's resource name), or the virtual helm-releases.
const KIND_KEY = /^[a-z0-9]([-a-z0-9]*[a-z0-9])?(\.[a-z0-9]([-a-z0-9]*[a-z0-9])?)*$/;

export function isKindKey(key: string): boolean {
  return key.length <= 253 && KIND_KEY.test(key);
}

export const HUB_SECTIONS = ["address", "mail-accounts", "channels", "cloud-accounts"] as const;
export type HubSection = (typeof HUB_SECTIONS)[number];
export const SETTINGS_TABS = ["kubernetes", "monitoring", "email", "calendar", "infra", "assistant"] as const;
/** Every page of Settings, in menu order; the app pages are SETTINGS_TABS. */
export type SettingsTab = "account" | "look" | "people" | "tokens" | "sessions" | "clusters" | "cloud-accounts" | "mail-accounts" | "channels"
  | "address" | "sign-in" | "encryption" | "audit" | "compliance" | "apps" | (typeof SETTINGS_TABS)[number];
export type HashTarget = { app: import("./features/shell/workspace").AppId; tab?: string; section?: HubSection; settingsTab?: SettingsTab; missing?: string; rule?: string; incident?: string; newIncident?: IncidentDraft; dashboard?: DashboardLink; query?: Record<string, string> } | { legacyKind: string; select?: KindSelect } | null;
/** The New incident form, filled from an address: anyone can write one, so each part is read on its own. */
export interface IncidentDraft { title?: string; severity?: "critical" | "warning" | "info"; link?: string }
/** An address inside this OmniKrux, as the server accepts it for an incident. */
const IN_APP = /^#(\/|kind=)[A-Za-z0-9_.~%&=?/:+-]*$/;
export function incidentDraft(x: { title?: unknown; severity?: unknown; link?: unknown }): IncidentDraft {
  const out: IncidentDraft = {};
  if (typeof x.title === "string" && x.title.trim() && x.title.length <= 200) out.title = x.title;
  if (x.severity === "critical" || x.severity === "warning" || x.severity === "info") out.severity = x.severity;
  if (typeof x.link === "string" && x.link.length <= 500 && IN_APP.test(x.link)) out.link = x.link;
  return out;
}
export function incidentDraftHash(d: IncidentDraft): string {
  return `#/monitoring/incidents?${new URLSearchParams({ ...d })}`;
}
/** One object in a kind's list (#kind=<kind>?cluster=&namespace=&name=&uid=): filtered to it, opened by uid. */
export interface KindSelect { cluster: string; namespace?: string; name?: string; uid?: string }
/** What a dashboard address carries over the saved dashboard: only the parts that read. */
export interface DashboardLink {
  id: string;
  time?: { from: string; to: string };
  /** `null` is "off". */
  refresh?: string | null;
  vars?: Record<string, string[] | "all">;
}
const REFRESHES = ["10s", "30s", "1m", "5m", "15m", "1h"];
const ALL = "$__all";
function readTime(t: string): boolean {
  if (/^now(-[0-9]+[smhdwMy])?$/.test(t)) return true;
  const ms = /^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z$/.test(t) ? Date.parse(t) : NaN;
  return !Number.isNaN(ms) && new Date(ms).toISOString().startsWith(t.slice(0, 19));
}
const UNIT_MS: Record<string, number> = { s: 1e3, m: 6e4, h: 36e5, d: 864e5, w: 6048e5, M: 2592e6, y: 31536e6 };
/** A time end in ms, for ordering only (a month is 30 days, a year 365: close enough to tell forwards from backwards). */
function endMs(t: string): number {
  const rel = /^now(?:-([0-9]+)([smhdwMy]))?$/.exec(t);
  return rel ? Date.now() - (rel[1] ? Number(rel[1]) * UNIT_MS[rel[2]] : 0) : Date.parse(t);
}
/** `#/monitoring/dashboard/<id>?from&to&refresh&var-<name>`; a part that does not read is left out (the saved one stands). */
function dashboardLink(id: string, query: string): DashboardLink {
  const q = new URLSearchParams(query);
  const link: DashboardLink = { id };
  const from = q.get("from"), to = q.get("to");
  if (from !== null && to !== null && readTime(from) && readTime(to) && endMs(from) < endMs(to)) link.time = { from, to };
  const refresh = q.get("refresh");
  if (refresh === "off") link.refresh = null;
  else if (refresh !== null && REFRESHES.includes(refresh)) link.refresh = refresh;
  for (const name of new Set([...q.keys()].filter((k) => k.startsWith("var-") && k.length > 4))) {
    if (name === "var-__proto__") continue; // would set the prototype of the vars, not a variable
    const values = q.getAll(name);
    (link.vars ??= {})[name.slice(4)] = values.includes(ALL) ? "all" : values.filter((v) => v !== "");
  }
  return link;
}
/** The address of an open dashboard: its id, then only what differs from the saved dashboard. */
export function dashboardHash(view: { id: string; time?: { from: string; to: string }; refresh?: string | null; vars?: Record<string, string[] | "all"> }): string {
  const q = new URLSearchParams();
  if (view.time) { q.set("from", view.time.from); q.set("to", view.time.to); }
  if (view.refresh !== undefined) q.set("refresh", view.refresh ?? "off");
  for (const [name, value] of Object.entries(view.vars ?? {})) {
    if (value === "all") q.append(`var-${name}`, ALL);
    else if (value.length === 0) q.append(`var-${name}`, "");
    else for (const v of value) q.append(`var-${name}`, v);
  }
  const text = q.toString();
  return `#/monitoring/dashboard/${encodeURIComponent(view.id)}${text ? `?${text}` : ""}`;
}
const ID_PART = /^[A-Za-z0-9_-]{1,64}$/;
/** The pod Explore was opened from, and where its "back" goes. */
export interface PodRef { cluster: string; namespace: string; name: string; uid?: string }
const K8S_NAME = /^[a-z0-9]([a-z0-9.-]{0,251}[a-z0-9])?$/;
export function podRef(cluster?: string | null, namespace?: string | null, name?: string | null, uid?: string | null): PodRef | null {
  if (!cluster || !namespace || !name || !ID_PART.test(cluster) || !K8S_NAME.test(namespace) || !K8S_NAME.test(name)) return null;
  return { cluster, namespace, name, ...(uid && ID_PART.test(uid) && { uid }) };
}
/** The pod in Kubernetes: its list filtered to it; with the uid it opens too. */
export function podHash(p: PodRef): string {
  return `#kind=pods?${new URLSearchParams({ cluster: p.cluster, namespace: p.namespace, name: p.name, ...(p.uid && { uid: p.uid }) })}`;
}
/** The parts of an Explore address that read: a query up to 10000 characters, a project and a source id, a range that runs forwards. */
function exploreQuery(text: string): Record<string, string> {
  const q = new URLSearchParams(text);
  const out: Record<string, string> = {};
  const expr = q.get("expr");
  if (expr && expr.length <= 10000) out.expr = expr;
  for (const key of ["project", "source"]) { const v = q.get(key); if (v && ID_PART.test(v)) out[key] = v; }
  const from = q.get("from"), to = q.get("to");
  if (from !== null && to !== null && readTime(from) && readTime(to) && endMs(from) < endMs(to)) { out.from = from; out.to = to; }
  const pod = podRef(q.get("cluster"), q.get("namespace"), q.get("pod"), q.get("uid"));
  if (pod) Object.assign(out, { cluster: pod.cluster, namespace: pod.namespace, pod: pod.name, ...(pod.uid && { uid: pod.uid }) });
  return out;
}
/** The address of Explore as it is now: the query, project, source and range (relative ranges stay relative). */
export function exploreHash(view: { expr?: string; project?: string; source?: string; time?: { from: string; to: string }; pod?: PodRef }): string {
  const q = new URLSearchParams();
  for (const [k, v] of Object.entries({ expr: view.expr, project: view.project, source: view.source, from: view.time?.from, to: view.time?.to, cluster: view.pod?.cluster, namespace: view.pod?.namespace, pod: view.pod?.name, uid: view.pod?.uid })) if (v) q.set(k, v);
  const text = q.toString();
  return `#/monitoring/explore${text ? `?${text}` : ""}`;
}
/** The audit log's address: its filters, so a reload keeps them. */
export function auditHash(filters: import("./features/audit/useAudit").AuditFilters): string {
  const q = new URLSearchParams(Object.entries(filters).filter(([, v]) => v !== "")).toString();
  return `#/audit${q ? `?${q}` : ""}`;
}
export function parseHash(hash: string): HashTarget {
  if (hash === "#audit" || hash === "#/audit") return { app: "audit" };
  const audit = /^#\/audit\?(.*)$/.exec(hash);
  if (audit) return { app: "audit", query: Object.fromEntries(new URLSearchParams(audit[1])) };
  if (hash === "#/today") return { app: "today" };
  if (hash === "#/incidents") return { app: "incidents" };
  // The page reads its own filters from the address.
  if (hash === "#/changes" || hash.startsWith("#/changes?")) return { app: "changes" };
  if (hash === "#/settings") return { app: "settings" };
  // Addresses from before the section menu still open: General was the first page, Accounts held mail.
  if (hash === "#/settings/general") return { app: "settings" };
  if (hash === "#/settings/accounts") return { app: "settings", settingsTab: "mail-accounts" };
  const settingsTab = /^#\/settings\/(account|look|people|tokens|sessions|clusters|sign-in|encryption|audit|compliance|apps|kubernetes|monitoring|email|calendar|infra|assistant)$/.exec(hash);
  if (settingsTab) return { app: "settings", settingsTab: settingsTab[1] as SettingsTab };
  const section = /^#\/settings\/(address|mail-accounts|channels|cloud-accounts)(?:\?(.*))?$/.exec(hash);
  if (section) return { app: "settings", section: section[1] as HubSection, query: Object.fromEntries(new URLSearchParams(section[2] ?? "")) };
  // A page name nobody knows: Settings opens and says so, and the shell leaves the address to it.
  const missing = /^#\/settings\/([^/?#]+)/.exec(hash);
  if (missing) { try { return { app: "settings", missing: decodeURIComponent(missing[1]) }; } catch { return { app: "settings", missing: missing[1] }; } }
  if (hash === "#/kubernetes") return { app: "kubernetes" };
  if (hash === "#/monitoring") return { app: "monitoring" };
  // A firing alert's notice: #/monitoring/alerts/<rule id> opens that rule in Alerts.
  const rule = /^#\/monitoring\/alerts\/([^/?]+)$/.exec(hash);
  if (rule) { try { return { app: "monitoring", rule: decodeURIComponent(rule[1]) }; } catch { return null; } }
  // An incident's notice or Today row: #/monitoring/incidents/<id> opens it in Alerts, Incidents.
  const incident = /^#\/monitoring\/incidents\/([^/?]+)$/.exec(hash);
  if (incident) { try { return { app: "monitoring", incident: decodeURIComponent(incident[1]) }; } catch { return null; } }
  const draft = /^#\/monitoring\/incidents\?(.*)$/.exec(hash);
  if (draft) return { app: "monitoring", newIncident: incidentDraft(Object.fromEntries(new URLSearchParams(draft[1]))) };
  const dashboard = /^#\/monitoring\/dashboard\/([^/?]+)(?:\?(.*))?$/.exec(hash);
  if (dashboard) { try { return { app: "monitoring", dashboard: dashboardLink(decodeURIComponent(dashboard[1]), dashboard[2] ?? "") }; } catch { return null; } }
  // Email, Calendar, Cloud, Compliance and Security read their own part of the address (#/email/folder/<path>); the shell accepts any of them.
  const own = /^#\/(email|calendar|infra|compliance|secops|agents|assistant)(\/|$)/.exec(hash);
  if (own) return { app: own[1] as "email" };
  // #/monitoring/explore?expr=&project=&source=&from=&to=: Explore as it was; each part is read on its own and a part that does not read is dropped.
  const explore = /^#\/monitoring\/explore\?(.*)$/.exec(hash);
  if (explore) { const query = exploreQuery(explore[1]); return { app: "monitoring", tab: "explore", ...(Object.keys(query).length > 0 ? { query } : {}) }; }
  const tab = /^#\/(kubernetes|monitoring)\/([^/]+)$/.exec(hash);
  if (tab) { try { return { app: tab[1] as "kubernetes" | "monitoring", tab: decodeURIComponent(tab[2]) }; } catch { return null; } }
  const kind = /^#kind=([^?]+)(?:\?(.*))?$/.exec(hash);
  if (!kind || !isKindKey(kind[1])) return null;
  const q = new URLSearchParams(kind[2] ?? "");
  const cluster = q.get("cluster");
  if (!cluster) return { legacyKind: kind[1] };
  const pick = (k: "namespace" | "name" | "uid") => q.get(k) || undefined;
  return { legacyKind: kind[1], select: { cluster, namespace: pick("namespace"), name: pick("name"), uid: pick("uid") } };
}
export function hashFor(app: import("./features/shell/workspace").AppId, tabId?: string): string {
  return `#/${app}${(app === "kubernetes" || app === "monitoring") && tabId ? `/${encodeURIComponent(tabId)}` : ""}`;
}
/** The address of a Settings page; without one, the bare Settings address (the first page you can see). */
export const settingsHash = (tab?: SettingsTab) => tab ? `#/settings/${tab}` : "#/settings";

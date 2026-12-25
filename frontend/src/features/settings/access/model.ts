/** People, roles and tokens: the hub's shapes and the rules that turn grants into chips and back. */
import type { Role, Scope } from "../../../api/session";

export type Spec = { role: Role; app: string } & Scope;
export type Held = { role: Role; app: string; scope: Scope | null };
export type SubjectKind = "user" | "group";
export type GrantRow = Held & { id: string; subject_kind: SubjectKind; subject: string };
export type Person = { id: string; kind: "sso" | "local" | "break_glass"; name: string; email: string | null; username?: string | null; groups: string[]; totp?: boolean; last_seen_at: string | null };
export type People = { users: Person[]; grants: GrantRow[] };
export type Invite = { id: string; email: string | null; name: string; grants: Held[]; reset: boolean; created_by: string | null; created_at: string; expires_at: string };
/** What the hub answers for a new invite or a reset: the link is shown once. */
export type MadeInvite = { invite: Invite; link: string };

export const APPS: Record<string, string> = { omnikrux: "OmniKrux", kubernetes: "Kubernetes", monitoring: "Monitoring", email: "Email", calendar: "Calendar", infra: "Cloud", compliance: "Compliance", secops: "Security", assistant: "OmniKrux assistant" };
/** One chip or one drawer choice for the same role everywhere: it is stored as one grant per app. */
export const ALL_APPS = "*";
/** Every app but the Assistant: what "all apps" meant before the Assistant could be granted. */
export const ALL_BUT_ASSISTANT = "*-assistant";
const appsIn = (app: string) => Object.keys(APPS).filter(a => app === ALL_APPS || a !== "assistant");

export const ROLES: { id: Role; name: string; words: string }[] = [
  { id: "admin", name: "Admin", words: "Everything in the app, including who has access" },
  { id: "operator", name: "Operator", words: "Look and act: restart, scale, apply. Approves another person's change when a second person must" },
  { id: "viewer", name: "Viewer", words: "Look only" },
  { id: "auditor", name: "Auditor", words: "Look only, plus the audit log and evidence export" },
  { id: "member", name: "Member", words: "Only their own Compliance tasks" },
];
/** The plain choices of the invite, each a set of grants. */
/** Each choice says itself in one short line; `reach` is the full reach, shown only for the chosen one, naming installed apps only. */
export const PRESETS: { id: string; name: string; words: string; reach(has: (app: string) => boolean): string; grants: Spec[] }[] = [
  { id: "look", name: "Looks at everything", words: "Sees everything, changes nothing.", reach: () => "Viewer on every app and Auditor on OmniKrux, so they also read and export the audit log: for leads, PMs and auditors.", grants: [...Object.keys(APPS).map(app => ({ role: "viewer" as const, app })), { role: "auditor", app: "omnikrux" }] },
  { id: "change", name: "Makes changes", words: "Applies reviewed changes and approves another person's.",
    reach: has => { const acts = ["kubernetes", "infra", "monitoring"].filter(has).map(a => APPS[a]); return `${acts.length ? `Operator in ${acts.join(", ").replace(/, ([^,]*)$/, " and $1")}, Viewer in the other apps` : "Operator where changes are made, Viewer in the other apps"}: applies reviewed changes and approves another person's change. Every change is in the audit log.`; },
    grants: Object.keys(APPS).map(app => ({ role: ["kubernetes", "infra", "monitoring"].includes(app) ? "operator" : "viewer", app })) },
  { id: "mail", name: "Mail and calendar only", words: "Sends their own mail, edits their own events.", reach: () => "Operator on Email and Calendar, nothing else. Operator also reaches what is shared: mailboxes shared with them (send, move, delete, folders, templates) and, in Calendar, every event and task, checklists, maintenance windows and change freezes, on-call shifts, people and time off that everyone sees. Give it on purpose.", grants: ["email", "calendar"].map(app => ({ role: "operator" as const, app })) },
  { id: "run", name: "Runs OmniKrux", words: "Everything, plus people, sign-in and settings.", reach: () => "Admin on every app.", grants: Object.keys(APPS).map(app => ({ role: "admin", app })) },
];

export const roleName = (role: Role) => ROLES.find(r => r.id === role)?.name ?? role;

/** Why a page or control is refused: "You have Viewer on OmniKrux. This needs Auditor." */
export function refusal(grants: { role: Role; app: string }[], app: string, need: Role, needs = "This needs"): string {
  const title = APPS[app] ?? app;
  const held = ROLES.find(r => grants.some(g => g.app === app && g.role === r.id));
  return `${held ? `You have ${held.name} on ${title}` : `You have no role on ${title}`}. ${needs} ${roleName(need)}.`;
}

/** Cluster and environment ids in words. */
export type Names = { cluster(id: string): string; environment(id: string): string };

export function scopeWords(app: string, scope: Scope | null, names: Names): string {
  if (app === ALL_APPS) return "all apps";
  if (app === ALL_BUT_ASSISTANT) return "all apps except the OmniKrux assistant";
  const title = APPS[app] ?? app;
  if (app === "kubernetes") return `${title}, ${scope?.cluster ? names.cluster(scope.cluster) + (scope.namespace ? ` / ${scope.namespace}` : "") : "all clusters"}`;
  if (app === "infra" && scope?.environment) return `${title}, ${names.environment(scope.environment)}`;
  return title;
}

export type Chip = { key: string; role: Role; app: string; scope: Scope | null; ids: string[] };

const whole = (g: Held) => !g.scope?.cluster && !g.scope?.namespace && !g.scope?.environment;

/** A role held unscoped on every app is one "all apps" chip (or "all apps except the OmniKrux assistant", as
 * granted before the Assistant was in the list); everything else is a chip per grant. */
export function chips(grants: (Held & { id?: string })[]): Chip[] {
  const out: Chip[] = [];
  const merged = new Set<Held>();
  for (const { id: role } of ROLES) {
    const held = (app: string) => grants.filter(g => g.role === role && g.app === app && whole(g));
    const app = held("assistant").length ? ALL_APPS : ALL_BUT_ASSISTANT;
    const everywhere = appsIn(app).map(held);
    if (everywhere.some(found => found.length === 0)) continue;
    const all = everywhere.flat();
    all.forEach(g => merged.add(g));
    out.push({ key: `all-${role}`, role, app, scope: null, ids: all.flatMap(g => g.id ?? []) });
  }
  grants.forEach((g, i) => { if (!merged.has(g)) out.push({ key: g.id ?? String(i), role: g.role, app: g.app, scope: g.scope, ids: g.id ? [g.id] : [] }); });
  return out;
}

/** What the drawer holds. An empty list of clusters or environments means all of them. */
export type Choice = { role: Role; app: string; clusters: string[]; onlySome: boolean; namespaces: string[]; environments: string[] };

export const emptyChoice = (app = "kubernetes"): Choice => ({ role: "viewer", app, clusters: [], onlySome: false, namespaces: [], environments: [] });

export const choiceOf = (chip: Chip): Choice => ({
  ...emptyChoice(chip.app),
  role: chip.role,
  clusters: chip.scope?.cluster ? [chip.scope.cluster] : [],
  onlySome: !!chip.scope?.namespace,
  namespaces: chip.scope?.namespace ? [chip.scope.namespace] : [],
  environments: chip.scope?.environment ? [chip.scope.environment] : [],
});

/** The grants a choice stands for. Empty while "Only some" has no namespace: never widen to all. */
export function specs({ role, app, clusters, onlySome, namespaces, environments }: Choice): Spec[] {
  if (app === ALL_APPS || app === ALL_BUT_ASSISTANT) return appsIn(app).map(a => ({ role, app: a }));
  if (app === "kubernetes" && clusters.length) {
    if (clusters.length === 1 && onlySome) return namespaces.map(namespace => ({ role, app, cluster: clusters[0], namespace }));
    return clusters.map(cluster => ({ role, app, cluster }));
  }
  if (app === "infra" && environments.length) return environments.map(environment => ({ role, app, environment }));
  return [{ role, app }];
}

export const same = (g: Held, s: Spec) => g.role === s.role && g.app === s.app &&
  (["cluster", "namespace", "environment"] as const).every(k => (g.scope?.[k] ?? null) === (s[k] ?? null));

/** What saving a choice takes: new grants first, then the ones of the edited chip that it no longer names. */
export function plan(held: GrantRow[], editing: string[], wanted: Spec[]): { add: Spec[]; remove: string[] } {
  return {
    add: wanted.filter(s => !held.some(g => same(g, s))),
    remove: held.filter(g => editing.includes(g.id) && !wanted.some(s => same(g, s))).map(g => g.id),
  };
}

/** The hub's own grant goes last: removing it first would take away the right to remove the rest. */
export const removalOrder = (ids: string[], grants: GrantRow[]) => {
  const hub = new Set(grants.filter(g => g.app === "omnikrux").map(g => g.id));
  return [...ids].sort((x, y) => Number(hub.has(x)) - Number(hub.has(y)));
};

export const initials = (name: string) => name.split(/[\s\-_.@]+/).filter(Boolean).slice(0, 2).map(w => w[0]).join("").toUpperCase() || "?";

import type { Change, Definition, DefType, LinkKind } from "./api";

export interface Field { name: string; label: string; type: "text" | "number" | "bool" | "select" | "list" | "rows"; options?: string[]; unit?: string; fields?: Field[]; start?: unknown }
const text = (name: string, label: string, start = ""): Field => ({ name, label, type: "text", start });
const num = (name: string, label: string, start: number, unit?: string): Field => ({ name, label, type: "number", start, unit });
const bool = (name: string, label: string, start = false): Field => ({ name, label, type: "bool", start });
const pick = (name: string, label: string, options: string[]): Field => ({ name, label, type: "select", options, start: options[0] });
const rows = (name: string, label: string, fields: Field[]): Field => ({ name, label, type: "rows", fields, start: [] });
const list = (name: string, label: string): Field => ({ name, label, type: "list", start: [] });

/** The ten types of the first version, in palette order, with the core fields of each. */
export const TYPES: { id: DefType; label: string; slug: string; fields: Field[] }[] = [
  { id: "network", label: "Network", slug: "net", fields: [text("cidr", "Address range", "10.0.0.0/16"), rows("subnets", "Subnets", [text("name", "Name"), text("cidr", "Address range"), text("zone", "Zone"), bool("public", "Public")])] },
  { id: "firewall", label: "Firewall", slug: "fw", fields: [rows("rules", "Rules", [pick("direction", "Direction", ["in", "out"]), pick("protocol", "Protocol", ["tcp", "udp", "icmp", "all"]), text("ports", "Ports", "443"), text("peer", "From or to (range or name)", "0.0.0.0/0"), pick("action", "Action", ["allow", "deny"])])] },
  { id: "vm", label: "VM", slug: "vm", fields: [text("size", "Size"), text("image", "Image"), num("disk_gb", "System disk", 30, "GB"), bool("public_ip", "Public address")] },
  { id: "disk", label: "Disk", slug: "disk", fields: [num("size_gb", "Size", 50, "GB"), text("disk_type", "Disk type")] },
  { id: "database", label: "Database", slug: "db", fields: [pick("engine", "Engine", ["postgres", "mysql"]), text("version", "Version"), text("size", "Size"), num("storage_gb", "Storage", 20, "GB"), num("backups_days", "Backups", 7, "days"), bool("public", "Open to the internet")] },
  { id: "bucket", label: "Bucket", slug: "bucket", fields: [bool("public", "Open to the internet"), bool("versioning", "Versioning"), bool("encryption", "Encryption", true)] },
  { id: "load_balancer", label: "Load balancer", slug: "lb", fields: [pick("scheme", "Scheme", ["http", "tcp"]), rows("listeners", "Listeners", [num("port", "Port", 80), pick("protocol", "Protocol", ["http", "https", "tcp"]), { name: "certificate_key", label: "Certificate", type: "select", start: "" }])] },
  { id: "certificate", label: "Certificate", slug: "cert", fields: [list("domains", "Domains"), pick("validation", "Proof", ["dns"])] },
  { id: "dns_zone", label: "DNS zone", slug: "zone", fields: [text("domain", "Domain"), rows("records", "Records", [text("name", "Name"), pick("type", "Type", ["A", "AAAA", "CNAME", "MX", "TXT", "NS", "SRV", "CAA"]), num("ttl", "TTL", 300, "s"), list("values", "Values")])] },
  { id: "kubernetes", label: "Kubernetes cluster", slug: "k8s", fields: [text("version", "Version"), rows("node_pools", "Node pools", [text("name", "Name"), text("size", "Size"), num("min", "Fewest nodes", 1), num("max", "Most nodes", 3)])] },
];
export const typeOf = (id: string) => TYPES.find(t => t.id === id);
/** Oracle writes need its private key, which stays in the hub: planned for a later step. */
export const ORACLE_LATER = "Oracle Cloud changes come in a later step.";

export const labelOf = (id: string) => typeOf(id)?.label ?? id;

export const blank = (fields: Field[]) => Object.fromEntries(fields.map(f => [f.name, structuredClone(f.start)]));

/** What each type may connect to. `many` keeps earlier links of that kind. */
export const LINKS: Record<DefType, { kind: LinkKind; to: DefType; label: string; many?: boolean }[]> = {
  network: [], bucket: [], certificate: [],
  firewall: [{ kind: "network", to: "network", label: "Network" }],
  vm: [{ kind: "network", to: "network", label: "Network" }, { kind: "firewall", to: "firewall", label: "Firewall", many: true }],
  disk: [{ kind: "attach", to: "vm", label: "Attached to" }],
  database: [{ kind: "network", to: "network", label: "Network" }, { kind: "firewall", to: "firewall", label: "Firewall", many: true }],
  load_balancer: [{ kind: "network", to: "network", label: "Network" }, { kind: "firewall", to: "firewall", label: "Firewall", many: true }, { kind: "target", to: "vm", label: "Targets", many: true }],
  dns_zone: [{ kind: "record", to: "load_balancer", label: "Points at", many: true }],
  kubernetes: [{ kind: "network", to: "network", label: "Network" }],
};

/** Connects two definitions in whichever direction their types allow; null when they cannot connect. */
export function connect(defs: Definition[], a: string, b: string): Definition[] | null {
  const x = defs.find(d => d.key === a), y = defs.find(d => d.key === b);
  if (!x || !y || a === b) return null;
  for (const [from, to] of [[x, y], [y, x]]) {
    const rule = LINKS[from.type].find(r => r.to === to.type);
    if (!rule) continue;
    const links = [...from.links.filter(l => !(l.kind === rule.kind && (!rule.many || l.to === to.key))), { to: to.key, kind: rule.kind }];
    return defs.map(d => (d.key === from.key ? { ...d, links } : d));
  }
  return null;
}

export function nextKey(defs: Definition[], slug: string, service: string) {
  const base = `${service}-${slug}`.toLowerCase().replace(/[^a-z0-9-]+/g, "-").replace(/^-+/, "");
  const used = new Set(defs.map(d => d.key));
  if (!used.has(base)) return base;
  for (let n = 2; ; n++) if (!used.has(`${base}-${n}`)) return `${base}-${n}`;
}

const listeners = (d: Definition) => (Array.isArray(d.core.listeners) ? d.core.listeners as Record<string, unknown>[] : []);
const rules = (d: Definition) => (Array.isArray(d.core.rules) ? d.core.rules as Record<string, unknown>[] : []);

/** Every place a key is named: links, listener certificates and firewall peers. `to` null removes it. */
function retarget(defs: Definition[], from: string, to: string | null): Definition[] {
  return defs.map(d => {
    const core = { ...d.core };
    if (listeners(d).some(l => l.certificate_key === from)) core.listeners = listeners(d).map(l => (l.certificate_key === from ? { ...l, certificate_key: to ?? "" } : l));
    // A removed peer stays as text: emptying it could widen the rule, and the server's check names it.
    if (to !== null && rules(d).some(r => r.peer === from)) core.rules = rules(d).map(r => (r.peer === from ? { ...r, peer: to } : r));
    return { ...d, core, links: d.links.flatMap(l => (l.to !== from ? [l] : to === null ? [] : [{ ...l, to }])) };
  });
}
export const remove = (defs: Definition[], key: string) => retarget(defs.filter(d => d.key !== key), key, null);
export const rename = (defs: Definition[], from: string, to: string) => retarget(defs.map(d => (d.key === from ? { ...d, key: to } : d)), from, to);
export function keyProblem(defs: Definition[], from: string, to: string) {
  if (!/^[a-z0-9-]+$/.test(to)) return "Use small letters, numbers and dashes.";
  return to !== from && defs.some(d => d.key === to) ? "Another resource has this name." : null;
}

export interface CanvasBlock { id: string; name: string; kind: string; parent: string | null; resource_id: null }
/** Blocks nest in their network; every other link is a line. */
export function diagram(defs: Definition[]) {
  const keys = new Set(defs.map(d => d.key));
  const blocks: CanvasBlock[] = defs.map(d => ({ id: d.key, name: d.key, kind: d.type, parent: d.links.find(l => l.kind === "network" && keys.has(l.to))?.to ?? null, resource_id: null }));
  const lines = defs.flatMap(d => [
    ...d.links.filter(l => l.kind !== "network" && keys.has(l.to)).map(l => ({ a: d.key, b: l.to, label: l.kind })),
    ...listeners(d).filter(l => keys.has(String(l.certificate_key))).map(l => ({ a: String(l.certificate_key), b: d.key, label: String(l.port ?? "") })),
  ]);
  return { blocks, lines };
}

/** Which lines of `now` are new or different from `before` (longest common subsequence). */
export function changedLines(before: string, now: string): boolean[] {
  const a = before.split("\n"), b = now.split("\n");
  // shortcut: quadratic, fine for the few hundred lines an environment renders; use a real diff past a few thousand.
  const t = Array.from({ length: a.length + 1 }, () => new Uint16Array(b.length + 1));
  for (let i = a.length - 1; i >= 0; i--) for (let j = b.length - 1; j >= 0; j--) t[i][j] = a[i] === b[j] ? t[i + 1][j + 1] + 1 : Math.max(t[i + 1][j], t[i][j + 1]);
  const out = b.map(() => true);
  for (let i = 0, j = 0; i < a.length && j < b.length;) {
    if (a[i] === b[j]) { out[j] = false; i++; j++; } else if (t[i + 1][j] >= t[i][j + 1]) i++; else j++;
  }
  return out;
}

export const show = (v: unknown) => (v === null || v === undefined || v === "" ? "nothing" : typeof v === "object" ? JSON.stringify(v) : String(v));
export const destructive = (changes: Change[]) => changes.filter(c => c.action === "delete" || c.action === "replace");
/** An import that matches live is done by applying it; one with fields differs from what was written. */
export const real = (changes: Change[]) => changes.filter(c => c.action !== "none");
export function counts(changes: Change[]) {
  const n = (a: string) => changes.filter(c => c.action === a).length;
  return [[n("create"), "to add"], [n("update"), "to change"], [n("replace"), "to replace"], [n("delete"), "to destroy"], [n("import"), "to import"]]
    .filter(([c]) => c).map(([c, w]) => `${c} ${w}`).join(", ");
}

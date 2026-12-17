import type { Change, Definition, DefType, LinkKind } from "./api";

export interface Field { name: string; label: string; type: "text" | "number" | "bool" | "select" | "list" | "rows"; options?: string[]; unit?: string; fields?: Field[]; start?: unknown }
const text = (name: string, label: string, start = ""): Field => ({ name, label, type: "text", start });
const num = (name: string, label: string, start: number, unit?: string): Field => ({ name, label, type: "number", start, unit });
const bool = (name: string, label: string, start = false): Field => ({ name, label, type: "bool", start });
const pick = (name: string, label: string, options: string[]): Field => ({ name, label, type: "select", options, start: options[0] });
const rows = (name: string, label: string, fields: Field[]): Field => ({ name, label, type: "rows", fields, start: [] });
const list = (name: string, label: string): Field => ({ name, label, type: "list", start: [] });

export interface Example { placeholder: string; values: string[]; hint: string }
type Cloud = "aws" | "azure" | "gcp" | "oci" | "hetzner" | "digitalocean";
// What each free text box takes, per cloud. shortcut: a fixed list, update it as the clouds move on.
const per = (hint: Record<Cloud, string>, values: Record<Cloud, string[]>) => (p: string): Example => {
  const c = (p in values ? p : "aws") as Cloud;
  return { placeholder: values[c][0], values: values[c], hint: hint[c] };
};
const same = (text: string) => ({ aws: text, azure: text, gcp: text, oci: text, hetzner: text, digitalocean: text });
const engines = ["16", "17", "15", "8.4"], kube = ["1.33", "1.34", "1.32"];
const EXAMPLES: Record<string, (provider: string) => Example | undefined> = {
  "vm.size": provider => provider === "proxmox" || provider === "vsphere"
    ? { placeholder: "2x4", values: ["1x2", "2x4", "4x8", "8x16"], hint: "Cores x GiB of memory." }
    : per({ aws: "The instance type.", azure: "The VM size.", gcp: "The machine type.", oci: "The shape.", hetzner: "The server type.", digitalocean: "The droplet size." },
    { aws: ["t3.micro", "t3.small", "t3.medium", "m6i.large"], azure: ["Standard_B1s", "Standard_B2s", "Standard_D2s_v5"], gcp: ["e2-micro", "e2-small", "e2-medium", "n2-standard-2"], oci: ["VM.Standard.E4.Flex", "VM.Standard.A1.Flex"], hetzner: ["cx22", "cx32", "cpx21", "cax11"], digitalocean: ["s-1vcpu-1gb", "s-2vcpu-2gb", "s-2vcpu-4gb", "c-2"] })(provider),
  "vm.image": provider => provider === "vsphere"
    ? { placeholder: "debian-12-template", values: ["debian-12-template"], hint: "The name of the template to clone." }
    : provider === "proxmox"
    ? { placeholder: "9000", values: ["9000", "local:iso/debian-12.img"], hint: "A template VM's ID to clone, or a disk image file on the server." }
    : per({ aws: "The system image for this region, as its id (starts with ami-).", azure: "Written publisher:offer:sku:version.", gcp: "An image family or name.", oci: "The OCID of the image.", hetzner: "An image name.", digitalocean: "An image slug." },
    { aws: ["ami-0123456789abcdef0"], azure: ["Canonical:ubuntu-24_04-lts:server:latest"], gcp: ["debian-cloud/debian-12", "ubuntu-os-cloud/ubuntu-2404-lts-amd64"], oci: ["ocid1.image.oc1..example"], hetzner: ["ubuntu-24.04", "debian-12"], digitalocean: ["ubuntu-24-04-x64", "debian-12-x64"] })(provider),
  "disk.disk_type": provider => provider === "hetzner" || provider === "digitalocean"
    ? { placeholder: "ext4", values: ["ext4", "xfs"], hint: "The file system it is formatted with." }
    : provider === "proxmox" ? { placeholder: "raw", values: ["raw", "qcow2"], hint: "The disk file format. Empty keeps the storage's own." } : undefined,
  "database.version": per(same("The major version, such as 16 for postgres or 8.4 for mysql."), { aws: engines, azure: engines, gcp: engines, oci: engines, hetzner: engines, digitalocean: engines }),
  "database.size": per({ aws: "The instance class.", azure: "The server size with its tier.", gcp: "The machine tier.", oci: "The shape.", hetzner: "", digitalocean: "The database size slug." },
    { aws: ["db.t3.micro", "db.t3.small", "db.t4g.medium", "db.m6g.large"], azure: ["B_Standard_B1ms", "B_Standard_B2s", "GP_Standard_D2s_v3"], gcp: ["db-f1-micro", "db-g1-small", "db-custom-2-7680"], oci: ["MySQL.VM.Standard.E4.1.8GB", "MySQL.VM.Standard.E4.2.32GB"], hetzner: [], digitalocean: ["db-s-1vcpu-1gb", "db-s-1vcpu-2gb", "db-s-2vcpu-4gb"] }),
  "kubernetes.version": per(same("The Kubernetes minor version."), { aws: kube, azure: kube, gcp: kube, oci: ["v1.33.1", "v1.34.1", "v1.32.1"], hetzner: [], digitalocean: ["1.33.1-do.0", "1.32.5-do.0"] }),
  "kubernetes.node_pools.size": per(same("The machine each node runs on."),
    { aws: ["t3.medium", "m6i.large", "m6i.xlarge"], azure: ["Standard_D2s_v5", "Standard_D4s_v5"], gcp: ["e2-medium", "e2-standard-4"], oci: ["VM.Standard.E4.Flex", "VM.Standard.A1.Flex"], hetzner: [], digitalocean: ["s-2vcpu-4gb", "s-4vcpu-8gb"] }),
};
export const exampleOf = (path: string, provider: string) => EXAMPLES[path]?.(provider);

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

// Hetzner sells six of the ten, and a server's disk comes with its type.
const HETZNER: DefType[] = ["network", "firewall", "vm", "disk", "load_balancer", "certificate"];
// A DigitalOcean droplet's disk comes with its size, and it always has a public address.
const FEWER: Record<string, DefType[]> = {
  hetzner: HETZNER,
  cloudflare: ["dns_zone", "certificate"],
  proxmox: ["network", "firewall", "vm", "disk"],
  vsphere: ["network", "vm", "disk"],
  digitalocean: [...HETZNER, "database", "bucket", "dns_zone", "kubernetes"],
};
export const typesFor = (provider: string | undefined) => !FEWER[provider ?? ""] ? TYPES
  : TYPES.filter(t => FEWER[provider!].includes(t.id)).map(t => ({ ...t, fields: t.fields.filter(f => !(f.name === "disk_gb" && provider !== "proxmox" && provider !== "vsphere") && !(f.name === "public_ip" && ["digitalocean", "proxmox", "vsphere"].includes(provider!))
    && !(provider === "vsphere" && ["disk_type", "cidr", "subnets"].includes(f.name))) }));

export const labelOf = (id: string) => typeOf(id)?.label ?? id;
/** The field a problem path such as "core.rules[0].port" belongs to. */
export const topField = (field: string | null) => (field ?? "").replace(/^core./, "").split(/[.[]/)[0];

// A destroyed block is no longer a definition: the plan only has its resource type to go by.
const RESOURCE_TYPES: [RegExp, DefType][] = [
  [/s3_bucket|spaces_bucket|storage_bucket|storage_account|storage_container/, "bucket"], [/db_instance|database_cluster|rds_|sql_|mysql|postgresql/, "database"],
  [/eks_|kubernetes_cluster|container_cluster|containerengine/, "kubernetes"], [/(_lb|_alb|loadbalancer|load_balancer|forwarding_rule)/, "load_balancer"],
  [/certificate|acm_|cloudflare_certificate_pack/, "certificate"], [/route53|dns|digitalocean_(domain|record)|cloudflare_(zone|dns_record)/, "dns_zone"], [/security_group|firewall/, "firewall"],
  [/ebs_volume|_disk|_volume/, "disk"], [/aws_instance|hcloud_server$|droplet$|virtual_machine|compute_instance|core_instance/, "vm"], [/vpc|virtual_network|compute_network|hcloud_network|digitalocean_vpc|core_vcn|subnet/, "network"],
];
export const typeLabel = (type: string | undefined) => (type ? labelOf(RESOURCE_TYPES.find(([re]) => re.test(type))?.[1] ?? type) : "");
/** The scan's group names are plural; a row of one resource is not. */
export const singular = (label: string) => label.replace(/sses$/, "ss").replace(/ies$/, "y").replace(/s$/, "");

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

/** "45 s", "2 min 05 s": how long something has been running. */
export function elapsed(from: string, now: Date) {
  const s = Math.max(0, Math.floor((now.getTime() - new Date(from).getTime()) / 1000));
  return s < 60 ? `${s} s` : `${Math.floor(s / 60)} min ${String(s % 60).padStart(2, "0")} s`;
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

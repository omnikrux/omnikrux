import { existsSync, readFileSync } from "node:fs";
import { join } from "node:path";
import { gzipSync } from "node:zlib";

// Five builds: dist/hub (the shell), dist/kubernetes, dist/monitoring, dist/email, dist/calendar, dist/infra, dist/compliance, dist/secops. The graphs are kept out of dist
// (everything in dist is served). Run from the frontend folder after `node scripts/build.mjs`.
const BUDGET = 560000;
const APPS = ["kubernetes", "monitoring", "email", "calendar", "infra", "compliance", "secops", "assistant", "agents"];
const START_APP = "kubernetes";
const graphs = {};
for (const build of ["hub", ...APPS]) {
  const graphFile = `.cache/omnikrux/startup-graph-${build}.json`;
  if (!existsSync(graphFile)) throw new Error(`Build ${build} did not write its graph (${graphFile}), run the build first`);
  graphs[build] = new Map(JSON.parse(readFileSync(graphFile, "utf8"))
    .chunks.map(chunk => [chunk.file, chunk]));
  if (existsSync(join("dist", build, ".vite"))) throw new Error(`Build metadata in dist/${build}/.vite would be served with the app`);
}
const measure = (build, file) => {
  const code = readFileSync(join("dist", build, file));
  return { bytes: code.byteLength, gzipBytes: gzipSync(code).byteLength };
};

const html = readFileSync("dist/hub/index.html", "utf8");
const importMap = JSON.parse(/<script type="importmap">([\s\S]*?)<\/script>/.exec(html)?.[1] ?? "null")?.imports;
if (!importMap) throw new Error("Missing import map in dist/hub/index.html");

// Every chunk of the initial load, as "build:file". Apps reach the hub through the import map.
const initial = new Set();
function visit(build, file) {
  const key = `${build}:${file}`;
  if (initial.has(key)) return;
  const chunk = graphs[build].get(file);
  if (!chunk) {
    // Not a chunk of this build: a bare or @hub/ specifier served by the hub.
    const target = importMap[file];
    if (build !== "hub" && target) return visit("hub", decodeURIComponent(new URL(target, "https://build.invalid/").pathname.slice(1)));
    throw new Error(`Missing startup chunk: ${file} (${build})`);
  }
  initial.add(key);
  for (const dep of chunk.imports) visit(build, dep);
}
let hasEntry = false;
for (const [tag, kind] of html.matchAll(/<(script|link)\b[^>]*>/gi)) {
  const attrs = new Map(Array.from(tag.matchAll(/([^\s=<>]+)\s*=\s*(?:"([^"]*)"|'([^']*)'|([^\s>]+))/g),
    ([, key, quoted, single, bare]) => [key.toLowerCase(), quoted ?? single ?? bare]));
  const entry = kind.toLowerCase() === "script" && attrs.get("type") === "module";
  const preload = kind.toLowerCase() === "link" && attrs.get("rel")?.split(/\s+/).includes("modulepreload");
  if (!entry && !preload) continue;
  const ref = attrs.get(entry ? "src" : "href");
  if (!ref) throw new Error("Missing startup asset URL: " + tag);
  const url = new URL(ref, "https://build.invalid/index.html");
  if (url.origin !== "https://build.invalid") throw new Error("Unmeasured external startup asset: " + ref);
  visit("hub", decodeURIComponent(url.pathname.slice(1)));
  if (entry) hasEntry = true;
}
if (!hasEntry) throw new Error("Missing HTML module entry");
// The shell plus the Kubernetes start page: the Kubernetes entry and what it imports statically.
visit(START_APP, "entry.js");

let bytes = 0;
let gzipBytes = 0;
for (const build of Object.keys(graphs)) {
  for (const chunk of graphs[build].values()) {
    const size = measure(build, chunk.file);
    chunk.bytes = size.bytes;
    chunk.gzipBytes = size.gzipBytes;
    const eager = initial.has(`${build}:${chunk.file}`);
    if (eager) {
      bytes += size.bytes;
      gzipBytes += size.gzipBytes;
    }
    console.log(eager ? "initial " : "deferred", `${build}/${chunk.file}`, size.bytes, size.gzipBytes);
  }
}
console.log("Initial JavaScript (raw/gzip)", bytes, gzipBytes);

const errors = [];
const all = Object.entries(graphs).flatMap(([build, chunks]) => [...chunks.values()].map(chunk => ({ build, chunk })));
const deferredModules = [
  "/features/audit/AuditView.tsx", "/features/settings/SettingsView.tsx",
  "/features/settings/AccountsSection.tsx", "/features/settings/ClustersSection.tsx",
  "/features/settings/ConnectAccountDialog.tsx", "/features/settings/ImportKubeconfig.tsx",
  "/features/territories/TerritoryTable.tsx", "/features/inspector/Inspector.tsx",
  "/node_modules/@xterm/", "/node_modules/@codemirror/", "/monitoring/MonitoringApp.tsx", "/calendar/CalendarApp.tsx", "/infra/InfraApp.tsx", "/compliance/ComplianceApp.tsx", "/secops/SecopsApp.tsx", "/agents/AgentsApp.tsx",
];
for (const path of deferredModules) {
  const owners = all.filter(({ chunk }) => chunk.modules.some(id => id.includes(path)));
  if (!owners.length || owners.some(({ build, chunk }) => initial.has(`${build}:${chunk.file}`))) errors.push(path);
}

// Each app's screens ship with the app: the hub holds only Monitoring's tab state, never an app entry.
const EAGER_MONITORING = "/src/monitoring/shell/tabState.ts";
// The palette reads `task call bank fri` with the picker's date reader, a pure file loaded only when someone types `task `.
const EAGER_WHEN = "/src/calendar/picker/when.ts";
const inHub = [...graphs.hub.values()].flatMap(chunk => chunk.modules);
const strayInHub = inHub.filter(id => id.includes("/src/email/") || (id.includes("/src/calendar/") && !id.endsWith(EAGER_WHEN)) || id.includes("/src/infra/") || id.includes("/src/compliance/") || id.includes("/src/secops/") || id.includes("/src/agents/") || (id.includes("/src/monitoring/") && !id.endsWith(EAGER_MONITORING))
  || id.includes("/src/features/kubernetes/KubernetesTab"));
if (strayInHub.length) errors.push("app modules in the hub: " + strayInHub.join(", "));

// A module in two builds is a second copy of its state. Stateless packages and Vite's preload helper may repeat.
const REPEAT_OK = ["/@tanstack/react-virtual/", "/@tanstack/virtual-core/", "vite/preload-helper"];
const homes = new Map();
for (const { build, chunk } of all) {
  for (const id of chunk.modules) {
    if (/\.css$/.test(id) || REPEAT_OK.some(ok => id.includes(ok))) continue;
    (homes.get(id) ?? homes.set(id, new Set()).get(id)).add(build);
  }
}
const duplicated = [...homes].filter(([, builds]) => builds.size > 1).map(([id, builds]) => `${id} in ${[...builds].join(" and ")}`);
if (duplicated.length) errors.push("modules built into more than one bundle: " + duplicated.join(", "));

if (bytes > BUDGET) errors.push(`initial JavaScript ${bytes} is over ${BUDGET}`);
if (errors.length) throw new Error(`Startup budget ${BUDGET} bytes; problems: ` + errors.join("; "));

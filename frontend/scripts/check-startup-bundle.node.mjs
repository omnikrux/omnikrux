import assert from "node:assert/strict";
import { execFileSync } from "node:child_process";
import { mkdtempSync, mkdirSync, writeFileSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { test } from "node:test";
import { fileURLToPath } from "node:url";

const checker = fileURLToPath(new URL("./check-startup-bundle.mjs", import.meta.url));
const DEFERRED = [
  "audit/AuditView", "settings/SettingsView", "settings/AccountsSection", "settings/ClustersSection",
  "settings/ConnectAccountDialog", "settings/ImportKubeconfig", "territories/TerritoryTable", "inspector/Inspector",
].map(name => "/src/features/" + name + ".tsx").concat("/node_modules/@xterm/xterm/x", "/node_modules/@codemirror/view/x");

/**
 * A fake build: the hub (entry + one shared module + React + a lazy chunk), the Kubernetes bundle
 * (its entry imports the shared module and React through the import map) and the Monitoring, Email, Calendar and Cloud bundles.
 */
function fixture(t) {
  const dir = mkdtempSync(join(tmpdir(), "omnikrux-startup-"));
  t.after(() => rmSync(dir, { recursive: true, force: true }));
  mkdirSync(join(dir, ".cache/omnikrux"), { recursive: true });
  for (const build of ["hub", "kubernetes", "monitoring", "email", "calendar", "infra", "compliance", "secops", "assistant", "agents"]) mkdirSync(join(dir, "dist", build, "assets"), { recursive: true });
  const chunk = (file, over = {}) => ({ file, entry: false, imports: [], modules: [], ...over });
  const graphs = {
    hub: [
      chunk("assets/index.js", { entry: true, modules: ["/src/main.tsx"] }),
      chunk("assets/shared-x.js", { modules: ["/src/features/shared/x.ts"] }),
      chunk("assets/shared-react.js"),
      chunk("assets/lazy.js", { modules: DEFERRED }),
    ],
    kubernetes: [chunk("entry.js", { entry: true, imports: ["@hub/x", "react"], modules: ["/src/apps/kubernetes/entry.tsx"] })],
    monitoring: [chunk("entry.js", { entry: true, imports: ["@hub/x"], modules: ["/src/apps/monitoring/entry.tsx", "/src/monitoring/MonitoringApp.tsx"] })],
    email: [chunk("entry.js", { entry: true, imports: ["@hub/x"], modules: ["/src/apps/email/entry.tsx", "/src/email/EmailApp.tsx"] })],
    calendar: [chunk("entry.js", { entry: true, imports: ["@hub/x"], modules: ["/src/apps/calendar/entry.tsx", "/src/calendar/CalendarApp.tsx"] })],
    infra: [chunk("entry.js", { entry: true, imports: ["@hub/x"], modules: ["/src/apps/infra/entry.tsx", "/src/infra/InfraApp.tsx"] })],
    compliance: [chunk("entry.js", { entry: true, imports: ["@hub/x"], modules: ["/src/apps/compliance/entry.tsx", "/src/compliance/ComplianceApp.tsx"] })],
    secops: [chunk("entry.js", { entry: true, imports: ["@hub/x"], modules: ["/src/apps/secops/entry.tsx", "/src/secops/SecopsApp.tsx"] })],
    assistant: [chunk("entry.js", { entry: true, imports: ["@hub/x"], modules: ["/src/apps/assistant/entry.tsx", "/src/assistant/AssistantApp.tsx"] })],
    agents: [chunk("entry.js", { entry: true, imports: ["@hub/x"], modules: ["/src/apps/agents/entry.tsx", "/src/agents/AgentsApp.tsx"] })],
  };
  const state = { graphs, preload: "/assets/shared-x.js" };
  const write = () => {
    for (const [build, chunks] of Object.entries(graphs)) {
      writeFileSync(join(dir, ".cache/omnikrux", `startup-graph-${build}.json`), JSON.stringify({ chunks }));
    }
    writeFileSync(join(dir, "dist/hub/index.html"),
      '<script type="importmap">{"imports":{"@hub/x":"/assets/shared-x.js","react":"/assets/shared-react.js"}}</script>'
      + '<script type="module" src="/assets/index.js"></script><link rel="modulepreload" href="' + state.preload + '">');
  };
  write();
  for (const [build, chunks] of Object.entries(graphs)) for (const { file } of chunks) writeFileSync(join(dir, "dist", build, file), " ");
  const run = () => { write(); return execFileSync(process.execPath, [checker], { cwd: dir, encoding: "utf8", stdio: "pipe" }); };
  return { dir, state, graphs, run, size: (build, file, bytes) => writeFileSync(join(dir, "dist", build, file), Buffer.alloc(bytes)) };
}
const fails = (run, pattern) => assert.throws(run, error => { assert.match(String(error.stderr ?? error.message), pattern); return true; });

test("measures the hub's initial files plus the Kubernetes entry and what it imports through the import map", t => {
  const { run, size } = fixture(t);
  // index, shared-x (preloaded and imported), shared-react (only through the Kubernetes entry), kubernetes/entry.js: 4 files of 1 byte.
  assert.match(run(), /Initial JavaScript \(raw\/gzip\) 4 84/);
  size("kubernetes", "entry.js", 560000);
  fails(run, /is over 560000/);
});

test("a preload or import the build did not emit fails the check", t => {
  const { run, state, graphs } = fixture(t);
  state.preload = "/assets/unknown.js";
  fails(run, /unknown.js/);
  state.preload = "/assets/shared-x.js";
  graphs.kubernetes[0].imports.push("@hub/not-in-the-import-map");
  fails(run, /not-in-the-import-map/);
});

test("build metadata inside a served folder fails the check", t => {
  const { run, dir } = fixture(t);
  mkdirSync(join(dir, "dist/monitoring/.vite"));
  fails(run, /served/);
});

test("a screen that must stay lazy in the initial load fails the check", t => {
  const { run, graphs } = fixture(t);
  graphs.hub[0].modules.push("/src/features/settings/SettingsView.tsx");
  fails(run, /SettingsView/);
});

test("the hub holds no app screens, except Monitoring's tab state", t => {
  const { run, graphs } = fixture(t);
  graphs.hub[1].modules.push("/src/monitoring/shell/tabState.ts");
  run();
  graphs.hub[1].modules.push("/src/monitoring/sidebar/Sidebar.tsx");
  fails(run, /\/src\/monitoring\/sidebar\/Sidebar\.tsx/);
});

test("a source module built into two bundles fails; a stateless package may repeat", t => {
  const { run, graphs } = fixture(t);
  graphs.kubernetes[0].modules.push("/node_modules/@tanstack/react-virtual/dist/esm/index.js");
  graphs.monitoring[0].modules.push("/node_modules/@tanstack/react-virtual/dist/esm/index.js");
  run();
  graphs.kubernetes[0].modules.push("/src/features/shared/x.ts");
  fails(run, /\/src\/features\/shared\/x\.ts in hub and kubernetes/);
});

test("a build that wrote no graph fails with a clear message", t => {
  const { run, dir } = fixture(t);
  run();
  rmSync(join(dir, ".cache/omnikrux/startup-graph-email.json"));
  assert.throws(() => execFileSync(process.execPath, [checker], { cwd: dir, encoding: "utf8", stdio: "pipe" }),
    error => { assert.match(String(error.stderr), /Build email did not write its graph.*run the build first/); return true; });
});

test("an Email or Calendar module in the hub fails the check", t => {
  const { run, graphs } = fixture(t);
  graphs.hub[1].modules.push("/src/email/EmailApp.tsx");
  fails(run, /app modules in the hub: \/src\/email\/EmailApp\.tsx/);
});

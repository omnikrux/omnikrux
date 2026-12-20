// Builds the hub and one bundle per app into dist/<id>/, then checks the startup budget.
// 1. Discover: bundle each alone (nothing shared) and record the source modules it holds.
// 2. A module held by two or more of them must exist once: the hub serves it (shared.json).
// 3. Build the hub (exposing those modules and React in an import map), then each app against it.
import { mkdirSync, rmSync, readFileSync, writeFileSync, existsSync, readdirSync } from "node:fs";
import { build } from "vite";

const APPS = ["kubernetes", "monitoring", "email", "calendar", "infra", "compliance", "secops", "assistant"];
const CACHE = "node_modules/.cache/omnikrux";
const PACKAGES = {
  react: true, "react/jsx-runtime": true, "react-dom": true, "react-dom/client": true, "@tanstack/react-query": false,
};
const run = (mode, discover) => {
  process.env.OMNIKRUX_DISCOVER = discover ? "1" : "0";
  return build({ mode: mode === "hub" ? "production" : mode, logLevel: "warn", build: discover ? { write: false } : {} });
};
const modulesOf = mode => new Set(JSON.parse(readFileSync(`${CACHE}/startup-graph-${mode}.json`, "utf8")).chunks
  .flatMap(chunk => chunk.modules).filter(id => id.startsWith("/src/") && !id.endsWith(".css") && !id.includes("?")));

rmSync("dist", { recursive: true, force: true });
rmSync(`${CACHE}/shared.json`, { force: true });
mkdirSync(CACHE, { recursive: true });
for (const mode of ["hub", ...APPS]) await run(mode, true);
const sets = ["hub", ...APPS].map(modulesOf);
const count = new Map();
for (const set of sets) for (const id of set) count.set(id, (count.get(id) ?? 0) + 1);
const modules = [...count].filter(([id, n]) => n > 1 && !id.startsWith("/src/apps/")).map(([id]) => id).sort();
// An ES package is shared by the names the app code imports, so the hub does not carry the whole library.
const sources = readdirSync("src", { recursive: true, encoding: "utf8" })
  .filter(file => /\.tsx?$/.test(file) && !/\.test\.|^test[\/]/.test(file)).map(file => readFileSync(`src/${file}`, "utf8"));
const importedFrom = name => [...new Set(sources.flatMap(code => [...code.matchAll(new RegExp(String.raw`import\s*\{([^}]*)\}\s*from\s*"${name}"`, "g"))]
  .flatMap(([, list]) => list.split(",").map(item => item.trim()).filter(item => item && !item.startsWith("type "))
    .map(item => item.split(/\s+as\s+/)[0]))))].sort();
const packages = {};
for (const [name, cjs] of Object.entries(PACKAGES)) {
  const exported = await import(name);
  packages[name] = { cjs, names: cjs ? Object.keys(exported).filter(key => key !== "default" && /^[A-Za-z_$][\w$]*$/.test(key)) : importedFrom(name) };
}
writeFileSync(`${CACHE}/shared.json`, JSON.stringify({ modules, packages }));
console.log(`shared modules: ${modules.length}`);
for (const mode of ["hub", ...APPS]) await run(mode, false);
if (!existsSync("dist/hub/index.html")) throw new Error("Hub build missing");

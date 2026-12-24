/// <reference types="vitest/config" />
import { existsSync, mkdirSync, readFileSync, writeFileSync } from "node:fs";
import { relative, resolve } from "node:path";
import react from "@vitejs/plugin-react";
import { defineConfig, normalizePath, type Plugin, type PluginOption } from "vite";

/**
 * One project, three builds (scripts/build.mjs): the hub (index.html and the shell) and one bundle per
 * app, each with its own entry.js. The apps load React and every module the hub already holds from the
 * hub, through the import map in dist/hub/index.html, so nothing exists twice (see shared.json).
 */
export const APP_IDS = ["kubernetes", "monitoring", "email", "calendar", "infra", "compliance", "secops", "assistant", "agents"];
const CACHE = ".cache/omnikrux";
const toPath = (id: string) => "/" + relative(process.cwd(), id).replaceAll("\\", "/");
const sharedFile = resolve(CACHE, "shared.json");

interface Shared { modules: string[]; packages: Record<string, { names: string[]; cjs: boolean }> }
const loadShared = (): Shared | null => (existsSync(sharedFile) ? JSON.parse(readFileSync(sharedFile, "utf8")) : null);
const specifierOf = (path: string) => "@hub" + path.replace(/^\/src/, "").replace(/\.(tsx?|jsx?)$/, "");

/** Records which source modules each build holds (read by build.mjs to decide what is shared). */
function recorder(mode: string): Plugin {
  return {
    name: "omnikrux-graph",
    apply: "build",
    generateBundle(_, bundle) {
      const chunks = Object.values(bundle).filter(item => item.type === "chunk").map(chunk => ({
        file: chunk.fileName, entry: chunk.isEntry, imports: chunk.imports, dynamicImports: chunk.dynamicImports,
        modules: Object.keys(chunk.modules).map(toPath),
      }));
      // Outside dist on purpose: the app serves every file in dist.
      mkdirSync(CACHE, { recursive: true });
      writeFileSync(`${CACHE}/startup-graph-${mode}.json`, JSON.stringify({ chunks }));
    },
  };
}

interface Built { type: string; imports?: string[]; viteMetadata?: { importedCss?: Set<string> } }

/** The stylesheets a chunk needs: its own and those of every chunk it imports statically. */
export function cssOf(bundle: Record<string, Built>, file: string): string[] {
  const css = new Set<string>();
  const seen = new Set<string>();
  const walk = (name: string) => {
    const chunk = bundle[name];
    if (seen.has(name) || !chunk || chunk.type !== "chunk") return;
    seen.add(name);
    for (const href of chunk.viteMetadata?.importedCss ?? []) css.add(href);
    chunk.imports?.forEach(walk);
  };
  walk(file);
  return [...css];
}

/** Hub: expose React and the shared modules as entry chunks and list them in an import map. */
function hubShare(shared: Shared): Plugin {
  const modules = new Map(shared.modules.map(path => [specifierOf(path), normalizePath(resolve(path.slice(1)))]));
  const virtual = (name: string) => "\0omnikrux-shared:" + name;
  return {
    name: "omnikrux-hub-share",
    enforce: "pre",
    apply: "build",
    resolveId(id) { return id.startsWith("\0omnikrux-shared:") ? id : null; },
    load(id) {
      if (!id.startsWith("\0omnikrux-shared:")) return null;
      const name = id.slice("\0omnikrux-shared:".length);
      const { names, cjs } = shared.packages[name];
      if (!cjs) return `export { ${names.join(", ")} } from ${JSON.stringify(name)};`;
      return `import m from ${JSON.stringify(name)};\nexport default m;\nexport const { ${names.join(", ")} } = m;`;
    },
    buildStart() {
      for (const name of Object.keys(shared.packages)) this.emitFile({ type: "chunk", id: virtual(name), name: "shared-" + name.replace(/\W+/g, "-"), preserveSignature: "strict" });
      for (const [specifier, path] of modules) this.emitFile({ type: "chunk", id: path, name: "shared-" + specifier.slice(5).replace(/\W+/g, "-"), preserveSignature: "strict" });
    },
    // An app bundle imports a shared chunk through the import map, so no HTML or preload links that
    // chunk's stylesheets: the chunk links them itself, unless the page already has them.
    generateBundle(_, bundle) {
      const facades = new Set([...Object.keys(shared.packages).map(virtual), ...modules.values()]);
      for (const chunk of Object.values(bundle)) {
        if (chunk.type !== "chunk" || !chunk.facadeModuleId || !facades.has(chunk.facadeModuleId)) continue;
        const css = cssOf(bundle, chunk.fileName).map(file => "/" + file);
        if (css.length) chunk.code += `\nfor (const href of ${JSON.stringify(css)}) if (!document.querySelector('link[rel="stylesheet"][href="' + href + '"]')) document.head.append(Object.assign(document.createElement("link"), { rel: "stylesheet", href }));\n`;
      }
    },
    transformIndexHtml: {
      order: "post",
      handler(_html, ctx) {
        const imports: Record<string, string> = {};
        const byFacade = new Map(Object.values(ctx.bundle ?? {}).filter(item => item.type === "chunk" && item.isEntry).map(item => [(item as { facadeModuleId: string | null }).facadeModuleId, item.fileName]));
        for (const name of Object.keys(shared.packages)) imports[name] = "/" + byFacade.get(virtual(name));
        for (const [specifier, path] of modules) imports[specifier] = "/" + byFacade.get(path);
        return [{ tag: "script", attrs: { type: "importmap" }, children: JSON.stringify({ imports }), injectTo: "head-prepend" }];
      },
    },
  };
}

/** App: take React and every shared module from the hub instead of bundling a second copy. */
function appShare(shared: Shared, id: string): Plugin {
  const modules = new Set(shared.modules.map(path => normalizePath(resolve(path.slice(1)))));
  const packages = new Set(Object.keys(shared.packages));
  return {
    name: "omnikrux-app-share",
    enforce: "pre",
    apply: "build",
    async resolveId(source, importer, options) {
      if (packages.has(source)) return { id: source, external: true };
      if (!importer || options.isEntry) return null;
      const found = await this.resolve(source, importer, { ...options, skipSelf: true });
      if (found && modules.has(normalizePath(resolve(found.id)))) return { id: specifierOf(toPath(found.id)), external: true };
      return null;
    },
    // entry.js loads the app's own stylesheets: a module bundle has no HTML to link them.
    generateBundle(_, bundle) {
      const entry = Object.values(bundle).find(item => item.type === "chunk" && item.isEntry);
      if (!entry || entry.type !== "chunk") throw new Error(`${id}: no entry chunk`);
      const css = cssOf(bundle, entry.fileName);
      if (css.length) entry.code += `\nfor (const href of ${JSON.stringify(css)}) document.head.append(Object.assign(document.createElement("link"), { rel: "stylesheet", href: new URL(href, import.meta.url).href }));\n`;
    },
  };
}

/** Dev: the hub loads /apps/<id>/entry.js; point it at the source entry. */
function devApps(): Plugin {
  return {
    name: "omnikrux-dev-apps",
    apply: "serve",
    configureServer(server) {
      server.middlewares.use((req, res, next) => {
        const match = /^\/apps\/(\w+)\/entry\.js/.exec(req.url ?? "");
        if (!match || !APP_IDS.includes(match[1])) return next();
        res.statusCode = 302;
        res.setHeader("Location", `/src/apps/${match[1]}/entry.tsx`);
        res.end();
      });
    },
  };
}

export default defineConfig(({ mode, command }) => {
  const app = APP_IDS.includes(mode) ? mode : null;
  const hubMode = command === "build" && !app;
  const discover = process.env.OMNIKRUX_DISCOVER === "1";
  const shared = discover || command !== "build" ? null : loadShared();
  const plugins: PluginOption[] = [react(), devApps()];
  if (command === "build") plugins.push(recorder(app ?? "hub"));
  if (shared && hubMode) plugins.push(hubShare(shared));
  if (shared && app) plugins.push(appShare(shared, app));
  return {
    plugins,
    base: command === "build" && app ? `/apps/${app}/` : "/",
    // Icons and the manifest ship once, with the hub; an app bundle carries only its own files.
    ...(app ? { publicDir: false as const } : {}),
    build: {
      outDir: `dist/${app ?? "hub"}`,
      // The licences of the bundled packages, next to the pages (the default .vite/ folder is refused by check-startup-bundle).
      license: { fileName: "THIRD_PARTY_LICENSES.md" },
      // Per app: one entry module with a fixed name; the hub keeps index.html.
      ...(app ? { modulePreload: false as const, rollupOptions: { input: { entry: `src/apps/${app}/entry.tsx` }, preserveEntrySignatures: "strict" as const, output: { entryFileNames: "entry.js" } } } : { rollupOptions: { preserveEntrySignatures: "strict" as const } }),
    },
    server: { proxy: { "/api": { target: "http://localhost:8080", ws: true } } },
    test: { environment: "jsdom", setupFiles: ["./src/test/setup.ts"] },
  };
});

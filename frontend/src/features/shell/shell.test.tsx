import { bothRunning, hubApp, hubFixture } from "../../test/hubApps";
import type { HubApp, HubApps } from "./hubApps";
import { getJson } from "../../api/http";
import { FILE_CLUSTER_METADATA } from "../../test/clusters";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { grantsFixture } from "../../test/grants";
import type { Grant } from "../../api/session";
import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { Rail } from "./Rail";
const railClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
const RailClient = ({ children }: { children: React.ReactNode }) => <QueryClientProvider client={railClient}>{children}</QueryClientProvider>;
import { Shell } from "./Shell";
import { WorkspaceTabs } from "./WorkspaceTabs";
import { HOME, kindView, defaultWorkspace } from "./workspace";
import { KINDS } from "../../test/kinds";
import { describeBody, container } from "../../test/describe";
import type { Cluster, ResourceRow } from "../../api/types";
import { FakeWebSocket } from "../logs/fakeWebSocket";
import { FOLLOW_SETTLE_MS } from "../dock/follow";
import type { MonitoringAppProps } from "../../monitoring/MonitoringApp";
import { setMonitoringLeaveCheck, type MonitoringTabAction } from "../../monitoring/shell/tabState";
// The dock tests' terminal: a helper textarea inside a .xterm root, as xterm draws it. Like xterm, it
// listens for keys on its textarea, asks the custom key handler first, and types what that allows;
// `xterm.stopsKeys` makes it stop the key there, as xterm (or an IME path) can.
const xterm = vi.hoisted(() => ({ stopsKeys: false, typed: [] as string[] }));
vi.mock("@xterm/xterm", () => ({
  Terminal: class {
    cols = 80;
    rows = 24;
    input = document.createElement("textarea");
    handler: ((e: KeyboardEvent) => boolean) | null = null;
    loadAddon() {}
    open(host: HTMLElement) {
      const root = document.createElement("div");
      root.className = "xterm";
      root.append(this.input);
      host.append(root);
      this.input.addEventListener("keydown", (e) => {
        if (xterm.stopsKeys) e.stopPropagation();
        if (this.handler?.(e) === false) return;
        xterm.typed.push(e.key);
      }, true);
    }
    attachCustomKeyEventHandler(handler: (e: KeyboardEvent) => boolean) { this.handler = handler; }
    focus() { this.input.focus(); }
    write() {}
    reset() {}
    dispose() {}
    onData() { return { dispose() {} }; }
    onResize() { return { dispose() {} }; }
  },
}));
const rowRenders = vi.hoisted(() => ({ count: 0 }));
vi.mock("../territories/ResourceRowView", async (importOriginal) => {
  const orig = await importOriginal<typeof import("../territories/ResourceRowView")>();
  return { ...orig, ResourceRowView: (props: Parameters<typeof orig.ResourceRowView>[0]) => { rowRenders.count++; return orig.ResourceRowView(props); } };
});
// The Monitoring app as a probe: its heading, the tab's view, links that navigate the tab, a
// close button wired like the tab strip's, and a Find field the Find event focuses (as the app's does).
vi.mock("../../monitoring/MonitoringApp", async () => {
  const { createElement: h, useEffect } = await import("react");
  const FindProbe = () => {
    useEffect(() => {
      const focus = () => document.getElementById("probe-find")?.focus();
      window.addEventListener("omnikrux:monitoring-find", focus);
      return () => window.removeEventListener("omnikrux:monitoring-find", focus);
    }, []);
    return h("input", { id: "probe-find", "aria-label": "Find anything" });
  };
  // A page whose search field takes the keyboard as it appears (as Monitoring Home's does).
  const SearchPage = () => {
    useEffect(() => { document.getElementById("probe-search")?.focus(); }, []);
    return h("input", { id: "probe-search", "aria-label": "Search sources" });
  };
  return {
    default: ({ nav, tabs, dispatchTabs }: MonitoringAppProps) => h("section", null,
      h(FindProbe),
      h("h1", null, "Monitoring"),
      h("p", { "data-testid": "monitoring-view" }, JSON.stringify(nav.view)),
      nav.view.page === "sources" && h(SearchPage),
      h("button", { type: "button", onClick: () => nav.navigate({ page: "sources" }, "push") }, "Open sources"),
      h("button", { type: "button", onClick: () => nav.navigate({ page: "project", id: "p1" }, "push") }, "Open project p1"),
      h("button", { type: "button", onClick: () => nav.navigate(() => ({ page: "group", id: "g1" }), "push") }, "Open group g1"),
      h("button", { type: "button", onClick: () => nav.navigate({ page: "dashboard", id: "d1", tab: "dashboard", time: { from: "now-1h", to: "now" } }, "push") }, "Open dashboard d1"),
      h("button", { type: "button", onClick: () => nav.navigate({ page: "dashboard", id: "d1", tab: "dashboard" }, "push") }, "Reopen dashboard d1"),
      h("button", { type: "button", onClick: () => nav.navigate((v) => v.page === "dashboard" ? { ...v, time: { from: "now-6h", to: "now" } } : v, "replace") }, "Last 6 hours"),
      h("button", { type: "button", onClick: () => dispatchTabs({ type: "closeTab", id: tabs.active }) }, "Close this Monitoring tab")),
  };
});
vi.mock("../../apps/infra/entry", () => ({ default: () => "The Cloud app", settings: () => null }));
const complianceBroken = { current: false };
vi.mock("../../apps/compliance/entry", () => ({ default: () => { if (complianceBroken.current) throw new Error("chunk"); return "The Compliance app"; } }));
vi.mock("../../apps/secops/entry", () => ({ default: () => "The Security app" }));
vi.mock("@xterm/addon-fit", () => ({FitAddon:class { fit() {} }}));
vi.mock("@xterm/xterm/css/xterm.css", () => ({}));
// The YAML editor as CodeMirror draws it: a contenteditable box.
vi.mock("../actions/lazyCodeMirror", () => ({
  EDITOR_UNAVAILABLE: "Couldn't load the editor. Reload the page.",
  loadCodeMirror: async () => ({
    mergeView: () => ({ destroy: () => {} }),
    editor: (parent: HTMLElement) => {
      const content = document.createElement("div");
      content.setAttribute("contenteditable", "true");
      content.tabIndex = 0;
      parent.append(content);
      return { focus: () => content.focus(), destroy: () => content.remove() };
    },
  }),
}));
const east: Cluster = {id:"c1",name:"East",provider:"aks",context_name:"x",server:"https://east",...FILE_CLUSTER_METADATA, original_server:null,region:null,environment:"development",state:"ready",message:null};
function stubClusters(clusters: Cluster[]) {
 vi.stubGlobal("fetch",vi.fn((url:string)=>Promise.resolve(new Response(JSON.stringify(url.startsWith("/api/kinds")?KINDS:url==="/api/clusters"?clusters:url==="/api/audit/clusters"?[]:url.startsWith("/api/audit")?{records:[],next_before:null}:url==="/api/settings"?{encryption:{source:"environment",path:null},discovery_interval_s:600}:[]),{status:200,headers:{"content-type":"application/json"}}))));
}
beforeEach(()=>{
 xterm.stopsKeys = false;
 xterm.typed = [];
 FakeWebSocket.instances = [];
 vi.stubGlobal("WebSocket",FakeWebSocket);
 stubClusters([east]);
});
afterEach(()=>{cleanup();vi.restoreAllMocks();vi.unstubAllGlobals();setMonitoringLeaveCheck(null);});
function renderShell(){return render(<QueryClientProvider client={new QueryClient({defaultOptions:{queries:{retry:false}}})}><Shell/></QueryClientProvider>);}
it("lists the built apps and marks the current app", () => {
  render(<Rail app="kubernetes" apps={bothRunning().apps} onSelect={() => {}} />, { wrapper: RailClient });
  const nav = screen.getByRole("navigation", { name: "Apps" });
  expect(nav.querySelectorAll("button")).toHaveLength(6); // the logo, four apps (Kubernetes, Monitoring, Audit, Settings) and the names switch
  expect(screen.getByRole("button", { name: "Today" }).getAttribute("aria-keyshortcuts")).toBe("Alt+0");
  expect(screen.getByRole("button", { name: "Kubernetes" }).getAttribute("aria-current")).toBe("page");
  expect(screen.getByRole("button", { name: "Monitoring" }).getAttribute("aria-keyshortcuts")).toBe("Alt+2");
  expect(screen.getByRole("button", { name: "Audit log" })).toBeTruthy();
  expect(screen.getByRole("button", { name: "Settings" })).toBeTruthy();
});
it("lists Calendar in the rail when the hub has it running, and Alt+4 selects it", async () => {
  const withCalendar = { ...bothRunning(), apps: [...bothRunning().apps, hubApp("calendar")] };
  hubFixture.current = withCalendar;
  try {
    renderShell();
    const rail = screen.getByRole("button", { name: "Calendar" });
    expect(rail.getAttribute("aria-keyshortcuts")).toBe("Alt+4");
    fireEvent.keyDown(document.body, { key: "4", code: "Digit4", altKey: true });
    expect(rail.getAttribute("aria-current")).toBe("page");
    expect(await screen.findByRole("tab", { name: "Board" }, { timeout: 5000 })).toBeTruthy();
    expect(location.hash.startsWith("#/calendar")).toBe(true); // Calendar writes its place, such as #/calendar/week/<day>
  } finally { hubFixture.current = bothRunning(); }
});
// Shell's lazy Monitoring component loads once per test file: this test must be the first to show it.
it("the Monitoring view loads lazily", async () => {
  renderShell();
  fireEvent.keyDown(document.body, { key: "2", code: "Digit2", altKey: true });
  expect(screen.getByText("Loading Monitoring…")).toBeTruthy();
  expect(screen.queryByRole("heading", { name: "Monitoring" })).toBeNull();
  expect(await screen.findByRole("heading", { name: "Monitoring" })).toBeTruthy();
  expect(screen.queryByText("Loading Monitoring…")).toBeNull();
});
const savedMonitoring = () => JSON.parse(localStorage.getItem("omnikrux.workspace") ?? "{}").monitoring as { tabs: { id: string }[]; active: string } | undefined;
const monitoringView = () => JSON.parse(screen.getByTestId("monitoring-view").textContent ?? "null");
it("Alt+2 opens Monitoring and Alt+1 returns to the same Kubernetes tab", async () => {
  renderShell();
  fireEvent.click(screen.getByRole("button", { name: "New tab" }));
  const kubeTabs = () => within(screen.getByRole("tablist", { name: "Kubernetes tabs" })).getAllByRole("tab");
  fireEvent.click(kubeTabs()[0]);
  expect(kubeTabs()[0].getAttribute("aria-selected")).toBe("true");
  const rail = screen.getByRole("button", { name: "Monitoring" });
  expect(rail.getAttribute("aria-keyshortcuts")).toBe("Alt+2");
  fireEvent.keyDown(document.body, { key: "2", code: "Digit2", altKey: true });
  expect(rail.getAttribute("aria-current")).toBe("page");
  await screen.findByRole("heading", { name: "Monitoring" });
  expect(screen.queryByRole("tablist", { name: "Kubernetes tabs" })).toBeNull();
  expect(location.hash).toMatch(/^#\/monitoring\/.+/);
  await waitFor(() => expect(document.activeElement).not.toBe(document.body));
  fireEvent.keyDown(document.activeElement!, { key: "1", code: "Digit1", altKey: true });
  expect(screen.getByRole("button", { name: "Kubernetes" }).getAttribute("aria-current")).toBe("page");
  expect(kubeTabs()).toHaveLength(2);
  expect(kubeTabs()[0].getAttribute("aria-selected")).toBe("true");
  await waitFor(() => expect(document.activeElement).not.toBe(document.body));
  expect(document.activeElement).not.toBeNull();
});
it("an Explore address hands its query to Explore, also over a Monitoring tab open on another page", async () => {
  renderShell();
  fireEvent.keyDown(document.body, { key: "2", code: "Digit2", altKey: true });
  await screen.findByRole("heading", { name: "Monitoring" });
  fireEvent.click(screen.getByRole("button", { name: "Open sources" }));
  await waitFor(() => expect(monitoringView().page).toBe("sources"));
  const open = async (expr: string) => {
    location.hash = `#/monitoring/explore?expr=${encodeURIComponent(expr)}`;
    window.dispatchEvent(new HashChangeEvent("hashchange"));
    await waitFor(() => expect(monitoringView()).toMatchObject({ page: "explore", linked: true, expr }));
  };
  await open("up{job=\"a\"}");
  await open("rate(x[5m])"); // a second link replaces the query
});
it("the empty dock shows no hint line", async () => {
  renderShell();
  await screen.findByRole("main");
  expect(screen.queryByText("Open logs (l) or a shell (s) from a pod")).toBeNull();
});
it("the dock is hidden outside Kubernetes and back, with its stream, in Kubernetes", async () => {
  await renderPods();
  fireEvent.keyDown(startAtFirstPod(), { key: "l" });
  await logTab(pods[0].name);
  const slot = () => screen.getByTestId("dock-slot");
  expect(slot().style.display).toBe("contents");
  // The page gives up its bottom gap only where the dock is really shown.
  const gap = () => screen.getAllByRole("main").some((m) => m.hasAttribute("data-docked"));
  expect(gap()).toBe(true);
  for (const key of ["2", "3", "4"]) {
    fireEvent.keyDown(document.body, { key, code: `Digit${key}`, altKey: true });
    await waitFor(() => expect(slot().style.display).toBe("none"));
    expect(gap()).toBe(false);
  }
  fireEvent.keyDown(document.body, { key: "1", code: "Digit1", altKey: true });
  await waitFor(() => expect(slot().style.display).toBe("contents"));
  expect(await logTab(pods[0].name)).toBeTruthy();
});
it("Monitoring's tab keys work while a search box has the keyboard", async () => {
  renderShell();
  fireEvent.keyDown(document.body, { key: "2", code: "Digit2", altKey: true });
  await screen.findByRole("heading", { name: "Monitoring" });
  await waitFor(() => expect(savedMonitoring()?.tabs).toHaveLength(1));
  const first = savedMonitoring()!.active;
  fireEvent.keyDown(document.body, { key: "t", code: "KeyT", altKey: true });
  await waitFor(() => expect(savedMonitoring()?.tabs).toHaveLength(2));
  const second = savedMonitoring()!.active;
  fireEvent.click(screen.getByRole("button", { name: "Open sources" }));
  await waitFor(() => expect(document.activeElement?.id).toBe("probe-search"));
  const box = document.activeElement as HTMLElement;
  fireEvent.keyDown(box, { key: "PageUp", code: "PageUp", altKey: true });
  await waitFor(() => expect(savedMonitoring()?.active).toBe(first));
  fireEvent.keyDown(document.activeElement ?? box, { key: "PageDown", code: "PageDown", altKey: true });
  await waitFor(() => expect(savedMonitoring()?.active).toBe(second));
  fireEvent.keyDown(document.activeElement ?? box, { key: "w", code: "KeyW", altKey: true });
  await waitFor(() => expect(savedMonitoring()?.tabs.map((t) => t.id)).toEqual([first]));
});
it("Alt+T and Alt+W manage Monitoring tabs while Monitoring is shown", async () => {
  renderShell();
  fireEvent.keyDown(document.body, { key: "2", code: "Digit2", altKey: true });
  await screen.findByRole("heading", { name: "Monitoring" });
  await waitFor(() => expect(savedMonitoring()?.tabs).toHaveLength(1));
  const first = savedMonitoring()!.active;
  fireEvent.keyDown(document.body, { key: "t", code: "KeyT", altKey: true });
  await waitFor(() => expect(savedMonitoring()?.tabs).toHaveLength(2));
  const second = savedMonitoring()!.active;
  expect(second).not.toBe(first);
  expect(location.hash).toBe(`#/monitoring/${second}`);
  fireEvent.keyDown(document.body, { key: "PageUp", code: "PageUp", altKey: true });
  await waitFor(() => expect(savedMonitoring()?.active).toBe(first));
  fireEvent.keyDown(document.body, { key: "PageDown", code: "PageDown", altKey: true });
  await waitFor(() => expect(savedMonitoring()?.active).toBe(second));
  fireEvent.keyDown(document.body, { key: "w", code: "KeyW", altKey: true });
  await waitFor(() => expect(savedMonitoring()?.tabs.map((t) => t.id)).toEqual([first]));
  expect(location.hash).toBe(`#/monitoring/${first}`);
  await waitFor(() => expect(document.activeElement).not.toBe(document.body));
  fireEvent.keyDown(document.body, { key: "1", code: "Digit1", altKey: true });
  expect(within(screen.getByRole("tablist", { name: "Kubernetes tabs" })).getAllByRole("tab")).toHaveLength(1);
});
it("Alt+Right works right after Alt+Left lands on a page whose field takes the keyboard", async () => {
  renderShell();
  fireEvent.keyDown(document.body, { key: "2", code: "Digit2", altKey: true });
  await screen.findByRole("heading", { name: "Monitoring" });
  fireEvent.click(screen.getByRole("button", { name: "Open sources" }));
  await waitFor(() => expect(document.activeElement?.id).toBe("probe-search"));
  fireEvent.click(screen.getByRole("button", { name: "Open project p1" }));
  fireEvent.keyDown(document.body, { key: "ArrowLeft", code: "ArrowLeft", altKey: true });
  expect(monitoringView()).toEqual({ page: "sources" });
  // Back leaves the keyboard on the workspace, not in the field, so the next key still steps.
  await waitFor(() => expect(document.activeElement?.tagName).toBe("MAIN"));
  fireEvent.keyDown(document.activeElement!, { key: "ArrowRight", code: "ArrowRight", altKey: true });
  expect(monitoringView()).toEqual({ page: "project", id: "p1" });
});
it("Back in Kubernetes is unaffected by Monitoring navigation", async () => {
  renderShell();
  fireEvent.click(await screen.findByRole("button", { name: /East/ }));
  expect(screen.queryByRole("heading", { name: "Where do you want to look?" })).toBeNull();
  fireEvent.keyDown(document.body, { key: "2", code: "Digit2", altKey: true });
  await screen.findByRole("heading", { name: "Monitoring" });
  const back = () => screen.getByRole("button", { name: "Back" }) as HTMLButtonElement;
  expect(back().disabled).toBe(true);
  fireEvent.click(screen.getByRole("button", { name: "Open project p1" }));
  fireEvent.click(screen.getByRole("button", { name: "Open group g1" }));
  expect(monitoringView()).toEqual({ page: "group", id: "g1" });
  expect(back().disabled).toBe(false);
  fireEvent.keyDown(document.body, { key: "ArrowLeft", code: "ArrowLeft", altKey: true });
  expect(monitoringView()).toEqual({ page: "project", id: "p1" });
  fireEvent.click(screen.getByRole("button", { name: "Forward" }));
  expect(monitoringView()).toEqual({ page: "group", id: "g1" });
  // The browser's Back while Monitoring is shown steps the Monitoring tab, never the Kubernetes one.
  act(() => { window.dispatchEvent(new PopStateEvent("popstate", { state: { omnikrux: history.state.omnikrux - 1 } })); });
  expect(monitoringView()).toEqual({ page: "project", id: "p1" });
  fireEvent.keyDown(document.body, { key: "1", code: "Digit1", altKey: true });
  expect(screen.queryByRole("heading", { name: "Where do you want to look?" })).toBeNull();
  expect(back().disabled).toBe(false);
  fireEvent.keyDown(document.body, { key: "ArrowLeft", code: "ArrowLeft", altKey: true });
  expect(screen.getByRole("heading", { name: "Where do you want to look?" })).toBeTruthy();
  expect(back().disabled).toBe(true);
});
it("a replace that changes only a dashboard's time lands, and keeps the back history", async () => {
  renderShell();
  fireEvent.keyDown(document.body, { key: "2", code: "Digit2", altKey: true });
  await screen.findByRole("heading", { name: "Monitoring" });
  fireEvent.click(screen.getByRole("button", { name: "Open project p1" }));
  fireEvent.click(screen.getByRole("button", { name: "Open dashboard d1" }));
  const entry = history.state.omnikrux;
  fireEvent.click(screen.getByRole("button", { name: "Last 6 hours" }));
  expect(monitoringView()).toEqual({ page: "dashboard", id: "d1", tab: "dashboard", time: { from: "now-6h", to: "now" } });
  expect(history.state.omnikrux).toBe(entry);
  // The same dashboard opened again (no time given) is no new entry: it is the same view.
  fireEvent.click(screen.getByRole("button", { name: "Reopen dashboard d1" }));
  expect(monitoringView()).toEqual({ page: "dashboard", id: "d1", tab: "dashboard", time: { from: "now-6h", to: "now" } });
  expect(history.state.omnikrux).toBe(entry);
  fireEvent.click(screen.getByRole("button", { name: "Back" }));
  expect(monitoringView()).toEqual({ page: "project", id: "p1" });
});
it("Alt+W on a held Monitoring tab keeps it open", async () => {
  renderShell();
  fireEvent.keyDown(document.body, { key: "2", code: "Digit2", altKey: true });
  await screen.findByRole("heading", { name: "Monitoring" });
  fireEvent.keyDown(document.body, { key: "t", code: "KeyT", altKey: true });
  await waitFor(() => expect(savedMonitoring()?.tabs).toHaveLength(2));
  await waitFor(() => expect(document.activeElement).not.toBe(document.body));
  const asked: MonitoringTabAction[] = [];
  setMonitoringLeaveCheck((action) => { asked.push(action); return action.type === "closeTab"; });
  const active = savedMonitoring()!.active;
  const before = document.activeElement;
  fireEvent.keyDown(document.activeElement!, { key: "w", code: "KeyW", altKey: true });
  expect(asked).toEqual([{ type: "closeTab", id: active }]);
  // The tab strip's close button asks the same check.
  fireEvent.click(screen.getByRole("button", { name: "Close this Monitoring tab" }));
  expect(asked).toHaveLength(2);
  await act(() => new Promise((resolve) => requestAnimationFrame(resolve)));
  expect(savedMonitoring()?.tabs).toHaveLength(2);
  expect(savedMonitoring()?.active).toBe(active);
  // A held key leaves the keyboard exactly where it was: the app's question takes it, not the shell.
  expect(document.activeElement).toBe(before);
  expect(document.activeElement).not.toBe(document.body);
  // Moving between tabs is never held.
  fireEvent.keyDown(document.body, { key: "PageUp", code: "PageUp", altKey: true });
  await waitFor(() => expect(savedMonitoring()?.active).not.toBe(active));
  expect(asked).toHaveLength(2);
  // Without a check the close goes through.
  setMonitoringLeaveCheck(null);
  fireEvent.keyDown(document.body, { key: "w", code: "KeyW", altKey: true });
  await waitFor(() => expect(savedMonitoring()?.tabs).toHaveLength(1));
});
it("a held Monitoring navigation stays where it is", async () => {
  renderShell();
  fireEvent.keyDown(document.body, { key: "2", code: "Digit2", altKey: true });
  await screen.findByRole("heading", { name: "Monitoring" });
  fireEvent.click(screen.getByRole("button", { name: "Open project p1" }));
  fireEvent.click(screen.getByRole("button", { name: "Open dashboard d1" }));
  const asked: string[] = [];
  setMonitoringLeaveCheck((action) => { asked.push(action.type); return true; });
  const entry = history.state.omnikrux;
  fireEvent.click(screen.getByRole("button", { name: "Open group g1" }));
  fireEvent.keyDown(document.body, { key: "ArrowLeft", code: "ArrowLeft", altKey: true });
  fireEvent.click(screen.getByRole("button", { name: "Back" }));
  expect(asked).toEqual(["navigate", "back", "back"]);
  expect(monitoringView()).toEqual({ page: "dashboard", id: "d1", tab: "dashboard", time: { from: "now-1h", to: "now" } });
  expect(history.state.omnikrux).toBe(entry);
  // A view-state change on the same dashboard isn't a way out: it is never asked about.
  fireEvent.click(screen.getByRole("button", { name: "Last 6 hours" }));
  expect(asked).toHaveLength(3);
  expect(monitoringView().time).toEqual({ from: "now-6h", to: "now" });
  // Forward with nothing ahead has nowhere to go, so nothing is asked.
  fireEvent.keyDown(document.body, { key: "ArrowRight", code: "ArrowRight", altKey: true });
  expect(asked).toHaveLength(3);
});
it("Kubernetes Alt+W ignores the Monitoring check", async () => {
  renderShell();
  const asked = vi.fn(() => true);
  setMonitoringLeaveCheck(asked);
  fireEvent.click(screen.getByRole("button", { name: "New tab" }));
  const kubeTabs = () => within(screen.getByRole("tablist", { name: "Kubernetes tabs" })).getAllByRole("tab");
  expect(kubeTabs()).toHaveLength(2);
  fireEvent.keyDown(document.body, { key: "w", code: "KeyW", altKey: true });
  expect(kubeTabs()).toHaveLength(1);
  fireEvent.keyDown(document.body, { key: "ArrowLeft", code: "ArrowLeft", altKey: true });
  expect(asked).not.toHaveBeenCalled();
});
it("opens Home, switches apps, and restores its workspace",()=>{
 renderShell();
 expect(screen.getByRole("heading",{name:"Where do you want to look?"})).toBeTruthy();
 fireEvent.click(screen.getByRole("button",{name:"New tab"}));
 expect(within(screen.getByRole("tablist",{name:"Kubernetes tabs"})).getAllByRole("tab")).toHaveLength(2);
 fireEvent.keyDown(document.body,{key:"8",code:"Digit8",altKey:true});
 expect(screen.getByRole("button",{name:"Audit log"}).getAttribute("aria-current")).toBe("page");
 fireEvent.keyDown(document.body,{key:"1",code:"Digit1",altKey:true});
 expect(within(screen.getByRole("tablist",{name:"Kubernetes tabs"})).getAllByRole("tab")).toHaveLength(2);
});
it("leaves Alt shortcuts to a focused terminal",()=>{
 renderShell(); const terminal=document.createElement("div"); terminal.className="xterm";terminal.tabIndex=0;document.body.append(terminal);terminal.focus();
 fireEvent.keyDown(terminal,{key:"9",code:"Digit9",altKey:true});
 expect(screen.getByRole("tablist",{name:"Kubernetes tabs"})).toBeTruthy();terminal.remove();
});
it("closes the active tab and activates its neighbour",()=>{
 renderShell();fireEvent.click(screen.getByRole("button",{name:"New tab"}));
 const tabs=screen.getByRole("tablist",{name:"Kubernetes tabs"});
 expect(within(tabs).getAllByRole("tab")).toHaveLength(2);
 const closes=within(tabs).getAllByRole("button",{name:"Close tab Home"});
 fireEvent.click(closes[1]);
 expect(within(tabs).getAllByRole("tab")).toHaveLength(1);
 expect(within(tabs).getByRole("tab").getAttribute("aria-selected")).toBe("true");
});
it("takes Alt+digit from an input only when it types no character",()=>{
 renderShell();const input=document.createElement("input");document.body.append(input);input.focus();
 fireEvent.keyDown(input,{key:"{",code:"Digit8",altKey:true});
 expect(screen.getByRole("tablist",{name:"Kubernetes tabs"})).toBeTruthy();
 fireEvent.keyDown(input,{key:"8",code:"Digit8",altKey:true});
 expect(screen.getByRole("button",{name:"Audit log"}).getAttribute("aria-current")).toBe("page");input.remove();
});
it("ignores AltGr app shortcuts",()=>{
 renderShell();fireEvent.keyDown(document.body,{key:"[",code:"Digit8",altKey:true,ctrlKey:true});
 expect(screen.getByRole("tablist",{name:"Kubernetes tabs"})).toBeTruthy();
});

it.each(["Audit log", "Settings"])("does not offer Close tab in %s", async (app)=>{
 renderShell();
 fireEvent.click(screen.getByRole("button",{name:"New tab"}));
 fireEvent.click(screen.getByRole("button",{name:app}));
 fireEvent.click(screen.getByRole("button",{name:"Commands and kinds"}));
 expect(within(await screen.findByRole("dialog",{name:"Commands"})).queryByRole("option",{name:"Close tab"})).toBeNull();
 fireEvent.keyDown(within(screen.getByRole("dialog",{name:"Commands"})).getByRole("combobox"),{key:"Escape"});
 fireEvent.click(screen.getByRole("button",{name:"Kubernetes"}));
 expect(within(screen.getByRole("tablist",{name:"Kubernetes tabs"})).getAllByRole("tab")).toHaveLength(2);
});

it("Alt+Left prevents the browser default and steps back once",async()=>{
 renderShell();fireEvent.click(await screen.findByRole("button",{name:/East/}));
 const event=new KeyboardEvent("keydown",{key:"ArrowLeft",altKey:true,bubbles:true,cancelable:true});
 fireEvent(document.body,event);
 expect(event.defaultPrevented).toBe(true);
 expect(screen.getByRole("heading",{name:"Where do you want to look?"})).toBeTruthy();
 expect((screen.getByRole("button",{name:"Forward"}) as HTMLButtonElement).disabled).toBe(false);
});

it("widens Home’s cluster scope in the same tab and restores it on Back", async () => {
  stubClusters([east, { ...east, id: "c2", name: "West", provider: "gke" }]);
  renderShell();
  fireEvent.click(await screen.findByRole("button", { name: /East/ }));
  const filters = await screen.findByRole("group", { name: "Filter rows" });
  const input = within(filters).getByRole<HTMLInputElement>("textbox", { name: /Filter by name/ });
  fireEvent.change(input, { target: { value: "api" } });
  expect(within(filters).queryByRole("button", { name: "Clusters" })).toBeNull();
  fireEvent.click(within(filters).getByRole("button", { name: "Show all clusters" }));
  expect(document.activeElement).toBe(within(filters).getByRole("button", { name: "Clusters" }));
  expect(input.value).toBe("api");
  expect(within(screen.getByRole("tablist", { name: "Kubernetes tabs" })).getAllByRole("tab")).toHaveLength(1);
  expect(within(screen.getByRole("tablist", { name: "Kinds" })).getByRole("tab", { name: /Pods/, selected: true })).toBeTruthy();
  fireEvent.click(screen.getByRole("button", { name: "Back" }));
  expect(within(filters).getByRole("button", { name: "Show all clusters" })).toBeTruthy();
  expect(within(filters).queryByRole("button", { name: "Clusters" })).toBeNull();
  expect(input.value).toBe("api");
});

it("steps kinds from a new view with no selected row and from a focused resource row", async () => {
  for (const key of ["clientHeight", "offsetHeight", "clientWidth", "offsetWidth"] as const) {
    vi.spyOn(HTMLElement.prototype, key, "get").mockReturnValue(600);
  }
  renderShell();
  fireEvent.click(await screen.findByRole("button", { name: /East/ }));
  await within(await screen.findByRole("tablist", { name: "Kinds" })).findByRole("tab", { name: "Deployments" });
  fireEvent.keyDown(document.body, { key: "ArrowRight" });
  await screen.findByRole("grid", { name: "Deployments by cluster" });

  const socket = await waitFor(() => {
    const connection = FakeWebSocket.instances.filter(w => w.params.get("kind") === "deployments.apps" && !w.closedByClient).at(-1);
    if (!connection) throw new Error("Waiting for the Deployments watch");
    return connection;
  });
  act(() => {
    socket.emit({ type: "cluster_status", cluster_id: "c1", state: "ready", message: null });
    socket.emit({ type: "snapshot", cluster_id: "c1", part: 0, last: true, rows: [{
      uid: "dep", cluster_id: "c1", kind: "Deployment", namespace: "demo", name: "api",
      created_at: null, labels: {}, columns: {},
    }] });
  });
  const row = (await screen.findByRole("gridcell", { name: "api" })).closest<HTMLElement>("[data-row-key]")!;
  row.focus();
  fireEvent.keyDown(row, { key: "ArrowLeft" });
  await screen.findByRole("grid", { name: "Pods by cluster" });
});

it("steps kinds from the console after workspace and app switches", async () => {
  renderShell();
  fireEvent.click(await screen.findByRole("button", { name: /East/ }));
  await within(await screen.findByRole("tablist", { name: "Kinds" })).findByRole("tab", { name: "Deployments" });
  fireEvent.click(screen.getByRole("button", { name: "New tab" }));
  const tabs = screen.getByRole("tablist", { name: "Kubernetes tabs" });
  fireEvent.click(within(tabs).getByRole("tab", { name: /Pods/ }));
  const console = screen.getByRole("main");
  await waitFor(() => expect(document.activeElement).toBe(console));
  fireEvent.keyDown(console, { key: "ArrowRight" });
  await screen.findByRole("grid", { name: "Deployments by cluster" });
  fireEvent.click(screen.getByRole("button", { name: "Settings" }));
  fireEvent.click(screen.getByRole("button", { name: "Kubernetes" }));
  await waitFor(() => expect(document.activeElement).toBe(console));
  fireEvent.keyDown(console, { key: "ArrowLeft" });
  await screen.findByRole("grid", { name: "Pods by cluster" });
});

it("keeps horizontal keys with the filter, menu, dialog, terminal and workspace tabs", async () => {
  const ws = defaultWorkspace();
  ws.kubernetes.tabs[0].view = kindView(HOME, "pods");
  ws.kubernetes.tabs.push({ id: "other", view: HOME, back: [], forward: [], scrollTop: 0 });
  localStorage.setItem("omnikrux.workspace", JSON.stringify(ws));
  renderShell();
  const kinds = within(await screen.findByRole("tablist", { name: "Kinds" }));
  const pods = kinds.getByRole("tab", { name: /Pods/, selected: true });
  const input = screen.getByRole<HTMLInputElement>("textbox", { name: /Filter by name/ });
  fireEvent.change(input, { target: { value: "api" } });
  input.focus();
  input.setSelectionRange(2, 2);
  await userEvent.keyboard("{ArrowLeft}");
  expect(input.selectionStart).toBe(1);
  expect(kinds.getByRole("tab", { selected: true })).toBe(pods);

  fireEvent.contextMenu(pods);
  const menu = screen.getByRole("menu");
  fireEvent.keyDown(within(menu).getAllByRole("menuitem")[0], { key: "ArrowRight" });
  expect(kinds.getByRole("tab", { selected: true })).toBe(pods);
  fireEvent.keyDown(menu, { key: "Escape" });

  fireEvent.keyDown(pods, { key: "?" });
  const dialog = await screen.findByRole("dialog", { name: "All shortcuts" });
  expect(within(dialog).getByText("Move between kinds")).toBeTruthy();
  fireEvent.keyDown(document.body, { key: "ArrowRight" });
  expect(kinds.getByRole("tab", { selected: true })).toBe(pods);
  fireEvent.click(within(dialog).getByRole("button", { name: "Close" }));

  const terminal = document.createElement("div");
  terminal.className = "xterm";
  terminal.tabIndex = 0;
  screen.getByRole("main").append(terminal);
  try {
    terminal.focus();
    fireEvent.keyDown(terminal, { key: "ArrowRight" });
    expect(document.activeElement).toBe(terminal);
    expect(kinds.getByRole("tab", { selected: true })).toBe(pods);
  } finally {
    terminal.remove();
  }

  const tabs = within(screen.getByRole("tablist", { name: "Kubernetes tabs" }));
  const workspace = tabs.getByRole("tab", { name: /Pods/ });
  workspace.focus();
  fireEvent.keyDown(workspace, { key: "ArrowRight" });
  expect(document.activeElement).toBe(tabs.getByRole("tab", { name: "Home" }));
  expect(kinds.getByRole("tab", { selected: true })).toBe(pods);
});

it("labels scoped tabs and renders the provider-colour stripes",()=>{
 const clusters:Cluster[]=[{id:"one",name:"East",provider:"aks",context_name:"x",server:"x",...FILE_CLUSTER_METADATA, original_server:null,region:null,environment:"development",state:"ready",message:null},{id:"two",name:"West",provider:"gke",context_name:"y",server:"y",...FILE_CLUSTER_METADATA, original_server:null,region:null,environment:"development",state:"ready",message:null}];
 const view=kindView(HOME,"pods",["one","two"]);
 render(<WorkspaceTabs app="kubernetes" tabs={[{id:"t",view,back:[],forward:[],scrollTop:0}]} active="t" clusters={clusters} kinds={KINDS.kinds} onActivate={()=>{}} onClose={()=>{}} onNew={()=>{}}/>);
 const tab=screen.getByRole("tab",{name:"Pods · 2 clusters"});
 expect(tab.getAttribute("title")).toBe("Pods on East, West");
 const stripes=tab.parentElement!.querySelectorAll("[style]");
 expect(Array.from(stripes).map(e=>(e as HTMLElement).style.background)).toEqual(["rgb(47, 139, 255)","rgb(47, 191, 113)"]);
});

it("reopening Audit refetches its first page",async()=>{
 renderShell();
 fireEvent.click(screen.getByRole("button",{name:"Audit log"}));
 await screen.findByText("Nothing has been changed from OmniKrux yet.");
 const calls=()=>vi.mocked(fetch).mock.calls.filter(([url])=>String(url).startsWith("/api/audit"));
 const first=calls().length;
 fireEvent.click(screen.getByRole("button",{name:"Settings"}));
 fireEvent.click(screen.getByRole("button",{name:"Audit log"}));
 await waitFor(()=>expect(calls().length).toBeGreaterThan(first));
 expect(String(calls().at(-1)![0])).not.toContain("before=");
});

it("shows a Home notice for malformed saved tabs",()=>{
 localStorage.setItem("omnikrux.workspace",JSON.stringify({version:1,kubernetes:{tabs:"bad"}})); renderShell();
 expect(screen.getByText(/Your saved tabs couldn't be read/)).toBeTruthy();
});
it.each(["Kinds","Kubernetes tabs"])("Alt history from %s moves exactly one entry in both directions",async (strip)=>{
 const ws=defaultWorkspace(); const tab=ws.kubernetes.tabs[0];
 const pods=kindView(HOME,"pods"); if(pods.page!=="kind") throw new Error("expected kind"); const filtered={...pods,filters:{...pods.filters,text:"needle"}};
 tab.view=filtered; tab.back=[HOME,pods]; localStorage.setItem("omnikrux.workspace",JSON.stringify(ws));
 renderShell(); await screen.findByRole("tablist",{name:"Kinds"});
 const target=within(screen.getByRole("tablist",{name:strip})).getByRole("tab",{selected:true}); target.focus();
 if (strip === "Kinds") fireEvent.keyDown(target, { key: "ArrowRight" });
 fireEvent.keyDown(document.activeElement!,{key:"ArrowLeft",code:"ArrowLeft",altKey:true});
 expect((screen.getByPlaceholderText(/filter/i) as HTMLInputElement).value).toBe("");
 fireEvent.keyDown(document.activeElement!,{key:"ArrowRight",code:"ArrowRight",altKey:true});
 expect((screen.getByPlaceholderText(/filter/i) as HTMLInputElement).value).toBe("needle");
 await new Promise(r=>setTimeout(r,300));
 expect(within(screen.getByRole("tablist",{name:"Kinds"})).getByRole("tab",{name:/Pods/,selected:true})).toBeTruthy();
});
it("browser Back and Forward cancel pending kind arrows for same-kind filter history",async()=>{
 const ws=defaultWorkspace();const tab=ws.kubernetes.tabs[0]; const pods=kindView(HOME,"pods");
 tab.view=pods;localStorage.setItem("omnikrux.workspace",JSON.stringify(ws));
 history.replaceState({omnikrux:0},"","/"); renderShell(); await screen.findByRole("tablist",{name:"Kinds"});
 fireEvent.change(screen.getByPlaceholderText(/filter/i),{target:{value:"needle"}});
 const arrow=()=>{const current=within(screen.getByRole("tablist",{name:"Kinds"})).getByRole("tab",{selected:true});current.focus();fireEvent.keyDown(current,{key:"ArrowRight"});};
 arrow();fireEvent(window,new PopStateEvent("popstate",{state:{omnikrux:0}})); await new Promise(r=>setTimeout(r,300));
 expect((screen.getByPlaceholderText(/filter/i) as HTMLInputElement).value).toBe("");
 expect(within(screen.getByRole("tablist",{name:"Kinds"})).getByRole("tab",{name:/Pods/,selected:true})).toBeTruthy();
 arrow();fireEvent(window,new PopStateEvent("popstate",{state:{omnikrux:1}}));await new Promise(r=>setTimeout(r,300));
 expect((screen.getByPlaceholderText(/filter/i) as HTMLInputElement).value).toBe("needle");
 expect(within(screen.getByRole("tablist",{name:"Kinds"})).getByRole("tab",{name:/Pods/,selected:true})).toBeTruthy();
});

it.each(["Kinds","Kubernetes tabs"])("modified navigation keys do not rove %s",async strip=>{
 const ws=defaultWorkspace(); ws.kubernetes.tabs[0].view=kindView(HOME,"pods"); localStorage.setItem("omnikrux.workspace",JSON.stringify(ws));
 renderShell(); await screen.findByRole("tablist",{name:"Kinds"}); const target=within(screen.getByRole("tablist",{name:strip})).getByRole("tab",{selected:true});target.focus();
 for(const key of ["ArrowLeft","ArrowRight","Home","End"]) {fireEvent.keyDown(target,{key,altKey:true,ctrlKey:true}); expect(document.activeElement).toBe(target);}
 await new Promise(r=>setTimeout(r,300));expect(document.activeElement).toBe(target);
});

const pods = ["api-first", "api-second"].map((name): ResourceRow => ({
  uid: name, cluster_id: "c1", kind: "Pod", namespace: "demo", name,
  created_at: null, labels: {}, columns: {},
}));
const describeResponse = () => new Response(JSON.stringify(describeBody({ containers: [container({ name: "app" })] })));
const logSockets = () => FakeWebSocket.instances.filter((socket) => socket.url.includes("/api/logs?"));
const logStream = (name: string) => logSockets().find((socket) => socket.params.get("pod") === name)!;
const logTab = (name: string) => screen.findByRole("tab", { name: new RegExp(`Logs.*${name}`) });
const podRow = (name: string, root: HTMLElement = screen.getByRole("main")) =>
  within(root).getByRole("gridcell", { name }).closest<HTMLElement>("[data-row-key]")!;
type Serve = (url: string, init?: RequestInit) => Promise<Response> | null;
async function renderPods(describePod: (url: string) => Promise<Response> = async () => describeResponse(), split = false, serve: Serve = () => null) {
  for (const key of ["clientHeight", "offsetHeight", "clientWidth", "offsetWidth"] as const) {
    vi.spyOn(HTMLElement.prototype, key, "get").mockReturnValue(600);
  }
  stubClusters([east]);
  const fetch = vi.mocked(window.fetch).getMockImplementation()!;
  vi.stubGlobal("fetch", vi.fn((url: string, init?: RequestInit) => serve(url, init) ?? (url.includes("/describe") ? describePod(url) : fetch(url))));
  const ws = defaultWorkspace();
  const view = kindView(HOME, "pods");
  ws.kubernetes.tabs[0].view = view;
  if (split) {
    ws.kubernetes.tabs.push({ id: "other", view, back: [], forward: [], scrollTop: 0 });
  }
  localStorage.setItem("omnikrux.workspace", JSON.stringify(ws));
  renderShell();
  if (split) {
    const tabs = within(screen.getByRole("tablist", { name: "Kubernetes tabs" }));
    const peer = (await tabs.findAllByRole("tab", { name: /Pods/ }))[1];
    fireEvent.contextMenu(peer);
    fireEvent.click(screen.getByRole("menuitem", { name: "Split side by side" }));
  }
  const watches = await waitFor(() => {
    const sockets = FakeWebSocket.instances.filter((socket) => socket.params.get("kind") === "pods" && !socket.closedByClient);
    expect(sockets).toHaveLength(1);
    return sockets;
  });
  updatePods(watches, pods);
  await waitFor(() => expect(screen.getAllByRole("gridcell", { name: pods[0].name })).toHaveLength(split ? 2 : 1));
  return watches;
}
function updatePods(watches: FakeWebSocket[], rows: ResourceRow[]) {
  act(() => {
    for (const watch of watches) {
      watch.emit({ type: "cluster_status", cluster_id: "c1", state: "ready", message: null });
      watch.emit({ type: "snapshot", cluster_id: "c1", part: 0, last: true, rows });
    }
  });
}
function startAtFirstPod() {
  const main = screen.getByRole("main");
  main.focus();
  fireEvent.keyDown(main, { key: "ArrowDown" });
  const first = podRow(pods[0].name);
  expect(document.activeElement).toBe(first);
  return first;
}

it("L keeps the keyboard on the table and down retargets the follow log", async () => {
  await renderPods();
  const first = startAtFirstPod();
  fireEvent.keyDown(first, { key: "l" });
  const tab = await logTab(pods[0].name);
  expect(document.activeElement).toBe(first);
  expect(tab.getAttribute("aria-selected")).toBe("true");
  const firstStream = logStream(pods[0].name);
  expect(firstStream.closedByClient).toBe(false);

  fireEvent.keyDown(first, { key: "ArrowDown" });
  const second = podRow(pods[1].name);
  expect(document.activeElement).toBe(second);
  expect(second.getAttribute("aria-selected")).toBe("true");
  await waitFor(() => expect(logSockets().some((socket) => socket.params.get("pod") === pods[1].name)).toBe(true));
  // One follow tab, the same one, retargeted in place: the old stream is closed, the tab stays
  // selected, and the keyboard never left the table.
  expect(firstStream.closedByClient).toBe(true);
  expect(logStream(pods[1].name).closedByClient).toBe(false);
  expect(screen.getAllByRole("tab", { name: /Logs/ })).toEqual([tab]);
  expect(tab.getAttribute("aria-selected")).toBe("true");
  expect(await logTab(pods[1].name)).toBe(tab);
  expect(document.activeElement).toBe(second);

  // L again on the followed pod changes nothing; from the tab, Alt+Up comes back to the same row.
  fireEvent.keyDown(second, { key: "l" });
  expect(document.activeElement).toBe(second);
  tab.focus();
  fireEvent.keyDown(tab, { key: "ArrowUp", altKey: true });
  await waitFor(() => expect(document.activeElement).toBe(second));
  expect(logStream(pods[1].name).closedByClient).toBe(false);
  expect(logSockets().filter((socket) => !socket.closedByClient)).toHaveLength(1);
});

it("holding down opens one stream after the selection settles", async () => {
  const watches = await renderPods();
  const many = Array.from({ length: 12 }, (_, i): ResourceRow => ({ ...pods[0], uid: `held-${i}`, name: `held-${String(i).padStart(2, "0")}` }));
  updatePods(watches, many);
  await waitFor(() => expect(screen.getAllByRole("gridcell", { name: "held-11" })).toHaveLength(1));
  const main = screen.getByRole("main");
  main.focus();
  fireEvent.keyDown(main, { key: "ArrowDown" });
  const start = document.activeElement as HTMLElement;
  fireEvent.keyDown(start, { key: "l" });
  await waitFor(() => expect(logSockets()).toHaveLength(1));
  const opened = logSockets()[0];

  vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout"] });
  try {
    for (let i = 0; i < 8; i++) {
      fireEvent.keyDown(document.activeElement!, { key: "ArrowDown" });
      act(() => vi.advanceTimersByTime(30));
    }
    const eighth = (document.activeElement as HTMLElement).textContent ?? "";
    const target = many.find((p) => eighth.includes(p.name))!;
    expect(target.name).not.toBe(opened.params.get("pod"));
    act(() => vi.advanceTimersByTime(FOLLOW_SETTLE_MS - 31));
    expect(logSockets()).toHaveLength(1);
    expect(opened.closedByClient).toBe(false);
    for (let i = 0; i < 5; i++) await act(async () => vi.advanceTimersByTime(10));
    expect(logSockets()).toHaveLength(2);
    expect(logSockets()[1].params.get("pod")).toBe(target.name);
    expect(opened.closedByClient).toBe(true);
  } finally {
    vi.useRealTimers();
  }
});

it("p reopens the same previous log without moving focus", async () => {
  await renderPods();
  const first = startAtFirstPod();
  fireEvent.keyDown(first, { key: "p" });
  const previous = await screen.findByRole("tab", { name: /Logs Previous.*api-first/ });
  expect(document.activeElement).toBe(first);
  previous.focus();
  fireEvent.keyDown(previous, { key: "ArrowUp", altKey: true });
  await waitFor(() => expect(document.activeElement).toBe(first));
  fireEvent.keyDown(first, { key: "p" });
  await waitFor(() => expect(previous.getAttribute("aria-selected")).toBe("true"));
  expect(document.activeElement).toBe(first);
  expect(screen.getAllByRole("tab", { name: /Logs Previous/ })).toHaveLength(1);
});

const pin = { key: "L", shiftKey: true };

it("selects a pinned log behind another tab when focus moved away during a slow describe", async () => {
  let finish!: (response: Response) => void;
  await renderPods((url) => url.includes(pods[0].name) ? new Promise((resolve) => { finish = resolve; }) : Promise.resolve(describeResponse()));
  const first = startAtFirstPod();
  fireEvent.keyDown(first, { key: "ArrowDown" });
  const second = podRow(pods[1].name);
  fireEvent.keyDown(second, pin);
  const secondTab = await logTab(pods[1].name);
  fireEvent.keyDown(secondTab, { key: "ArrowUp", altKey: true });
  await waitFor(() => expect(document.activeElement).toBe(second));
  fireEvent.keyDown(second, { key: "ArrowUp" });
  expect(document.activeElement).toBe(first);
  fireEvent.keyDown(first, pin);
  fireEvent.keyDown(first, { key: "ArrowDown" });
  expect(document.activeElement).toBe(second);
  await act(async () => finish(describeResponse()));
  const firstTab = await logTab(pods[0].name);
  await waitFor(() => expect(firstTab.getAttribute("aria-selected")).toBe("true"));
  expect(secondTab.getAttribute("aria-selected")).toBe("false");
  expect(document.activeElement).toBe(second);
});

it("selects an already pinned log again on shift+L when focus moved away before it resolved", async () => {
  await renderPods();
  const first = startAtFirstPod();
  fireEvent.keyDown(first, pin);
  const firstTab = await logTab(pods[0].name);
  fireEvent.keyDown(firstTab, { key: "ArrowUp", altKey: true });
  await waitFor(() => expect(document.activeElement).toBe(first));
  fireEvent.keyDown(first, { key: "ArrowDown" });
  const second = podRow(pods[1].name);
  fireEvent.keyDown(second, pin);
  const secondTab = await logTab(pods[1].name);
  fireEvent.keyDown(secondTab, { key: "ArrowUp", altKey: true });
  await waitFor(() => expect(document.activeElement).toBe(second));
  fireEvent.keyDown(second, { key: "ArrowUp" });
  expect(document.activeElement).toBe(first);
  fireEvent.keyDown(first, pin);
  fireEvent.keyDown(first, { key: "ArrowDown" });
  expect(document.activeElement).toBe(second);
  await waitFor(() => expect(firstTab.getAttribute("aria-selected")).toBe("true"));
  expect(screen.getAllByRole("tab", { name: new RegExp(`Logs.*${pods[0].name}`) })).toHaveLength(1);
  expect(document.activeElement).toBe(second);
});

it("returns to the main view when the opening row is removed and another pod remains", async () => {
  const watches = await renderPods();
  const first = startAtFirstPod();
  fireEvent.keyDown(first, { key: "l" });
  const tab = await logTab(pods[0].name);
  tab.focus();
  updatePods(watches, pods.slice(1));
  await waitFor(() => expect(first.isConnected).toBe(false));
  expect(podRow(pods[1].name).isConnected).toBe(true);
  fireEvent.keyDown(tab, { key: "Escape" });
  await waitFor(() => expect(document.activeElement).toBe(screen.getByRole("main")));
});

it("returns to the selected pod in the active split workspace", async () => {
  await renderPods(undefined, true);
  const [left, right] = Array.from(screen.getByRole("main").querySelectorAll<HTMLElement>("[data-active-pane]"));
  const leftFirst = podRow(pods[0].name, left);
  leftFirst.focus();
  fireEvent.keyDown(leftFirst, { key: "ArrowDown" });
  const rightFirst = podRow(pods[0].name, right);
  rightFirst.focus();
  fireEvent.keyDown(rightFirst, { key: "l" });
  const tab = await logTab(pods[0].name);
  tab.focus();
  fireEvent.keyDown(tab, { key: "ArrowUp", altKey: true });
  await waitFor(() => expect(document.activeElement).toBe(rightFirst));
  expect(podRow(pods[1].name, left).getAttribute("aria-selected")).toBe("true");
  expect(rightFirst.getAttribute("aria-selected")).toBe("true");
});

it.each(["Audit log", "Settings"])("leaves the shared dock for the active %s view", async (app) => {
  await renderPods();
  const first = startAtFirstPod();
  fireEvent.keyDown(first, { key: "l" });
  const tab = await logTab(pods[0].name);
  fireEvent.click(screen.getByRole("button", { name: app }));
  const main = screen.getByRole("main");
  await waitFor(() => expect(document.activeElement).toBe(main));
  tab.focus();
  fireEvent.keyDown(tab, { key: "ArrowUp", altKey: true });
  await waitFor(() => expect(document.activeElement).toBe(main));
  expect(logStream(pods[0].name).closedByClient).toBe(false);
});

const deletable = {
  ...KINDS,
  kinds: KINDS.kinds.map((k) => (k.key === "pods" ? { ...k, verbs: ["get", "list", "watch", "update", "delete"] } : k)),
};
function serveDeletes(): { serve: Serve; plans: () => unknown[] } {
  const plans: unknown[] = [];
  const json = (body: unknown) => Promise.resolve(new Response(JSON.stringify(body), { status: 200, headers: { "content-type": "application/json" } }));
  const serve: Serve = (url, init) => {
    if (url.startsWith("/api/kinds")) return json(deletable);
    if (url.includes("/yaml")) return json({ yaml: "kind: Pod\n" });
    if (url === "/api/actions/plan" && init?.method === "POST") {
      const req = JSON.parse(String(init.body)) as { target: { name: string } };
      plans.push(req);
      return json({
        plan_id: "p1", action: "delete", target: req.target, kind: "Pod",
        cluster: { id: "c1", name: "East", provider: "aks", environment: "development" }, title: `Delete Pod ${req.target.name}`,
        summary: [`Delete Pod demo/${req.target.name}.`], warnings: [], blocked: [], diff: null, confirm_text: null,
        apply_label: "Delete", expires_at: "2026-11-16T10:05:00Z",
      });
    }
    if (url === "/api/actions/p1/apply") return json({ outcome: "succeeded", message: "Deleted.", job_id: null, audit_id: 1 });
    return null;
  };
  return { serve, plans: () => plans };
}
function press(el: Element, init: KeyboardEventInit = { key: "Delete", ctrlKey: true }) {
  const event = new KeyboardEvent("keydown", { ...init, bubbles: true, cancelable: true });
  act(() => {
    el.dispatchEvent(event);
  });
  return event;
}

it.each(["connected", "Escape", "Cancel"] as const)("inspector Delete restores owned focus for %s", async close => {
  const { serve, plans } = serveDeletes();
  const watches = await renderPods(undefined, false, serve);
  await userEvent.click(podRow(pods[0].name));
  const inspector = await screen.findByRole("region", { name: "Details for " + pods[0].name });
  const opener = within(inspector).getByRole("button", { name: /^Delete\b/ });
  await userEvent.click(opener);
  const review = await screen.findByRole("dialog", { name: "Delete Pod " + pods[0].name });
  if (close === "connected") {
    await userEvent.keyboard("{Escape}");
    await waitFor(() => expect(document.activeElement === opener).toBe(true));
    return;
  }
  updatePods(watches, [pods[1]]);
  await waitFor(() => expect(opener.isConnected).toBe(false));
  expect(review.contains(document.activeElement)).toBe(true);
  if (close === "Escape") await userEvent.keyboard("{Escape}");
  else await userEvent.click(within(review).getByRole("button", { name: "Cancel" }));
  await waitFor(() => expect(document.activeElement === podRow(pods[1].name)).toBe(true));
  updatePods(watches, [{ ...pods[0], uid: "replacement" }, pods[1]]);
  await waitFor(() => expect(podRow(pods[0].name).getAttribute("aria-selected")).toBe("false"));
  expect(screen.queryByRole("region", { name: /^Details for/ })).toBeNull();
  expect(plans()).toHaveLength(1);
  expect(vi.mocked(fetch).mock.calls.some(([url]) => String(url).endsWith("/apply"))).toBe(false);
});
it.each(["Escape", "Cancel"] as const)("a same-name replacement that arrives during an inspector Delete review is never selected (%s)", async close => {
  const { serve, plans } = serveDeletes();
  const watches = await renderPods(undefined, false, serve);
  await userEvent.click(podRow(pods[0].name));
  const inspector = await screen.findByRole("region", { name: "Details for " + pods[0].name });
  await userEvent.click(within(inspector).getByRole("button", { name: /^Delete\b/ }));
  const review = await screen.findByRole("dialog", { name: "Delete Pod " + pods[0].name });
  // The Pod goes and its same-name replacement arrives while the review is still open.
  updatePods(watches, [pods[1]]);
  await waitFor(() => expect(screen.queryByRole("region", { name: /^Details for/ })).toBeNull());
  updatePods(watches, [{ ...pods[0], uid: "replacement" }, pods[1]]);
  await waitFor(() => expect(podRow(pods[0].name)).toBeTruthy());
  expect(review.contains(document.activeElement)).toBe(true);
  if (close === "Escape") await userEvent.keyboard("{Escape}");
  else await userEvent.click(within(review).getByRole("button", { name: "Cancel" }));
  const grid = podRow(pods[1].name).closest('[role="grid"]')!;
  await waitFor(() => expect(grid.contains(document.activeElement) && document.activeElement?.hasAttribute("data-row-key")).toBe(true));
  expect(podRow(pods[0].name).getAttribute("aria-selected")).toBe("false");
  expect(screen.queryByRole("region", { name: /^Details for/ })).toBeNull();
  expect(plans()).toHaveLength(1);
  expect(vi.mocked(fetch).mock.calls.some(([url]) => String(url).endsWith("/apply"))).toBe(false);
});
it("after a ctrl+delete removal focus is on a row, not the body", async () => {
  const { serve, plans } = serveDeletes();
  const three = [...pods, { ...pods[1], uid: "api-third", name: "api-third" }];
  const watches = await renderPods(undefined, false, serve);
  updatePods(watches, three);
  await screen.findByRole("gridcell", { name: "api-third" });
  const first = startAtFirstPod();
  expect(press(first).defaultPrevented).toBe(true);
  const review = await screen.findByRole("dialog", { name: `Delete Pod ${pods[0].name}` });
  expect(plans()).toEqual([expect.objectContaining({ action: "delete", params: { expected_uid: pods[0].uid } })]);
  fireEvent.click(within(review).getByRole("button", { name: "Delete" }));
  await waitFor(() => expect(screen.queryByRole("dialog", { name: `Delete Pod ${pods[0].name}` })).toBeNull());
  await waitFor(() => expect(document.activeElement).toBe(first));
  // The watch then says the pod is gone.
  updatePods(watches, three.slice(1));
  await waitFor(() => expect(first.isConnected).toBe(false));
  expect(document.activeElement).not.toBe(document.body);
  expect(document.activeElement).toBe(podRow(pods[1].name));
});

it("ctrl+delete never acts from a field, a kind tab or a dialog", async () => {
  const { serve, plans } = serveDeletes();
  await renderPods(undefined, false, serve);
  const first = startAtFirstPod();
  const details = () => screen.queryByRole("region", { name: /^Details for/ });
  const nothing = async () => {
    await act(async () => {});
    expect(plans()).toHaveLength(0);
    expect(screen.queryByRole("dialog", { name: /^Delete Pod/ })).toBeNull();
  };

  // The filter: Ctrl+Delete and Ctrl+Backspace edit the text, as they always do.
  const filter = screen.getByRole("textbox", { name: /Filter by name/ });
  filter.focus();
  expect(press(filter).defaultPrevented).toBe(false);
  expect(press(filter, { key: "Backspace", ctrlKey: true }).defaultPrevented).toBe(false);
  expect(press(filter, { key: "Backspace", metaKey: true }).defaultPrevented).toBe(false);
  await nothing();
  expect(details()).toBeNull();

  // The selected kind tab.
  const kindTab = within(screen.getByRole("tablist", { name: "Kinds" })).getByRole("tab", { selected: true });
  kindTab.focus();
  expect(press(kindTab).defaultPrevented).toBe(false);
  await nothing();
  expect(details()).toBeNull();

  // The "?" sheet's Close button.
  first.focus();
  fireEvent.keyDown(first, { key: "?" });
  const sheet = await screen.findByRole("dialog", { name: "All shortcuts" });
  const close = within(sheet).getByRole("button", { name: /Close/ });
  expect(document.activeElement).toBe(close);
  press(close);
  await nothing();
  expect(details()).toBeNull();
  fireEvent.keyDown(close, { key: "Escape" });

  // The palette's input.
  fireEvent.keyDown(document.activeElement ?? document.body, { key: "k", ctrlKey: true });
  const input = within(screen.getByRole("dialog", { name: "Commands" })).getByRole("combobox");
  expect(document.activeElement).toBe(input);
  expect(press(input).defaultPrevented).toBe(false);
  await nothing();
  expect(details()).toBeNull();
  fireEvent.keyDown(input, { key: "Escape" });

  // The YAML editor.
  const row = podRow(pods[0].name);
  row.focus();
  fireEvent.keyDown(row, { key: "e" });
  const editor = await waitFor(() => {
    const box = details()?.querySelector<HTMLElement>('[contenteditable="true"]');
    if (!box) throw new Error("Waiting for the editor");
    return box;
  });
  await waitFor(() => expect(document.activeElement).toBe(editor));
  expect(press(editor).defaultPrevented).toBe(false);
  expect(press(editor, { key: "Backspace", metaKey: true }).defaultPrevented).toBe(false);
  await nothing();
  expect(editor.isConnected).toBe(true);
});

it("lists the dock's close and return shortcuts in help", async () => {
  renderShell();
  fireEvent.keyDown(document.body, { key: "?" });
  const help = within(await screen.findByRole("dialog", { name: "All shortcuts" }));
  expect(help.getByText("Back to the table, same row (never closes a log)")).toBeTruthy();
  expect(help.getByText("Back to the table, from a log or a shell")).toBeTruthy();
  expect(help.getByText("Delete what has the focus: a resource row (reviewed first) or a dock tab")).toBeTruthy();
});

const terminalOf = () => document.querySelector<HTMLTextAreaElement>(".xterm textarea");

it("S still opens a shell that takes the keyboard", async () => {
  await renderPods();
  const first = startAtFirstPod();
  fireEvent.keyDown(first, { key: "s" });
  const tab = await screen.findByRole("tab", { name: new RegExp(`^Shell.*${pods[0].name}`) });
  expect(tab.getAttribute("aria-selected")).toBe("true");
  await waitFor(() => expect(document.activeElement).toBe(terminalOf()));
});

it("alt+up from a shell returns to the table", async () => {
  await renderPods();
  const first = startAtFirstPod();
  fireEvent.keyDown(first, { key: "s" });
  await waitFor(() => expect(document.activeElement).toBe(terminalOf()));
  const terminal = terminalOf()!;
  // Esc is the terminal's (vim, less).
  expect(fireEvent.keyDown(terminal, { key: "Escape" })).toBe(true);
  expect(document.activeElement).toBe(terminal);
  expect(fireEvent.keyDown(terminal, { key: "ArrowUp", altKey: true })).toBe(false);
  await waitFor(() => expect(document.activeElement).toBe(first));
  expect(screen.getByRole("tab", { name: new RegExp(`^Shell.*${pods[0].name}`) })).toBeTruthy();
});

it("in a shell the bar says alt up goes back to the table", async () => {
  await renderPods();
  const first = startAtFirstPod();
  fireEvent.keyDown(first, { key: "s" });
  await waitFor(() => expect(document.activeElement).toBe(terminalOf()));
  const strip = await screen.findByRole("navigation", { name: "Keyboard shortcuts: shell" });
  expect(within(strip).getAllByRole("listitem")[0].textContent).toBe("Alt ↑ back to the table");
  expect(strip.textContent).not.toContain("Esc");
  expect(zoneDock().getAttribute("data-keyboard-zone")).toBe("logs");
  fireEvent.keyDown(terminalOf()!, { key: "ArrowUp", altKey: true });
  await screen.findByRole("navigation", { name: "Keyboard shortcuts: table" });
  expect(screen.queryByRole("navigation", { name: "Keyboard shortcuts: shell" })).toBeNull();
});

it("alt+up leaves a terminal that stops the key on its textarea, at once and unsent", async () => {
  await renderPods();
  const first = startAtFirstPod();
  fireEvent.keyDown(first, { key: "s" });
  await waitFor(() => expect(document.activeElement).toBe(terminalOf()));
  const terminal = terminalOf()!;
  xterm.stopsKeys = true;
  // Typed keys are the shell's.
  fireEvent.keyDown(terminal, { key: "a" });
  expect(xterm.typed).toEqual(["a"]);
  expect(fireEvent.keyDown(terminal, { key: "ArrowUp", altKey: true })).toBe(false);
  // Same tick: no frame to wait for, so nothing can take the focus first.
  expect(document.activeElement).toBe(first);
  expect(xterm.typed).toEqual(["a"]);
  // Held, it leaves once and still sends nothing.
  act(() => terminal.focus());
  expect(fireEvent.keyDown(terminal, { key: "ArrowUp", altKey: true, repeat: true })).toBe(false);
  expect(document.activeElement).toBe(terminal);
  expect(xterm.typed).toEqual(["a"]);
});

it("alt+down from a row moves into the follow log and esc comes back", async () => {
  await renderPods();
  const first = startAtFirstPod();
  fireEvent.keyDown(first, { key: "l" });
  await logTab(pods[0].name);
  expect(document.activeElement).toBe(first);
  expect(fireEvent.keyDown(first, { key: "ArrowDown", altKey: true })).toBe(false);
  const log = screen.getByRole("log");
  expect(document.activeElement).toBe(log);
  expect(first.getAttribute("aria-selected")).toBe("true");
  fireEvent.keyDown(log, { key: "Escape" });
  await waitFor(() => expect(document.activeElement).toBe(first));
  expect(screen.getAllByRole("tab", { name: /Logs/ })).toHaveLength(1);
  expect(logStream(pods[0].name).closedByClient).toBe(false);
});

it("alt+down works from the audit log too, and says so with nothing open", async () => {
  renderShell();
  fireEvent.click(screen.getByRole("button", { name: "Audit log" }));
  const main = screen.getByRole("main");
  await waitFor(() => expect(document.activeElement).toBe(main));
  expect(fireEvent.keyDown(main, { key: "ArrowDown", altKey: true })).toBe(false);
  expect(screen.getByText("No logs open yet: press L on a pod first.")).toBeTruthy();
  expect(document.activeElement).toBe(main);
});

it("moving to a deployment keeps the last pod and says so", async () => {
  await renderPods();
  const first = startAtFirstPod();
  fireEvent.keyDown(first, { key: "l" });
  await logTab(pods[0].name);
  const main = screen.getByRole("main");
  main.focus();
  fireEvent.keyDown(main, { key: "ArrowRight" });
  await screen.findByRole("grid", { name: "Deployments by cluster" });
  const socket = await waitFor(() => {
    const connection = FakeWebSocket.instances.filter(w => w.params.get("kind") === "deployments.apps" && !w.closedByClient).at(-1);
    if (!connection) throw new Error("Waiting for the Deployments watch");
    return connection;
  });
  act(() => {
    socket.emit({ type: "cluster_status", cluster_id: "c1", state: "ready", message: null });
    socket.emit({ type: "snapshot", cluster_id: "c1", part: 0, last: true, rows: [{
      uid: "dep", cluster_id: "c1", kind: "Deployment", namespace: "demo", name: "api",
      created_at: null, labels: {}, columns: {},
    }] });
  });
  await screen.findByRole("gridcell", { name: "api" });
  main.focus();
  fireEvent.keyDown(main, { key: "ArrowDown" });
  await new Promise((resolve) => setTimeout(resolve, FOLLOW_SETTLE_MS));
  const pane = screen.getByRole("region", { name: `Logs for ${pods[0].name}` });
  await waitFor(() => expect(within(pane).getByRole("status").textContent)
    .toBe(`Still showing ${pods[0].name}. Press l to open the logs of this deployment.`));
  expect(logStream(pods[0].name).closedByClient).toBe(false);
});

it("does not close an open pod inspector on a repeated Escape after returning", async () => {
  await renderPods();
  const first = startAtFirstPod();
  fireEvent.keyDown(first, { key: "Enter" });
  const inspector = screen.getByRole("region", { name: /^Details for/ });
  first.focus();
  fireEvent.keyDown(first, { key: "l" });
  const tab = await logTab(pods[0].name);
  tab.focus();
  fireEvent.keyDown(tab, { key: "Escape" });
  await waitFor(() => expect(document.activeElement).toBe(first));
  fireEvent.keyDown(first, { key: "Escape", repeat: true });
  expect(inspector.isConnected).toBe(true);
});

it("does not pull focus back from a workspace control after a deferred return", async () => {
  await renderPods();
  const first = startAtFirstPod();
  fireEvent.keyDown(first, { key: "l" });
  const tab = await logTab(pods[0].name);
  fireEvent.keyDown(tab, { key: "ArrowUp", altKey: true });
  const filter = screen.getByRole("textbox", { name: /Filter by name/ });
  filter.focus();
  await act(() => new Promise<void>((resolve) => requestAnimationFrame(() => resolve())));
  expect(document.activeElement).toBe(filter);
});

it("existing settings route shows global cloud sections and retains pinned kinds and browser notices", async () => {
  grantsFixture.current.push({ app: "omnikrux", role: "viewer", scope: {} }); // Security and cloud accounts
  const ws = defaultWorkspace();
  stubClusters([east, { ...east, id: 'c2', name: 'West' }]);
  ws.kubernetes.tabs[0].view = kindView(HOME, 'pods', ['c1']);
  localStorage.setItem("omnikrux.workspace", JSON.stringify(ws));
  localStorage.setItem("omnikrux.pinnedKinds", "invalid-json");
  history.replaceState(null, "", "/#/settings/kubernetes");
  renderShell();

  expect(await screen.findByRole("heading", { name: "Settings", level: 1 })).toBeTruthy();
  expect(location.hash).toBe("#/settings/kubernetes");
  const menu = within(screen.getByRole("navigation", { name: "Settings sections" }));
  expect(menu.getAllByRole("link", { current: "page" }).at(-1)?.textContent).toMatch(/Kubernetes|App settings/); // the group is the page when one app is installed
  const pins = screen.getByRole("region", { name: "Pinned kinds" });
  expect(pins.id).toBe("pinned-kinds");
  expect(within(pins).getByRole("button", { name: "Actions for Pods" })).toBeTruthy();
  fireEvent.click(menu.getByRole("link", { name: "Connections" }));
  fireEvent.click(menu.getByRole("link", { name: "Cloud accounts" }));
  expect(screen.getByRole("heading", { name: "Cloud accounts" })).toBeTruthy();
  fireEvent.click(menu.getByRole("link", { name: "Clusters" }));
  expect(await screen.findByText("West")).toBeTruthy();
  fireEvent.click(menu.getByRole("link", { name: "You" }));
  expect(location.hash).toBe("#/settings/look");
  const browser = screen.getByRole("region", { name: "This browser" });
  expect(browser.id).toBe("this-browser");
  expect(within(browser).getByRole("alert").textContent).toContain("Your saved pinned kinds couldn't be read");
  expect(screen.queryByRole("heading", { name: "Clusters" })).toBeNull();
});

it("switching from a scoped split to Settings and back restores both panes and the active tab's history", async () => {
  const ws = defaultWorkspace();
  const tab = ws.kubernetes.tabs[0];
  const pods = kindView(HOME, "pods", ["c1"]);
  tab.view = kindView(pods, "deployments.apps");
  tab.back = [pods];
  ws.kubernetes.tabs.push({ id: "peer", view: HOME, back: [], forward: [], scrollTop: 0 });
  localStorage.setItem("omnikrux.workspace", JSON.stringify(ws));
  renderShell();

  const getTabs = () => within(screen.getByRole("tablist", { name: "Kubernetes tabs" }));
  const deploymentTab = { name: "Deployments · East", selected: true };
  await getTabs().findByRole("tab", deploymentTab);
  fireEvent.contextMenu(getTabs().getByRole("tab", { name: "Home" }));
  fireEvent.click(screen.getByRole("menuitem", { name: "Split side by side" }));
  expect(await screen.findByRole("region", { name: "Home" })).toBeTruthy();
  expect(await screen.findByRole("region", { name: "Deployments · East" })).toBeTruthy();
  const activeHash = location.hash;

  const rail = within(screen.getByRole("navigation", { name: "Apps" }));
  fireEvent.click(rail.getByRole("button", { name: "Settings" }));
  expect(await screen.findByRole("heading", { name: "Settings", level: 1 })).toBeTruthy();
  expect(location.hash).toBe("#/settings");
  expect(screen.queryByRole("region", { name: "Deployments · East" })).toBeNull();

  fireEvent.click(rail.getByRole("button", { name: "Kubernetes" }));
  expect(location.hash).toBe(activeHash);
  expect(getTabs().getByRole("tab", deploymentTab)).toBeTruthy();
  expect(getTabs().getAllByRole("tab")).toHaveLength(2);
  expect(screen.getByRole("region", { name: "Home" })).toBeTruthy();
  expect(await screen.findByRole("region", { name: "Deployments · East" })).toBeTruthy();
  fireEvent.click(screen.getByRole("button", { name: "Back" }));
  expect(await screen.findByRole("region", { name: "Pods · East" })).toBeTruthy();
  expect(getTabs().getByRole("tab", { name: "Pods · East", selected: true })).toBeTruthy();
  fireEvent.click(screen.getByRole("button", { name: "Forward" }));
  expect(await screen.findByRole("region", { name: "Deployments · East" })).toBeTruthy();
});

const zonePane = () => document.querySelector('[data-active-pane="true"]')!;
const zoneDock = () => document.querySelector("[data-dock]")!;

it("the lilac outline moves with the keyboard", async () => {
  await renderPods();
  // Script focus at load draws no ring; the first key press does.
  expect(zonePane().hasAttribute("data-keyboard-zone")).toBe(false);
  fireEvent.pointerDown(document.body);
  expect(zonePane().hasAttribute("data-keyboard-zone")).toBe(false);
  fireEvent.keyDown(document.body, { key: "Shift" });
  await waitFor(() => expect(zonePane().getAttribute("data-keyboard-zone")).toBe("table"));
  expect(zoneDock().hasAttribute("data-keyboard-zone")).toBe(false);
  const first = startAtFirstPod();
  fireEvent.keyDown(first, { key: "l" });
  await logTab(pods[0].name);
  fireEvent.keyDown(first, { key: "ArrowDown", altKey: true });
  await waitFor(() => expect(zoneDock().getAttribute("data-keyboard-zone")).toBe("logs"));
  expect(zonePane().hasAttribute("data-keyboard-zone")).toBe(false);
  fireEvent.keyDown(document.activeElement!, { key: "Escape" });
  await waitFor(() => expect(zonePane().getAttribute("data-keyboard-zone")).toBe("table"));
  expect(zoneDock().hasAttribute("data-keyboard-zone")).toBe(false);
  fireEvent.keyDown(document.activeElement!, { key: "/" });
  const filter = within(screen.getByRole("group", { name: "Filter rows" })).getByRole("textbox") as HTMLInputElement;
  filter.focus();
  await waitFor(() => expect(zonePane().hasAttribute("data-keyboard-zone")).toBe(false));
  expect(zoneDock().hasAttribute("data-keyboard-zone")).toBe(false);
});

it("/ still focuses Filter rows in Kubernetes after Monitoring", async () => {
  await renderPods();
  const filter = () => within(screen.getByRole("group", { name: "Filter rows" })).getByRole("textbox");
  fireEvent.keyDown(document.body, { key: "2", code: "Digit2", altKey: true });
  await screen.findByRole("heading", { name: "Monitoring" });
  // Monitoring shows no Kubernetes filter, and its "/" leaves Kubernetes alone.
  expect(screen.queryByRole("group", { name: "Filter rows" })).toBeNull();
  fireEvent.keyDown(document.activeElement ?? document.body, { key: "1", code: "Digit1", altKey: true });
  await waitFor(() => expect(screen.getByRole("group", { name: "Filter rows" })).toBeTruthy());
  const main = screen.getByRole("main");
  main.focus();
  fireEvent.keyDown(main, { key: "/" });
  expect(document.activeElement).toBe(filter());
});

it("a Home tab's pane has no keyboard zone outline", async () => {
  renderShell();
  expect(screen.getByRole("heading", { name: "Where do you want to look?" })).toBeTruthy();
  const main = screen.getByRole("main");
  main.focus();
  expect(document.activeElement).toBe(main);
  await act(async () => { await Promise.resolve(); });
  expect(zonePane().hasAttribute("data-keyboard-zone")).toBe(false);
});

it("no element carries the outline while a dialog or the ? sheet is open", async () => {
  const { serve } = serveDeletes();
  await renderPods(undefined, false, serve);
  const first = startAtFirstPod();
  await waitFor(() => expect(zonePane().getAttribute("data-keyboard-zone")).toBe("table"));
  press(first);
  await screen.findByRole("dialog", { name: `Delete Pod ${pods[0].name}` });
  await waitFor(() => expect(document.querySelector("[data-keyboard-zone]")).toBeNull());
  fireEvent.click(screen.getByRole("button", { name: "Cancel" }));
  await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
  await waitFor(() => expect(zonePane().getAttribute("data-keyboard-zone")).toBe("table"));
  fireEvent.keyDown(document.activeElement!, { key: "?" });
  await screen.findByRole("dialog", { name: "All shortcuts" });
  await waitFor(() => expect(document.querySelector("[data-keyboard-zone]")).toBeNull());
});

it("a zone change does not re-render the table rows", async () => {
  await renderPods();
  const first = startAtFirstPod();
  fireEvent.keyDown(first, { key: "l" });
  await logTab(pods[0].name);
  await waitFor(() => expect(zonePane().getAttribute("data-keyboard-zone")).toBe("table"));
  await act(async () => { await new Promise((r) => setTimeout(r, FOLLOW_SETTLE_MS + 50)); });
  const before = rowRenders.count;
  expect(before).toBeGreaterThan(0);
  fireEvent.keyDown(first, { key: "ArrowDown", altKey: true });
  await waitFor(() => expect(zoneDock().getAttribute("data-keyboard-zone")).toBe("logs"));
  fireEvent.keyDown(document.activeElement!, { key: "Escape" });
  await waitFor(() => expect(zonePane().getAttribute("data-keyboard-zone")).toBe("table"));
  expect(rowRenders.count).toBe(before);
});

it.each([{ key: "Escape" }, { key: "ArrowUp", altKey: true }])("$key from logs reveals and focuses the selected virtualized row", async (keys) => {
  const watches = await renderPods();
  const many = Array.from({ length: 10000 }, (_, i) => ({ ...pods[0], uid: "z" + i, name: "z" + i }));
  updatePods(watches, [...pods, ...many]);
  const first = startAtFirstPod();
  const targetKey = first.dataset.rowKey;
  fireEvent.keyDown(first, { key: "l" });
  const tab = await logTab(pods[0].name);
  tab.focus();
  const grid = first.closest<HTMLElement>('[role="grid"]')!;
  const viewport = grid.parentElement!;
  Object.defineProperty(viewport, "scrollHeight", { value: 360200 });
  let requested: number | undefined;
  viewport.scrollTo = ((opts: ScrollToOptions) => { requested = opts.top; }) as typeof viewport.scrollTo;
  fireEvent.scroll(viewport, { target: { scrollTop: 36000 } });
  expect(first.isConnected).toBe(false);
  expect(grid.querySelectorAll("[data-row-key]").length).toBeLessThan(60);
  fireEvent.keyDown(tab, keys);
  expect(requested).toBeDefined();
  fireEvent.scroll(viewport, { target: { scrollTop: requested } });
  await waitFor(() => expect(document.activeElement).toBe(podRow(pods[0].name)));
  expect((document.activeElement as HTMLElement).dataset.rowKey).toBe(targetKey);
  expect(viewport.scrollTop).toBeLessThan(100);
  expect(grid.querySelectorAll("[data-row-key]").length).toBeLessThan(60);
  expect(await logTab(pods[0].name)).toBe(tab);
  expect(logStream(pods[0].name).closedByClient).toBe(false);
});

it("closing the final focused log keeps an offscreen selection outside the deferred return", async () => {
  const watches = await renderPods();
  updatePods(watches, [...pods, ...Array.from({ length: 200 }, (_, i) => ({ ...pods[0], uid: "z" + i, name: "z" + i }))]);
  const selected = startAtFirstPod();
  fireEvent.keyDown(selected, { key: "l" });
  const tab = await logTab(pods[0].name);
  tab.focus();
  const viewport = selected.closest<HTMLElement>('[role="grid"]')!.parentElement!;
  Object.defineProperty(viewport, "scrollHeight", { value: 8000 });
  fireEvent.scroll(viewport, { target: { scrollTop: 3600 } });
  expect(selected.isConnected).toBe(false);
  const scroll = vi.fn();
  viewport.scrollTo = scroll;
  const frames: FrameRequestCallback[] = [];
  const raf = vi.spyOn(window, "requestAnimationFrame").mockImplementation(callback => frames.push(callback));
  try {
    press(tab);
    expect(tab.isConnected).toBe(false);
    expect(frames.length).toBeGreaterThan(0);
    const field = screen.getByRole("textbox", { name: /Filter by name/ });
    field.focus();
    field.blur();
    act(() => frames.splice(0).forEach(callback => callback(performance.now())));
    expect(scroll).not.toHaveBeenCalled();
    expect(document.activeElement).toBe(screen.getByRole("main"));
    expect(viewport.scrollTop).toBe(3600);
  } finally {
    raf.mockRestore();
  }
});

it("Ctrl K outside Monitoring still opens the palette", async () => {
  renderShell();
  const box = await screen.findByRole("button", { name: "Commands and kinds" });
  expect(box.getAttribute("aria-keyshortcuts")).toBe("Control+K :");
  expect(box.getAttribute("aria-haspopup")).toBe("dialog");
  expect(box.textContent).toContain("pods, deploy, svc, helm…");
  fireEvent.keyDown(document.body, { key: "k", ctrlKey: true });
  const input = within(screen.getByRole("dialog", { name: "Commands" })).getByRole("combobox");
  expect(document.activeElement).toBe(input);
  fireEvent.keyDown(input, { key: "Escape" });
  await waitFor(() => expect(screen.queryByRole("dialog", { name: "Commands" })).toBeNull());
  expect(document.activeElement).not.toBe(document.body);
});

it("the top bar names Monitoring's Find", async () => {
  renderShell();
  fireEvent.keyDown(document.body, { key: "2", code: "Digit2", altKey: true });
  await screen.findByRole("heading", { name: "Monitoring" });
  expect(screen.queryByRole("button", { name: "Commands and kinds" })).toBeNull();
  const box = screen.getByRole("button", { name: "Find in Monitoring" });
  expect(box.getAttribute("aria-keyshortcuts")).toBe("/ Control+K");
  expect(box.hasAttribute("aria-haspopup")).toBe(false);
  expect(box.textContent).toContain("projects, dashboards, sources…");
  expect(box.textContent).not.toContain("pods");
  const find = screen.getByRole("textbox", { name: "Find anything" });
  fireEvent.click(box);
  expect(document.activeElement).toBe(find);
  expect(screen.queryByRole("dialog")).toBeNull();
  // Ctrl K comes to the same Find, and ":" opens nothing here.
  (screen.getByRole("main") as HTMLElement).focus();
  fireEvent.keyDown(document.body, { key: "k", ctrlKey: true });
  expect(document.activeElement).toBe(find);
  (screen.getByRole("main") as HTMLElement).focus();
  fireEvent.keyDown(document.body, { key: ":" });
  expect(screen.queryByRole("dialog")).toBeNull();
  expect(document.activeElement).not.toBe(document.body);
  // Back in Kubernetes, the box and Ctrl K are the palette's again.
  fireEvent.keyDown(document.body, { key: "1", code: "Digit1", altKey: true });
  expect(await screen.findByRole("button", { name: "Commands and kinds" })).toBeTruthy();
});

// The rail and the app pages follow the hub's list of apps (GET /api/hub/apps).
const hubWith = (monitoring?: Partial<HubApp>): HubApps => ({
  hub: { version: "0.1.0" },
  apps: [hubApp("kubernetes"), ...(monitoring ? [hubApp("monitoring", monitoring)] : [])],
  available: monitoring ? [] : [{ id: "monitoring", title: "Monitoring" }],
});

it("the rail shows an app that is running without a dot", () => {
  render(<Rail app="kubernetes" apps={hubWith({}).apps} onSelect={() => {}} />, { wrapper: RailClient });
  expect(screen.getByRole("button", { name: "Monitoring" })).toBeTruthy();
  expect(screen.queryByTestId("app-warn-dot")).toBeNull();
});
it("the rail keeps an app that is not responding and marks it", () => {
  render(<Rail app="kubernetes" apps={hubWith({ state: "not_responding" }).apps} onSelect={() => {}} />, { wrapper: RailClient });
  expect(screen.getByRole("button", { name: "Monitoring, not responding" })).toBeTruthy();
  expect(screen.getAllByTestId("app-warn-dot")).toHaveLength(1);
});
it("the rail keeps an app that needs a newer hub, without a dot", () => {
  render(<Rail app="kubernetes" apps={hubWith({ state: "needs_newer_hub" }).apps} onSelect={() => {}} />, { wrapper: RailClient });
  expect(screen.getByRole("button", { name: "Monitoring" })).toBeTruthy();
  expect(screen.queryByTestId("app-warn-dot")).toBeNull();
});
it("the rail leaves out an app that is not installed, and shows only the hub's items while loading", () => {
  const { rerender } = render(<Rail app="kubernetes" apps={hubWith().apps} onSelect={() => {}} />, { wrapper: RailClient });
  expect(screen.queryByRole("button", { name: "Monitoring" })).toBeNull();
  expect(screen.getByRole("button", { name: "Kubernetes" })).toBeTruthy();
  rerender(<Rail app="settings" apps={undefined} onSelect={() => {}} />);
  expect(Array.from(screen.getByRole("navigation", { name: "Apps" }).querySelectorAll("button")).map(b => b.getAttribute("aria-label"))).toEqual(["Today", "Audit log", "Settings", "Show app names"]);
});

it("Alt+2 does nothing when Monitoring is not installed", async () => {
  hubFixture.current = hubWith();
  renderShell();
  await screen.findByRole("button", { name: "Kubernetes" });
  fireEvent.keyDown(document.body, { key: "2", code: "Digit2", altKey: true });
  expect(screen.queryByText("Loading Monitoring…")).toBeNull();
  expect(screen.queryByRole("heading", { name: "Monitoring" })).toBeNull();
  expect(screen.getByRole("button", { name: "Kubernetes" }).getAttribute("aria-current")).toBe("page");
});
it("a Monitoring that is not responding shows the full page with Try again and the way to Settings", async () => {
  hubFixture.current = hubWith({ state: "not_responding" });
  renderShell();
  fireEvent.keyDown(document.body, { key: "2", code: "Digit2", altKey: true });
  expect(await screen.findByRole("heading", { name: "Monitoring is not responding" })).toBeTruthy();
  expect(screen.queryByRole("heading", { name: "Monitoring" })).toBeNull();
  expect(screen.getByRole("button", { name: "Try again" })).toBeTruthy();
  await userEvent.click(screen.getByRole("button", { name: "Open Settings, Apps" }));
  expect(await screen.findByRole("heading", { name: "Apps and versions" })).toBeTruthy();
});
it("a Monitoring that needs a newer hub shows that page and never loads its screens", async () => {
  hubFixture.current = hubWith({ state: "needs_newer_hub", version: "0.3.0", needs_hub: "0.2.0" });
  renderShell();
  fireEvent.keyDown(document.body, { key: "2", code: "Digit2", altKey: true });
  expect(await screen.findByRole("heading", { name: "Monitoring needs a newer hub" })).toBeTruthy();
  expect(screen.getByText("monitoring-v0.3.0 needs hub 0.2.0 or newer, and this hub is 0.1.0. Update the hub image to load it.")).toBeTruthy();
  expect(screen.queryByText("Loading Monitoring…")).toBeNull();
  expect(screen.queryByRole("heading", { name: "Monitoring" })).toBeNull();
});
it("one forwarded 503 app_not_responding keeps the app and shows a strip, three switch to the not responding page", async () => {
  renderShell();
  fireEvent.keyDown(document.body, { key: "2", code: "Digit2", altKey: true });
  expect(await screen.findByRole("heading", { name: "Monitoring" })).toBeTruthy();
  vi.stubGlobal("fetch", vi.fn(async () => new Response(
    JSON.stringify({ detail: { code: "app_not_responding", message: "Monitoring is not responding." } }),
    { status: 503, headers: { "content-type": "application/json" } })));
  const hit = () => act(async () => { await getJson("/api/monitoring/sources").catch(() => {}); });
  await hit();
  await hit();
  expect(await screen.findByText("Reconnecting…")).toBeTruthy();
  expect(screen.getByRole("heading", { name: "Monitoring" })).toBeTruthy();
  // Two quick answers were one burst: the app stays. Answers a second apart count.
  vi.useFakeTimers({ toFake: ["Date"], now: Date.now() });
  try {
    vi.setSystemTime(Date.now() + 1100); await hit();
    vi.setSystemTime(Date.now() + 1100); await hit();
  } finally { vi.useRealTimers(); }
  expect(await screen.findByRole("heading", { name: "Monitoring is not responding" })).toBeTruthy();
  expect(screen.queryByRole("heading", { name: "Monitoring" })).toBeNull();
});

it("the dock belongs to its tab: a new Home tab opens with no dock, and the first tab gets it back", async () => {
  await renderPods();
  const first = startAtFirstPod();
  fireEvent.keyDown(first, { key: "l" });
  await logTab(pods[0].name);
  const slot = () => screen.getByTestId("dock-slot");
  expect(slot().style.display).toBe("contents");
  fireEvent.click(screen.getByRole("button", { name: "New tab" }));
  await waitFor(() => expect(slot().style.display).toBe("none"));
  fireEvent.click(within(screen.getByRole("tablist", { name: "Kubernetes tabs" })).getAllByRole("tab")[0]);
  await waitFor(() => expect(slot().style.display).toBe("contents"));
});

it("R9: after the command palette closes, focus is back on the row, not the filter, so ? opens help", async () => {
  await renderPods();
  const first = startAtFirstPod();
  fireEvent.keyDown(first, { key: "k", ctrlKey: true });
  const box = await screen.findByRole("combobox");
  fireEvent.keyDown(box, { key: "Escape" });
  await waitFor(() => expect(screen.queryByRole("combobox")).toBeNull());
  const filter = within(screen.getByRole("group", { name: "Filter rows" })).getByRole("textbox") as HTMLInputElement;
  expect(document.activeElement).not.toBe(filter);
  fireEvent.keyDown(document.activeElement!, { key: "?" });
  expect(filter.value).toBe("");
});

it("a Settings tab named in the address wins over the remembered one, from any app, and the address stays", async () => {
  hubFixture.current = { ...bothRunning(), apps: [...bothRunning().apps, hubApp("calendar"), hubApp("calendar", { id: "email", title: "Email" } as never)] };
  try {
    history.replaceState(null, "", "/#/settings/calendar");
    renderShell();
    await screen.findByRole("link", { name: "Calendar", current: "page" });
    fireEvent.click(screen.getByRole("button", { name: "Audit log" }));
    await screen.findByRole("heading", { name: "Audit log" });
    expect(location.hash).toBe("#/audit");
    history.pushState(null, "", "/#/settings/email");
    window.dispatchEvent(new PopStateEvent("popstate", { state: null }));
    window.dispatchEvent(new HashChangeEvent("hashchange"));
    expect(await screen.findByRole("link", { name: "Email", current: "page" })).toBeTruthy();
    expect(location.hash).toBe("#/settings/email");
  } finally { hubFixture.current = bothRunning(); }
});

it.each(["/#/email", "/#/settings/email"])("without a role on Email %s says so instead of loading what the hub refuses", async (address) => {
  grantsFixture.current = [{ app: "omnikrux", role: "admin", scope: {} }];
  hubFixture.current = { ...bothRunning(), apps: [...bothRunning().apps, hubApp("calendar", { id: "email", title: "Email" } as never)] };
  try {
    history.replaceState(null, "", address);
    renderShell();
    // The full page is a heading; the Settings tab is a line inside Settings.
    expect(await screen.findByText(/^No access to Email yet/)).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Write" })).toBeNull();
    expect(screen.queryByText(/Loading Email/)).toBeNull();
  } finally { hubFixture.current = bothRunning(); }
});

const withCloud = () => ({ ...bothRunning(), apps: [...bothRunning().apps, hubApp("calendar", { id: "infra", title: "Cloud", ui_entry: "/apps/infra/entry.js" } as never)] });

it.each(["/#/infra", "/#/settings/infra"])("without a role on Cloud %s says so instead of loading what the hub refuses", async (address) => {
  grantsFixture.current = [{ app: "omnikrux", role: "admin", scope: {} }];
  hubFixture.current = withCloud();
  try {
    history.replaceState(null, "", address);
    renderShell();
    expect(await screen.findByText(/^No access to Cloud yet/)).toBeTruthy();
    expect(screen.queryByText(/Loading Cloud/)).toBeNull();
    expect(screen.queryByRole("button", { name: "Cloud settings" })).toBeNull();
  } finally { hubFixture.current = bothRunning(); }
});

it("Cloud's header Settings button lands on Settings, Cloud", async () => {
  grantsFixture.current = [{ app: "infra", role: "viewer", scope: {} }];
  hubFixture.current = withCloud();
  try {
    history.replaceState(null, "", "/#/infra");
    renderShell();
    fireEvent.click(await screen.findByRole("button", { name: "Cloud settings" }));
    expect(location.hash).toBe("#/settings/infra");
  } finally { hubFixture.current = bothRunning(); }
});

it.each<[string, Grant]>([
  ["a Viewer", { app: "infra", role: "viewer", scope: {} }],
  ["a Viewer of one environment", { app: "infra", role: "viewer", scope: { environment: "e1" } }],
])("%s on Cloud gets the app", async (_who, grant) => {
  grantsFixture.current = [grant];
  hubFixture.current = withCloud();
  try {
    history.replaceState(null, "", "/#/infra");
    renderShell();
    expect(await screen.findByText("The Cloud app")).toBeTruthy();
  } finally { hubFixture.current = bothRunning(); }
});

const everyApp = () => ({ ...bothRunning(), apps: [...withCloud().apps, hubApp("calendar"), hubApp("calendar", { id: "compliance", title: "Compliance", ui_entry: "/apps/compliance/entry.js" } as never)] });
const emailOnly: Grant = { app: "email", role: "viewer", scope: {} };

it.each([["kubernetes", "Kubernetes"], ["monitoring", "Monitoring"], ["calendar", "Calendar"], ["compliance", "Compliance"]])("without a role on %s the app says no access, and so does its Settings tab", async (id, title) => {
  grantsFixture.current = [emailOnly];
  hubFixture.current = everyApp();
  try {
    // Kubernetes' Settings tab holds the hub's own sections and Compliance has none.
    for (const address of [`/#/${id}`, ...(id === "monitoring" || id === "calendar" ? [`/#/settings/${id}`] : [])]) {
      // Kubernetes and Monitoring have no address of their own: the saved app names them.
      history.replaceState(null, "", address);
      if (address === `/#/${id}`) localStorage.setItem("omnikrux.workspace", JSON.stringify({ ...defaultWorkspace(), app: id }));
      renderShell();
      expect(await screen.findByText(new RegExp(`^No access to ${title} yet`))).toBeTruthy();
      expect(screen.queryByText(/did not load/)).toBeNull();
      expect(screen.queryByRole("button", { name: `${title} settings` })).toBeNull();
      expect(screen.queryByRole("tablist", { name: "Kubernetes tabs" })).toBeNull();
      expect(screen.queryByRole("button", { name: /clusters, kinds|Find in Monitoring/ })).toBeNull();
      cleanup();
    }
  } finally { hubFixture.current = bothRunning(); }
});

it.each<[string, Grant]>([
  ["a Member", { app: "compliance", role: "member", scope: {} }],
  ["an Auditor of one environment", { app: "compliance", role: "auditor", scope: { environment: "e1" } }],
])("%s on Compliance gets the app", async (_who, grant) => {
  grantsFixture.current = [grant];
  hubFixture.current = everyApp();
  try {
    history.replaceState(null, "", "/#/compliance");
    renderShell();
    expect(await screen.findByText("The Compliance app")).toBeTruthy();
  } finally { hubFixture.current = bothRunning(); }
});

it("with a role on an app, screens that really fail to load still say so", async () => {
  grantsFixture.current = [{ app: "compliance", role: "viewer", scope: {} }];
  hubFixture.current = everyApp();
  complianceBroken.current = true;
  const quiet = vi.spyOn(console, "error").mockImplementation(() => {});
  try {
    history.replaceState(null, "", "/#/compliance");
    renderShell();
    expect(await screen.findByRole("heading", { name: "Compliance's screens did not load" })).toBeTruthy();
    expect(screen.queryByText(/^No access/)).toBeNull();
  } finally { complianceBroken.current = false; quiet.mockRestore(); hubFixture.current = bothRunning(); }
});

it("the rail can show app names, and remembers it", () => {
  localStorage.removeItem("omnikrux.rail.names");
  render(<Rail app="kubernetes" apps={bothRunning().apps} onSelect={() => {}} />, { wrapper: RailClient });
  const nav = screen.getByRole("navigation", { name: "Apps" });
  expect(nav.getAttribute("data-names")).toBeNull();
  fireEvent.click(screen.getByRole("button", { name: "Show app names" }));
  expect(nav.getAttribute("data-names")).toBe("true");
  expect(screen.getByRole("button", { name: "Hide app names" }).getAttribute("aria-expanded")).toBe("true");
  expect(localStorage.getItem("omnikrux.rail.names")).toBe("1");
  localStorage.removeItem("omnikrux.rail.names");
});
it("on a phone the bar holds Today, Alerts, Mail and More, and More lists the other apps", async () => {
  const query = { matches: true, addEventListener() {}, removeEventListener() {} };
  vi.stubGlobal("matchMedia", () => query);
  const picked: string[] = [];
  render(<Rail app="kubernetes" apps={[...bothRunning().apps, hubApp("calendar"), hubApp("calendar", { id: "email", title: "Email" } as never)]} onSelect={(a) => picked.push(a)} />, { wrapper: RailClient });
  const nav = await screen.findByRole("navigation", { name: "Apps" });
  await screen.findByRole("button", { name: "More" });
  expect(Array.from(nav.querySelectorAll("button")).map((b) => b.textContent)).toEqual(["Today", "Alerts", "On call", "Mail", "More"]);
  fireEvent.click(screen.getByRole("button", { name: "More" }));
  fireEvent.click(within(await screen.findByRole("group", { name: "More apps" })).getByRole("button", { name: "Kubernetes" }));
  expect(picked).toEqual(["kubernetes"]);
  expect(screen.queryByRole("group", { name: "More apps" })).toBeNull();
});
it("a typed address of an app that is not installed says so, with a way on for an administrator", async () => {
  stubClusters([]);
  grantsFixture.current = [{ app: "omnikrux", role: "admin", scope: {} }];
  location.hash = "#/email";
  renderShell();
  expect(await screen.findByRole("heading", { name: "Email is not installed" })).toBeTruthy();
  expect(screen.getByRole("link", { name: "Open Apps and versions" }).getAttribute("href")).toBe("#/settings/apps");
  expect(screen.getByText("Install it from Apps and versions.")).toBeTruthy();
  // The page and the tab say Email; no other app stays current behind it.
  await waitFor(() => expect(document.title).toBe("Email · OmniKrux"));
  expect(document.querySelector('[aria-current="page"]')).toBeNull();
  location.hash = "";
});
it("a typed address of a missing app tells a person who is not an administrator to ask", async () => {
  stubClusters([]);
  grantsFixture.current = [{ app: "monitoring", role: "viewer", scope: {} }];
  location.hash = "#/email";
  renderShell();
  expect(await screen.findByText("Ask an administrator to install it.")).toBeTruthy();
  expect(screen.queryByRole("link", { name: "Open Apps and versions" })).toBeNull();
  location.hash = "";
});
it("a typed address of a missing Kubernetes keeps its history arrows and Kubernetes buttons off the page", async () => {
  stubClusters([]);
  grantsFixture.current = [{ app: "omnikrux", role: "admin", scope: {} }];
  hubFixture.current = { ...bothRunning(), apps: [hubApp("calendar")] } as HubApps;
  location.hash = "#/kubernetes";
  try {
    renderShell();
    expect(await screen.findByRole("heading", { name: "Kubernetes is not installed" })).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Back" })).toBeNull();
  } finally { hubFixture.current = bothRunning(); location.hash = ""; }
});
it("a person without a role on an app does not see it in the rail", async () => {
  stubClusters([]);
  const plain = fetch as unknown as (u: string) => Promise<Response>;
  vi.stubGlobal("fetch", vi.fn((u: string) => String(u).startsWith("/api/hub/me")
    ? Promise.resolve(new Response(JSON.stringify({ setup: "done", user: { id: "u1", kind: "user", name: "Ana", email: null, method: "sso", actor: "Ana" }, grants: [{ app: "monitoring", role: "viewer", scope: null }], sso: { configured: false } }), { status: 200, headers: { "content-type": "application/json" } }))
    : plain(u)));
  renderShell();
  expect(await screen.findByRole("button", { name: "Monitoring" })).toBeTruthy();
  await waitFor(() => expect(screen.queryByRole("button", { name: "Kubernetes" })).toBeNull());
});
it("asks for no kinds when Kubernetes is not installed", async () => {
  hubFixture.current = { ...bothRunning(), apps: [hubApp("monitoring")] };
  stubClusters([]);
  try {
    renderShell();
    await screen.findByRole("button", { name: "Monitoring" });
    expect((fetch as unknown as { mock: { calls: [string][] } }).mock.calls.some(([u]) => String(u).startsWith("/api/kinds"))).toBe(false);
  } finally { hubFixture.current = bothRunning(); }
});

// X190: an install with only some apps opens on one that works; the shell's own address is not one the person asked for.
// The list arrives after the first paint, as it does in a browser.
function renderLateList(apps: HubApp[]) {
  hubFixture.current = undefined;
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const page = () => <QueryClientProvider client={client}><Shell/></QueryClientProvider>;
  const view = render(page());
  expect(screen.queryByRole("heading", { name: /is not installed/ })).toBeNull();
  hubFixture.current = { ...bothRunning(), apps };
  view.rerender(page());
}
const firstPage = async (apps: HubApp[], grants: Grant[], title: string) => {
  stubClusters([]);
  // The role the shell sorts by comes from /api/hub/me.
  const plain = fetch as unknown as (u: string) => Promise<Response>;
  vi.stubGlobal("fetch", vi.fn((u: string) => String(u).startsWith("/api/hub/me")
    ? Promise.resolve(new Response(JSON.stringify({ setup: "done", user: { id: "u1", kind: "user", name: "Ana", email: null, method: "sso", actor: "Ana" }, grants, sso: { configured: false } }), { status: 200, headers: { "content-type": "application/json" } }))
    : plain(u)));
  grantsFixture.current = grants;
  renderLateList(apps);
  await waitFor(() => expect(document.title).toBe(title));
  expect(screen.queryByRole("heading", { name: /is not installed/ })).toBeNull();
};
const only = (app: string): Grant => ({ app, role: "admin", scope: {} });
const named = (id: string, title: string) => hubApp(id, { title });
afterEach(() => { hubFixture.current = bothRunning(); });
it.each([["monitoring", "Monitoring"], ["email", "Email"], ["calendar", "Calendar"], ["infra", "Cloud"], ["compliance", "Compliance"], ["secops", "Security"]])(
  "a new browser with only %s opens on it", async (id, title) => {
    await firstPage([named(id, title)], [only(id)], `${title} · OmniKrux`);
  });
it("a new browser with only the hub opens on Today", async () => {
  await firstPage([], [only("omnikrux")], "Today · OmniKrux");
});
it("a new browser with Kubernetes installed opens on Kubernetes, whatever else is there", async () => {
  await firstPage([named("email", "Email"), named("kubernetes", "Kubernetes")], [only("kubernetes"), only("email")], "Kubernetes · OmniKrux");
});
it("a person with a role on the second app only opens on that one", async () => {
  await firstPage([named("monitoring", "Monitoring"), named("email", "Email")], [only("email")], "Email · OmniKrux");
});
it("a reload on an address the shell wrote for an app that is gone falls back quietly", async () => {
  const seeded = defaultWorkspace();
  localStorage.setItem("omnikrux.workspace", JSON.stringify({ ...seeded, app: "monitoring" }));
  history.replaceState({ omnikrux: 3, app: "monitoring" }, "", `#/monitoring/${seeded.monitoring.active}`);
  await firstPage([named("email", "Email")], [only("email")], "Email · OmniKrux");
});
it("a reload of a typed address of a missing app still says so", async () => {
  stubClusters([]);
  const apps = [named("calendar", "Calendar")];
  location.hash = "#/email";
  renderLateList(apps);
  expect(await screen.findByRole("heading", { name: "Email is not installed" })).toBeTruthy();
  cleanup();
  renderLateList(apps);
  expect(await screen.findByRole("heading", { name: "Email is not installed" })).toBeTruthy();
});
it("the address follows the app the shell fell back to", async () => {
  await firstPage([named("email", "Email")], [only("email")], "Email · OmniKrux");
  await waitFor(() => expect(location.hash).toBe("#/email"));
});
it("an address of the saved, missing app typed into an open tab says so at once", async () => {
  await firstPage([named("email", "Email")], [only("email")], "Email · OmniKrux");
  location.hash = "#/kubernetes";
  expect(await screen.findByRole("heading", { name: "Kubernetes is not installed" })).toBeTruthy();
});
it("an old kind link without Kubernetes says it is not installed", async () => {
  location.hash = "#kind=pods";
  renderLateList([named("email", "Email")]);
  expect(await screen.findByRole("heading", { name: "Kubernetes is not installed" })).toBeTruthy();
});

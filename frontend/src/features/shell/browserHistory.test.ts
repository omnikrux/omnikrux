import { act, cleanup, renderHook } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { useWorkspace } from "./storage";
import { useMonitoringNav, usePaneNav, useTabNav, useWorkspaceNav } from "./browserHistory";
import { setMonitoringLeaveCheck } from "../../monitoring/shell/tabState";
import { kindView } from "./workspace";
afterEach(cleanup);

it("pushes browser history while tab back stays inside the page", () => {
  const { result } = renderHook(() => { const {ws,dispatch}=useWorkspace(null); return useTabNav(ws,dispatch); });
  const length = history.length;
  act(() => result.current.navigate(v => kindView(v,"pods"), "push"));
  expect(history.length).toBe(length+1);
  expect(result.current.canBack).toBe(true);
  act(() => result.current.back());
  expect(result.current.view.page).toBe("home");
  expect(result.current.canForward).toBe(true);
});

it("keeps a restored entry number and follows browser directions", () => {
 history.replaceState({omnikrux:5}, "", "/");
 const {result} = renderHook(()=>{const {ws,dispatch}=useWorkspace(null);return useTabNav(ws,dispatch);});
 act(()=>result.current.navigate(v=>kindView(v,"pods"),"push"));
 expect(history.state.omnikrux).toBe(6);
 act(()=>window.dispatchEvent(new PopStateEvent("popstate",{state:{omnikrux:5}})));
 expect(result.current.view.page).toBe("home");
 act(()=>window.dispatchEvent(new PopStateEvent("popstate",{state:{omnikrux:6}})));
 expect(result.current.view.page).toBe("kind");
});

it("back changes the tab without calling browser history back", () => {
 const back = vi.spyOn(history,"back");
 const {result} = renderHook(()=>{const {ws,dispatch}=useWorkspace(null);return useTabNav(ws,dispatch);});
 expect(result.current.canBack).toBe(false);
 act(()=>result.current.navigate(v=>kindView(v,"pods"),"push"));
 act(()=>result.current.back());
 expect(back).not.toHaveBeenCalled();
 expect(result.current.view.page).toBe("home");
 back.mockRestore();
});

it("does not push entries for unchanged views, including same-tick functional updates", () => {
 const {result}=renderHook(()=>{const {ws,dispatch}=useWorkspace(null);return useTabNav(ws,dispatch);});
 const start=history.length;
 act(()=>{
   result.current.navigate(v=>kindView(v,"pods"),"push");
   result.current.navigate(v=>kindView(v,"pods"),"push");
 });
 expect(history.length).toBe(start+1);
 act(()=>result.current.navigate(v=>v,"push"));
 expect(history.length).toBe(start+1);
 act(()=>result.current.back());
 expect(result.current.view.page).toBe("home");
});

it("keeps a calendar or email deep link when it switches the app, on load and on a link click", () => {
 history.replaceState(null,"","#/calendar/task/5");
 const {result}=renderHook(()=>{const {ws,dispatch}=useWorkspace(null);return {ws,nav:useTabNav(ws,dispatch)};});
 expect(result.current.ws.app).toBe("calendar");
 expect(location.hash).toBe("#/calendar/task/5");
 act(()=>{ history.replaceState(null,"","#/settings");window.dispatchEvent(new PopStateEvent("popstate",{state:null})); });
 expect(result.current.ws.app).toBe("settings");
 act(()=>{ history.replaceState(null,"","#/email/scheduled");window.dispatchEvent(new PopStateEvent("popstate",{state:null})); });
 expect(result.current.ws.app).toBe("email");
 expect(location.hash).toBe("#/email/scheduled");
 act(()=>{ history.replaceState(null,"","#/calendar/task/7");window.dispatchEvent(new PopStateEvent("popstate",{state:null})); });
 expect(result.current.ws.app).toBe("calendar");
 expect(location.hash).toBe("#/calendar/task/7");
});

it("applies an unnumbered browser link and numbers the entry", () => {
 const {result}=renderHook(()=>{const {ws,dispatch}=useWorkspace(null);return {ws,nav:useTabNav(ws,dispatch)};});
 act(()=>{ history.replaceState(null,"","#/settings");window.dispatchEvent(new PopStateEvent("popstate",{state:null})); });
 expect(result.current.ws.app).toBe("settings");
 expect(history.state.omnikrux).toBe(1);
 expect(location.hash).toBe("#/settings");
});

it("uses the entry direction on the active tab even when it belongs to another tab", () => {
 const {result}=renderHook(()=>{const {ws,dispatch}=useWorkspace(null);return {ws,dispatch,nav:useTabNav(ws,dispatch)};});
 act(()=>result.current.nav.navigate(v=>kindView(v,"pods"),"push"));
 act(()=>result.current.dispatch({type:"newTab"}));
 act(()=>result.current.nav.navigate(v=>kindView(v,"nodes"),"push"));
 act(()=>window.dispatchEvent(new PopStateEvent("popstate",{state:{omnikrux:1}})));
 expect(result.current.nav.view.page).toBe("home");
 act(()=>window.dispatchEvent(new PopStateEvent("popstate",{state:{omnikrux:2}})));
 expect(result.current.nav.view.page).toBe("kind");
 if(result.current.nav.view.page === "kind") expect(result.current.nav.view.kind).toBe("nodes");
});

it("browser back after selecting the current view returns one real step", () => {
 const {result}=renderHook(()=>{const {ws,dispatch}=useWorkspace(null);return useTabNav(ws,dispatch);});
 act(()=>result.current.navigate(v=>kindView(v,"pods"),"push"));
 act(()=>result.current.navigate(v=>kindView(v,"nodes"),"push"));
 const length=history.length;
 act(()=>result.current.navigate(v=>kindView(v,"nodes"),"push"));
 expect(history.length).toBe(length);
 act(()=>window.dispatchEvent(new PopStateEvent("popstate",{state:{omnikrux:1}})));
 expect(result.current.view.page).toBe("kind");
 if(result.current.view.page === "kind") expect(result.current.view.kind).toBe("pods");
});

it.each(["audit", "settings"] as const)("numbered history leaves hidden Kubernetes unchanged in %s", (app)=>{
 const {result}=renderHook(()=>{const {ws,dispatch}=useWorkspace(null);return {ws,dispatch,nav:useTabNav(ws,dispatch)};});
 act(()=>result.current.nav.navigate(v=>kindView(v,"pods"),"push"));
 act(()=>result.current.nav.navigate(v=>kindView(v,"nodes"),"push"));
 act(()=>result.current.dispatch({type:"switchApp",app}));
 act(()=>window.dispatchEvent(new PopStateEvent("popstate",{state:{omnikrux:1}})));
 expect(result.current.ws.app).toBe(app);
 expect(result.current.nav.view).toMatchObject({page:"kind",kind:"nodes"});
 expect(history.state.omnikrux).toBe(1); expect(location.hash).toBe(`#/`+app);
 act(()=>window.dispatchEvent(new PopStateEvent("popstate",{state:{omnikrux:2}})));
 act(()=>result.current.dispatch({type:"switchApp",app:"kubernetes"}));
 expect(result.current.nav.view).toMatchObject({page:"kind",kind:"nodes"});
});

it("row moves and filter keystrokes never rewrite an unchanged browser entry", () => {
 const {result}=renderHook(()=>{const {ws,dispatch}=useWorkspace(null);return useTabNav(ws,dispatch);});
 act(()=>result.current.navigate(v=>kindView(v,"pods"),"push"));
 const replace=vi.spyOn(history,"replaceState");
 act(()=>{
   for (let i=0;i<500;i++) {
     result.current.navigate(v=>v.page==="kind" ? {...v,selected:{clusterId:"c",uid:`u-${i}`}} : v,"replace");
   }
 });
 expect(replace).not.toHaveBeenCalled();
 replace.mockRestore();
});

it("a browser that throttles history writes keeps in-app history working", () => {
 const {result}=renderHook(()=>{const {ws,dispatch}=useWorkspace(null);return useTabNav(ws,dispatch);});
 const push=vi.spyOn(history,"pushState").mockImplementation(()=>{ throw new DOMException("throttled","SecurityError"); });
 expect(()=>act(()=>result.current.navigate(v=>kindView(v,"pods"),"push"))).not.toThrow();
 expect(result.current.view.page).toBe("kind");
 expect(result.current.canBack).toBe(true);
 push.mockRestore();
});

it("a dashboard pushed to another time range is a new step, Back returns", () => {
  const { result } = renderHook(() => {
    const { ws, dispatch } = useWorkspace(null); const history = useWorkspaceNav(ws, dispatch);
    return { ws, dispatch, nav: useMonitoringNav(history, ws.monitoring.tabs.find((t) => t.id === ws.monitoring.active)!) };
  });
  act(() => result.current.dispatch({ type: "switchApp", app: "monitoring" }));
  act(() => result.current.nav.navigate({ page: "dashboard", id: "d1", time: { from: "now-6h", to: "now" } }, "push"));
  act(() => result.current.nav.navigate((v) => (v.page === "dashboard" ? { ...v, time: { from: "2026-12-23T10:00:00Z", to: "2026-12-23T11:00:00Z" } } : v), "push"));
  expect(result.current.nav.view).toMatchObject({ time: { from: "2026-12-23T10:00:00Z" } });
  act(() => result.current.nav.back());
  expect(result.current.nav.view).toMatchObject({ time: { from: "now-6h" } });
});

it("Monitoring tabs push their own entries and follow browser directions only while shown", () => {
 const {result}=renderHook(()=>{
   const {ws,dispatch}=useWorkspace(null); const history=useWorkspaceNav(ws,dispatch);
   const tab=ws.monitoring.tabs.find(t=>t.id===ws.monitoring.active)!;
   return {ws,dispatch,kube:usePaneNav(history,ws.kubernetes.tabs.find(t=>t.id===ws.kubernetes.active)!),nav:useMonitoringNav(history,tab)};
 });
 const id=result.current.ws.monitoring.active;
 act(()=>result.current.kube.navigate(v=>kindView(v,"pods"),"push"));
 act(()=>result.current.dispatch({type:"switchApp",app:"monitoring"}));
 expect(location.hash).toBe(`#/monitoring/${id}`);
 const start=history.length;
 act(()=>{
   result.current.nav.navigate({page:"project",id:"p1"},"push");
   result.current.nav.navigate(v=>v.page==="project" ? {page:"group",id:"g1"} : v,"push");
 });
 expect(history.length).toBe(start+2);
 expect(result.current.nav.view).toEqual({page:"group",id:"g1"});
 act(()=>window.dispatchEvent(new PopStateEvent("popstate",{state:{omnikrux:history.state.omnikrux-1}})));
 expect(result.current.nav.view).toEqual({page:"project",id:"p1"});
 expect(result.current.kube.view.page).toBe("kind");
 act(()=>result.current.nav.back());
 expect(result.current.nav.view).toEqual({page:"home"});
 expect(result.current.nav.canForward).toBe(true);
});

it("a firing alert's link opens that rule in Alerts on the active Monitoring tab", () => {
 history.replaceState(null,"","#/monitoring");
 const {result}=renderHook(()=>{const {ws,dispatch}=useWorkspace(null);return {ws,nav:useTabNav(ws,dispatch)};});
 act(()=>{ history.replaceState(null,"","#/monitoring/alerts/r%201");window.dispatchEvent(new PopStateEvent("popstate",{state:null})); });
 const tab=result.current.ws.monitoring.tabs.find(t=>t.id===result.current.ws.monitoring.active)!;
 expect(result.current.ws.app).toBe("monitoring");
 expect(tab.view).toEqual({page:"alerts",tab:"rules",rule:"r 1"});
});

it("an address that says what Explore already shows keeps the view with its Logs box text", () => {
  history.replaceState(null, "", "#/monitoring");
  const { result } = renderHook(() => { const { ws, dispatch } = useWorkspace(null); return { ws, nav: useTabNav(ws, dispatch), dispatch }; });
  const id = result.current.ws.monitoring.active;
  const open = { page: "explore", project: "p1", expr: "up", logs: "{a=\"b\"}", time: { from: "now-1h", to: "now" } } as const;
  act(() => result.current.dispatch({ type: "monitoring", action: { type: "navigate", id, view: open, mode: "replace" } }));
  act(() => { history.replaceState(null, "", "#/monitoring/explore?expr=up&project=p1&from=now-1h&to=now"); window.dispatchEvent(new PopStateEvent("popstate", { state: null })); });
  const tab = result.current.ws.monitoring.tabs.find((t) => t.id === result.current.ws.monitoring.active)!;
  expect(tab.view).toEqual({ ...open, linked: true });
});

it("pushes an entry when the app changes, and Back and Forward move between apps", () => {
  history.replaceState(null, "", "#/kubernetes");
  const { result } = renderHook(() => { const {ws,dispatch}=useWorkspace(null); useWorkspaceNav(ws,dispatch); return {ws,dispatch}; });
  const length = history.length;
  act(() => result.current.dispatch({ type: "switchApp", app: "monitoring" }));
  expect(history.length).toBe(length + 1);
  expect(location.hash).toMatch(/^#\/monitoring/);
  act(() => result.current.dispatch({ type: "switchApp", app: "email" }));
  expect(history.length).toBe(length + 2);
  expect(location.hash).toBe("#/email");
  // Back lands on the monitoring entry: the app follows it and no new entry is written.
  act(() => { window.dispatchEvent(new PopStateEvent("popstate", { state: { omnikrux: history.state.omnikrux - 1, app: "monitoring" } })); });
  expect(result.current.ws.app).toBe("monitoring");
  expect(history.length).toBe(length + 2);
});

const dashboardTabs = (ws: { monitoring: { tabs: { view: { page: string; id?: string } }[] } }) => ws.monitoring.tabs.filter((t) => t.view.page === "dashboard");

it("an open dashboard's address carries its range, refresh and variables: opening pushes, changing replaces", () => {
 history.replaceState(null,"","#/monitoring");
 const {result}=renderHook(()=>{const {ws,dispatch}=useWorkspace(null);const h=useWorkspaceNav(ws,dispatch);return {ws,nav:useMonitoringNav(h,ws.monitoring.tabs.find(t=>t.id===ws.monitoring.active)!)};});
 const start=history.length;
 act(()=>result.current.nav.navigate({page:"dashboard",id:"d1"},"push"));
 expect(location.hash).toBe("#/monitoring/dashboard/d1");
 expect(history.length).toBe(start+1);
 act(()=>result.current.nav.navigate(v=>v.page==="dashboard"?{...v,time:{from:"now-6h",to:"now"},refresh:"30s",vars:{env:["prod"]}}:v,"replace"));
 expect(location.hash).toBe("#/monitoring/dashboard/d1?from=now-6h&to=now&refresh=30s&var-env=prod");
 expect(history.length).toBe(start+1);
 act(()=>result.current.nav.back());
 expect(location.hash).toBe(`#/monitoring/${result.current.ws.monitoring.active}`);
});

it("a dashboard link opens one tab, replaces an open tab's view with the link's and ignores bad values", () => {
 history.replaceState(null,"","#/monitoring");
 const {result}=renderHook(()=>{const {ws,dispatch}=useWorkspace(null);const h=useWorkspaceNav(ws,dispatch);return {ws,h};});
 act(()=>{ history.replaceState(null,"","#/monitoring/dashboard/d1?from=now-6h&to=now&refresh=30s&var-env=prod");window.dispatchEvent(new PopStateEvent("popstate",{state:null})); });
 expect(dashboardTabs(result.current.ws)).toHaveLength(1);
 const open=()=>result.current.ws.monitoring.tabs.find(t=>t.id===result.current.ws.monitoring.active)!;
 expect(open().view).toEqual({page:"dashboard",id:"d1",time:{from:"now-6h",to:"now"},refresh:"30s",vars:{env:["prod"]}});
 expect(location.hash).toBe("#/monitoring/dashboard/d1?from=now-6h&to=now&refresh=30s&var-env=prod");
 // The same dashboard again, with a bad range and another variable: the tab is reused and shows the link's view only.
 act(()=>{ history.replaceState(null,"","#/monitoring/dashboard/d1?from=garbage&to=now&var-zone=a");window.dispatchEvent(new PopStateEvent("popstate",{state:null})); });
 expect(dashboardTabs(result.current.ws)).toHaveLength(1);
 expect(open().view).toEqual({page:"dashboard",id:"d1",vars:{zone:["a"]}});
 expect(location.hash).toBe("#/monitoring/dashboard/d1?var-zone=a");
 // A link without parameters resets the tab to the saved dashboard.
 act(()=>{ history.replaceState(null,"","#/monitoring/dashboard/d1");window.dispatchEvent(new PopStateEvent("popstate",{state:null})); });
 expect(dashboardTabs(result.current.ws)).toHaveLength(1);
 expect(open().view).toEqual({page:"dashboard",id:"d1"});
 expect(location.hash).toBe("#/monitoring/dashboard/d1");
});

it("a link to one object opens its kind on that cluster, filtered to it and opened by uid", () => {
  history.replaceState(null, "", "#kind=rolebindings.rbac.authorization.k8s.io?cluster=c1&namespace=dev&name=devs&uid=b1");
  const { result } = renderHook(() => { const {ws,dispatch}=useWorkspace(null); useWorkspaceNav(ws,dispatch); return ws; });
  const view = result.current.kubernetes.tabs.find(t => t.id === result.current.kubernetes.active)!.view;
  expect(view).toMatchObject({ page: "kind", kind: "rolebindings.rbac.authorization.k8s.io", clusters: ["c1"],
    filters: { namespace: "dev", text: "devs" }, selected: { clusterId: "c1", uid: "b1" }, open: true });
});

it("a second rule link changes the rule on an open Alerts page, and a page address opens the page (M20 R8, R30)", () => {
 history.replaceState(null,"","#/monitoring");
 const {result}=renderHook(()=>{const {ws,dispatch}=useWorkspace(null);return {ws,nav:useTabNav(ws,dispatch)};});
 const go=(hash:string)=>act(()=>{ history.replaceState(null,"",hash);window.dispatchEvent(new PopStateEvent("popstate",{state:null})); });
 const view=()=>result.current.ws.monitoring.tabs.find(t=>t.id===result.current.ws.monitoring.active)!.view;
 go("#/monitoring/alerts/one");
 go("#/monitoring/alerts/two");
 expect(view()).toEqual({page:"alerts",tab:"rules",rule:"two"});
 go("#/monitoring/sources");
 expect(view()).toEqual({page:"sources"});
});

it("a link does not leave a half-written form: it is asked about first (M20)", () => {
 history.replaceState(null,"","#/monitoring");
 const {result}=renderHook(()=>{const {ws,dispatch}=useWorkspace(null);return {ws,nav:useTabNav(ws,dispatch)};});
 const before=result.current.ws.monitoring.tabs;
 setMonitoringLeaveCheck(()=>true);
 act(()=>{ history.replaceState(null,"","#/monitoring/sources");window.dispatchEvent(new PopStateEvent("popstate",{state:null})); });
 setMonitoringLeaveCheck(null);
 expect(result.current.ws.monitoring.tabs).toEqual(before);
});

it("#/monitoring/incidents pushes from a dashboard, so Back returns to it, and replaces when Alerts is already shown", () => {
 history.replaceState(null,"","#/monitoring");
 const {result}=renderHook(()=>{const {ws,dispatch}=useWorkspace(null);return {ws,nav:useTabNav(ws,dispatch)};});
 const go=(hash:string)=>act(()=>{ history.replaceState(null,"",hash);window.dispatchEvent(new PopStateEvent("popstate",{state:null})); });
 const tab=()=>result.current.ws.monitoring.tabs.find(t=>t.id===result.current.ws.monitoring.active)!;
 go("#/monitoring/dashboard/d1");
 expect(tab().view.page).toBe("dashboard");
 go("#/monitoring/incidents");
 expect(tab().view).toEqual({page:"alerts",tab:"incidents"});
 // The dashboard is one step back in the tab, so Back returns to it.
 expect(tab().back[tab().back.length-1]).toMatchObject({page:"dashboard",id:"d1"});
 // Already on Alerts: the same address replaces and adds no step.
 const steps=tab().back.length;
 go("#/monitoring/incidents");
 expect(tab().back.length).toBe(steps);
});

it("opens the audit log with the filters of its address and keeps the address in step", () => {
  history.replaceState(null, "", "#/audit?who=local&from=2026-11-07");
  const {result} = renderHook(() => { const {ws,dispatch} = useWorkspace(null); return {ws, dispatch, nav: useTabNav(ws,dispatch)}; });
  expect(result.current.ws.audit.filters).toMatchObject({ who: "local", from: "2026-11-07", to: "" });
  expect(location.hash).toBe("#/audit?who=local&from=2026-11-07");
  act(() => result.current.dispatch({ type: "auditFilters", filters: { ...result.current.ws.audit.filters, who: "" } }));
  expect(location.hash).toBe("#/audit?from=2026-11-07");
});

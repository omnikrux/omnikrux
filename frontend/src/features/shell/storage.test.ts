import { act, renderHook } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { NO_FILTER } from "../territories/model";
import { defaultWorkspace } from "./workspace";
import { parseWorkspace, serializeWorkspace, useWorkspace } from "./storage";

const kind = {page:"kind",kind:"pods",clusters:["c"],filters:{...NO_FILTER,columns:[{key:"node",op:"oneOf",values:["n"]}]},selected:{clusterId:"c",uid:"u"},open:true};
const raw = (tabs: unknown[]) => JSON.stringify({version:1,app:"kubernetes",kubernetes:{tabs,active:"a",closed:[]},audit:{filters:{cluster:"",action:"",text:""}}});
const tab = (view: unknown) => ({id:"a",view,back:[],forward:[],scrollTop:4});
afterEach(() => { vi.useRealTimers(); });
describe("workspace storage", () => {
  it("keeps Calendar as the last app", () => {
    const ws = {...defaultWorkspace(), app:"calendar" as const};
    expect(parseWorkspace(serializeWorkspace(ws)).workspace.app).toBe("calendar");
  });
  it("round trips all fields and UI-created filters", () => {
    const ws = defaultWorkspace(); ws.kubernetes.tabs[0] = {...ws.kubernetes.tabs[0], view:kind as typeof ws.kubernetes.tabs[0]["view"]};
    expect(parseWorkspace(serializeWorkspace(ws)).workspace).toEqual(ws);
  });
  it("saves tab data and restores a split workspace in single-view mode", () => {
    const ws = defaultWorkspace();
    const first = ws.kubernetes.active;
    ws.kubernetes.tabs.push({ ...ws.kubernetes.tabs[0], id: "second", scrollTop: 123 });
    ws.kubernetes.active = "second";
    ws.split = [first, "second"];
    const restored = parseWorkspace(serializeWorkspace(ws)).workspace;
    expect(restored.split).toBeUndefined();
    expect(restored.kubernetes).toEqual(ws.kubernetes);
  });
  it("reports corrupt and future storage", () => {
    expect(parseWorkspace("{").problem).toEqual({text:"they aren't valid JSON",reset:true});
    expect(parseWorkspace('{"version":2}').problem).toEqual({text:"they're from another version of OmniKrux",reset:true});
  });
  it("drops invalid tabs, duplicate IDs and history while preserving valid filters", () => {
    const result = parseWorkspace(raw([{...tab(kind),back:[kind,{...kind,kind:"bad key"}],forward:[{...kind,filters:{...kind.filters,text:"x".repeat(501)}}]},tab(kind),tab({...kind,kind:"bad key"})]));
    expect(result.workspace.kubernetes.tabs).toHaveLength(1);
    expect(result.workspace.kubernetes.tabs[0].back).toHaveLength(1);
    expect(result.workspace.kubernetes.tabs[0].forward).toHaveLength(0);
    expect(result.problem).toEqual({text:"2 saved tabs couldn't be read and were left out",reset:false});
  });
  it("drops malformed column filters and sort without dropping the tab", () => {
    const result = parseWorkspace(raw([tab({...kind,filters:{...kind.filters,columns:[kind.filters.columns[0],{key:"x",op:"bad"}],sort:{key:"x",dir:"wrong"}}})]));
    const v = result.workspace.kubernetes.tabs[0].view;
    expect(v.page === "kind" && v.filters.columns).toEqual(kind.filters.columns);
    expect(v.page === "kind" && v.filters.sort).toBeNull();
  });
  it("saves debounced, flushes on pagehide and unmount, and reports quota", () => {
    vi.useFakeTimers(); const storage = {getItem:()=>null,setItem:vi.fn(),removeItem:()=>{},clear:()=>{},key:()=>null,length:0} satisfies Storage;
    const hook = renderHook(()=>useWorkspace(storage));
    act(()=>{hook.result.current.dispatch({type:"newTab"}); hook.result.current.dispatch({type:"newTab"});});
    expect(storage.setItem).not.toHaveBeenCalled();
    act(()=>vi.advanceTimersByTime(300)); expect(storage.setItem).toHaveBeenCalledTimes(1);
    act(()=>hook.result.current.dispatch({type:"newTab"})); act(()=>window.dispatchEvent(new Event("pagehide")));
    expect(storage.setItem).toHaveBeenCalledTimes(2);
    act(()=>hook.result.current.dispatch({type:"newTab"})); hook.unmount(); expect(storage.setItem).toHaveBeenCalledTimes(3);
    const full = {...storage,setItem:()=>{throw new DOMException("full","QuotaExceededError");}};
    const second = renderHook(()=>useWorkspace(full)); act(()=>second.result.current.dispatch({type:"newTab"})); act(()=>vi.advanceTimersByTime(300));
    expect(second.result.current.saveProblem).toBe("storage is full"); second.unmount();
  });
  it("keeps independent state with last save winning", () => {
    vi.useFakeTimers(); const storage = window.localStorage; storage.clear();
    const a = renderHook(()=>useWorkspace(storage)); const b = renderHook(()=>useWorkspace(storage));
    act(()=>a.result.current.dispatch({type:"newTab"})); act(()=>vi.advanceTimersByTime(300));
    act(()=>b.result.current.dispatch({type:"switchApp",app:"audit"})); act(()=>vi.advanceTimersByTime(300));
    expect(a.result.current.ws.kubernetes.tabs).toHaveLength(2);
    expect(parseWorkspace(storage.getItem("omnikrux.workspace")).workspace.app).toBe("audit");
    a.unmount(); b.unmount();
  });
});

describe("storage boundaries", () => {
  it("does not serialize unexpected secret fields", () => {
    const ws = defaultWorkspace();
    ws.kubernetes.tabs[0].view = Object.assign({}, ws.kubernetes.tabs[0].view, {secretValue:"sensitive"});
    expect(serializeWorkspace(ws)).not.toContain("sensitive");
  });
  it("continues in memory when storage access is blocked", () => {
    const blocked = {getItem:()=>{throw new DOMException("denied","SecurityError");},setItem:()=>{},removeItem:()=>{},clear:()=>{},key:()=>null,length:0} satisfies Storage;
    const hook = renderHook(()=>useWorkspace(blocked));
    expect(hook.result.current.loadProblem).toContain("this browser blocks site storage");
    act(()=>hook.result.current.dispatch({type:"newTab"}));
    expect(hook.result.current.ws.kubernetes.tabs).toHaveLength(2);
    act(()=>hook.result.current.dismissLoadProblem());
    expect(hook.result.current.loadProblem).toBeNull();
    hook.unmount();
  });
});

it("reports blocked saves after a getItem failure and a throwing localStorage getter", () => {
  vi.useFakeTimers();
  const blocked = {getItem:()=>{throw new DOMException("denied","SecurityError");},setItem:()=>{},removeItem:()=>{},clear:()=>{},key:()=>null,length:0} satisfies Storage;
  const first=renderHook(()=>useWorkspace(blocked));
  act(()=>first.result.current.dispatch({type:"newTab"})); act(()=>vi.advanceTimersByTime(300));
  expect(first.result.current.saveProblem).toBe("this browser blocks site storage");
  first.unmount();
  const getter=vi.spyOn(window,"localStorage","get").mockImplementation(()=>{throw new Error("getter unavailable");});
  try {
    const second=renderHook(()=>useWorkspace());
    expect(second.result.current.loadProblem).toContain("this browser blocks site storage");
    act(()=>second.result.current.dispatch({type:"newTab"})); act(()=>vi.advanceTimersByTime(300));
    expect(second.result.current.saveProblem).toBe("this browser blocks site storage");
    second.unmount();
  } finally { getter.mockRestore(); }
});

it("validates closed tabs, caps them, and falls back to the first active tab", () => {
  const closed=Array.from({length:12},(_,i)=>({tab:{...tab(kind),id:`closed${i}`},closedAt:i}));
  const input=JSON.parse(raw([tab(kind)]));
  input.kubernetes.active="missing";
  input.kubernetes.closed=[{tab:tab(kind),closedAt:2},{tab:{...tab(kind),id:"bad"},closedAt:"bad"},...closed];
  const ws=parseWorkspace(JSON.stringify(input)).workspace;
  expect(ws.kubernetes.active).toBe("a");
  expect(ws.kubernetes.closed).toHaveLength(10);
  expect(ws.kubernetes.closed.map(c=>c.tab.id)).toEqual(Array.from({length:10},(_,i)=>`closed${i}`));
});
it("round trips tabs, histories, closed tabs and audit filters", () => {
  const ws=defaultWorkspace();
  const v=kind as typeof ws.kubernetes.tabs[0]["view"];
  ws.kubernetes.tabs[0]={id:"a",view:v,back:[{page:"home"}],forward:[v],scrollTop:17};
  ws.kubernetes.tabs.push({id:"b",view:{page:"home"},back:[v],forward:[],scrollTop:2});
  ws.kubernetes.active="b";
  ws.kubernetes.closed=[{tab:{id:"c",view:v,back:[{page:"home"}],forward:[],scrollTop:3},closedAt:123}];
  ws.audit.filters={cluster:"c",action:"scale",text:"needle",outcome:"failed",who:"local",from:"2026-11-07",to:"2026-11-08"}; ws.app="audit";
  expect(parseWorkspace(serializeWorkspace(ws)).workspace).toEqual(ws);
});
it("legacy and invalid Audit outcome values preserve other filters", () => {
  const otherFilters = { cluster: "c", action: "scale", text: "needle" };
  for (const outcome of [undefined, "succeeded", "Failed", null, 1]) {
    const input = JSON.parse(raw([tab(kind)]));
    input.app = "audit";
    input.audit.filters = { ...otherFilters, outcome };
    const { workspace, problem } = parseWorkspace(JSON.stringify(input));
    expect(problem).toBeNull();
    expect(workspace.app).toBe("audit");
    expect(workspace.audit.filters).toEqual({ ...otherFilters, outcome: "", who: "", from: "", to: "" });
    expect(parseWorkspace(serializeWorkspace(workspace)).workspace).toEqual(workspace);
  }
});
it("preserves UI pick values longer than the user-entered text limit", () => {
  const picked={...kind,filters:{...kind.filters,columns:[{key:"node",op:"oneOf",values:["x".repeat(501)]}]}};
  const restored=parseWorkspace(raw([tab(picked)])).workspace.kubernetes.tabs[0].view;
  expect(restored.page === "kind" && restored.filters.columns).toEqual(picked.filters.columns);
});

it.each([undefined, null, [], "bad", {}, {tabs:null}, {tabs:"bad"}])("reports malformed Kubernetes containers: %s", (kubernetes) => {
 const parsed=parseWorkspace(JSON.stringify({version:1,kubernetes,audit:{filters:{cluster:"east",action:"",text:""}}}));
 expect(parsed.problem?.reset).toBe(true);
 expect(parsed.workspace.kubernetes.tabs[0].view.page).toBe("home");
 expect(parsed.workspace.audit.filters.cluster).toBe("east");
});
it("missing storage is normal",()=>expect(parseWorkspace(null).problem).toBeNull());

it("old saved workspace loads without a notice", () => {
  const saved = JSON.parse(raw([tab(kind)]));
  expect(saved.monitoring).toBeUndefined();
  const { workspace, problem } = parseWorkspace(JSON.stringify(saved));
  expect(problem).toBeNull();
  expect(workspace.kubernetes.tabs.map((t) => t.id)).toEqual(["a"]);
  expect(workspace.monitoring.tabs).toHaveLength(1);
  expect(workspace.monitoring.tabs[0].view).toEqual({ page: "home" });
  expect(workspace.monitoring.active).toBe(workspace.monitoring.tabs[0].id);
});
it("monitoring tabs round-trip through storage", () => {
  const ws = defaultWorkspace();
  ws.app = "monitoring";
  ws.monitoring = {
    tabs: [
      { id: "m1", view: { page: "project", id: "p1" }, back: [{ page: "home" }], forward: [{ page: "sources" }], scrollTop: 9 },
      { id: "m2", view: { page: "setup", clusterId: "k1" }, back: [], forward: [], scrollTop: 0 },
    ],
    active: "m2",
    closed: [{ tab: { id: "m3", view: { page: "group", id: "g1" }, back: [], forward: [], scrollTop: 0 }, closedAt: 5 }],
  };
  expect(parseWorkspace(serializeWorkspace(ws)).workspace).toEqual(ws);
  const unreadable = JSON.parse(serializeWorkspace(ws));
  unreadable.monitoring.tabs.push({ id: "m4", view: { page: "nope", id: "d" }, back: [], forward: [], scrollTop: 0 });
  const parsed = parseWorkspace(JSON.stringify(unreadable));
  expect(parsed.problem).toEqual({ text: "1 saved tab couldn't be read and was left out", reset: false });
  expect(parsed.workspace.monitoring.tabs.map((t) => t.id)).toEqual(["m1", "m2"]);
});

describe("a workspace per browser tab", () => {
  const memory = (): Storage => { const m = new Map<string, string>(); return {getItem:(k)=>m.get(k) ?? null,setItem:(k,v)=>{m.set(k,v);},removeItem:(k)=>{m.delete(k);},clear:()=>m.clear(),key:()=>null,get length() { return m.size; }}; };
  it("each browser tab reloads its own tabs; a new one copies the browser tab used last", () => {
    vi.useFakeTimers();
    const shared = memory(); const tabA = memory(); const tabB = memory();
    const a = renderHook(()=>useWorkspace(tabA, shared)); const b = renderHook(()=>useWorkspace(tabB, shared));
    act(()=>a.result.current.dispatch({type:"newTab"})); act(()=>vi.advanceTimersByTime(300));
    act(()=>b.result.current.dispatch({type:"switchApp",app:"audit"})); act(()=>vi.advanceTimersByTime(300));
    a.unmount(); b.unmount();
    // Reloads: each browser tab reads its own copy, whatever the other saved after it.
    const a2 = renderHook(()=>useWorkspace(tabA, shared)); const b2 = renderHook(()=>useWorkspace(tabB, shared));
    expect(a2.result.current.ws.kubernetes.tabs).toHaveLength(2);
    expect(a2.result.current.ws.app).toBe("kubernetes");
    expect(b2.result.current.ws.app).toBe("audit");
    expect(b2.result.current.ws.kubernetes.tabs).toHaveLength(1);
    // A brand-new browser tab starts from the one saved last (B), then A comes to the front.
    const c = renderHook(()=>useWorkspace(memory(), shared));
    expect(c.result.current.ws.app).toBe("audit");
    c.unmount(); b2.unmount();
    // One window in the test: only A is left to hear the focus.
    act(()=>window.dispatchEvent(new Event("focus")));
    const fresh = renderHook(()=>useWorkspace(memory(), shared));
    expect([fresh.result.current.ws.app, fresh.result.current.ws.kubernetes.tabs.length]).toEqual(["kubernetes", 2]);
    fresh.unmount(); a2.unmount();
  });
  it("a browser tab in the background saves only its own copy", () => {
    vi.useFakeTimers();
    const shared = memory(); const own = memory();
    const hidden = vi.spyOn(document, "visibilityState", "get").mockReturnValue("hidden");
    try {
      const hook = renderHook(()=>useWorkspace(own, shared));
      act(()=>hook.result.current.dispatch({type:"switchApp",app:"audit"})); act(()=>vi.advanceTimersByTime(300));
      expect(parseWorkspace(own.getItem("omnikrux.workspace")).workspace.app).toBe("audit");
      expect(shared.getItem("omnikrux.workspace")).toBeNull();
      hook.unmount();
    } finally { hidden.mockRestore(); }
  });
  it("a workspace saved before the split is picked up once by the browser tab", () => {
    vi.useFakeTimers();
    const ws = defaultWorkspace(); ws.app = "monitoring";
    window.localStorage.setItem("omnikrux.workspace", JSON.stringify(ws));
    const hook = renderHook(()=>useWorkspace());
    expect(hook.result.current.ws.app).toBe("monitoring");
    act(()=>hook.result.current.dispatch({type:"switchApp",app:"audit"})); act(()=>vi.advanceTimersByTime(300));
    expect(parseWorkspace(window.sessionStorage.getItem("omnikrux.workspace")).workspace.app).toBe("audit");
    expect(parseWorkspace(window.localStorage.getItem("omnikrux.workspace")).workspace.app).toBe("audit");
    hook.unmount();
  });
});

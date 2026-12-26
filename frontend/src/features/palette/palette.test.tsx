// frontend/src/features/palette/palette.test.tsx — the palette inside the real console.
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import type { KindsResponse, Plan } from "../../api/types";
import { FakeWebSocket } from "../logs/fakeWebSocket";
import { Shell as Console } from "../../features/shell/Shell";
import { seedPodsWorkspace } from "../../test/seedWorkspace";
import { describeBody } from "../../test/describe";
import { KINDS, PODS, SECRETS } from "../../test/kinds";
import { CommandPalette } from "./CommandPalette";
import { loadWhen } from "./quickTask";
import { hubApp, hubFixture } from "../../test/hubApps";

vi.mock("./quickTask", async (orig) => { const m = await orig<typeof import("./quickTask")>(); return { ...m, loadWhen: vi.fn(m.loadWhen) }; });
vi.mock("@xterm/xterm", () => ({ Terminal: class {} }));
vi.mock("@xterm/addon-fit", () => ({ FitAddon: class {} }));
vi.mock("@xterm/xterm/css/xterm.css", () => ({}));

const cluster = { id: "c1", name: "kind-omnikrux-dev", context_name: "kind-omnikrux-dev", server: "https://127.0.0.1:6443", original_server: null, provider: "kind", region: null, environment: "development", state: "ready", message: null };
const pod = { uid: "p1", cluster_id: "c1", kind: "Pod", namespace: "demo", name: "crasher-1", created_at: null, labels: {}, columns: { status: "CrashLoopBackOff", status_class: "bad", node: "n1", resource_version: "7" } };
const VERBS = ["get", "list", "watch", "update", "patch", "delete"];
const SERVED: KindsResponse = { ...KINDS, kinds: KINDS.kinds.map((k) => (k.key === "pods" ? { ...PODS, verbs: VERBS, short_names: ["po"] } : k)) };

const plan: Plan = {
  plan_id: "p1", action: "delete", target: { cluster_id: "c1", kind_key: "pods", namespace: "demo", name: "crasher-1" }, kind: "Pod",
  cluster: { id: "c1", name: "kind-omnikrux-dev", provider: "kind", environment: "development" },
  title: "Delete Pod crasher-1", summary: ["Delete Pod demo/crasher-1."], warnings: [], blocked: [], diff: null,
  confirm_text: null, apply_label: "Delete", expires_at: "2026-11-08T10:05:00Z",
};

function json(body: unknown) {
  return Promise.resolve(new Response(JSON.stringify(body), { status: 200, headers: { "content-type": "application/json" } }));
}

let calls: { url: string; method: string }[] = [];

beforeEach(() => {
  seedPodsWorkspace();
  window.history.replaceState(null, "", "/");
  vi.spyOn(HTMLElement.prototype, "clientHeight", "get").mockReturnValue(600);
  vi.spyOn(HTMLElement.prototype, "clientWidth", "get").mockReturnValue(1200);
  vi.spyOn(HTMLElement.prototype, "offsetHeight", "get").mockReturnValue(600);
  vi.spyOn(HTMLElement.prototype, "offsetWidth", "get").mockReturnValue(1200);
  vi.spyOn(HTMLElement.prototype, "getBoundingClientRect").mockReturnValue(
    { x: 0, y: 0, top: 0, left: 0, right: 1200, bottom: 600, width: 1200, height: 600, toJSON: () => ({}) } as DOMRect);
  FakeWebSocket.instances = [];
  calls = [];
  kindsAnswer = () => json(SERVED);
  vi.stubGlobal("WebSocket", FakeWebSocket);
  vi.stubGlobal("fetch", vi.fn((url: string, init?: RequestInit) => {
    calls.push({ url, method: init?.method ?? "GET" });
    if (url.startsWith("/api/kinds")) return kindsAnswer();
    if (url === "/api/port-forwards") return json([]);
    if (url === "/api/actions/plan") return json(plan);
    if (url.startsWith("/api/clusters/c1/pods/")) return json(describeBody());
    return json([cluster]);
  }));
});
afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

let kindsAnswer: () => Promise<Response> = () => json(SERVED);

async function renderConsole({ waitForKinds = true } = {}) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <QueryClientProvider client={client}>
      <Console />
    </QueryClientProvider>,
  );
  await waitFor(() => expect(FakeWebSocket.instances.some((w) => w.params.get("kind") === "pods")).toBe(true));
  const pods = FakeWebSocket.instances.find((w) => w.params.get("kind") === "pods")!;
  act(() => {
    pods.emit({ type: "cluster_status", cluster_id: "c1", state: "ready", message: null });
    pods.emit({ type: "snapshot", cluster_id: "c1", part: 0, last: true, rows: [pod] });
  });
  await screen.findByText("crasher-1");
  // The kinds have loaded once the everyday tabs show.
  if (waitForKinds) await screen.findByRole("tab", { name: "Deployments" });
}

const palette = () => screen.queryByRole("dialog", { name: /^Commands|^Jump to a kind/ });
const input = () => within(palette()!).getByRole("combobox");
const label = (o: Element) => o.querySelector("[data-part=label]")?.textContent ?? null;
const options = () => within(palette()!).queryAllByRole("option").map(label);
const ctrlK = (target: Element = document.body) => fireEvent.keyDown(target, { key: "k", ctrlKey: true });

it.each(["all", "kinds"] as const)("the rendered %s palette keeps pins across repeated group headings", mode => {
  const flux={...KINDS.kinds.at(-1)!, key:"widgets.example.toolkit.fluxcd.io", kind:"Widget", plural_label:"widgets"};
  localStorage.setItem("omnikrux.pinnedKinds",JSON.stringify({version:1,kinds:["certificates.cert-manager.io","pods",flux.key,"services"]}));
  const onKind=vi.fn();
  render(<CommandPalette mode={mode} kinds={[...KINDS.kinds,flux]} selection={null} onKind={onKind} onRowAction={()=>{}} onAudit={()=>{}} onClose={()=>{}}/>);
  const kinds=options().filter(label=>label!=="Audit log");
  expect(kinds.slice(0,4)).toEqual(["Certificates","Pods","Widgets","Services"]);
  if(mode==="all") fireEvent.keyDown(input(),{key:"ArrowDown"});
  fireEvent.keyDown(input(),{key:"ArrowDown"});
  fireEvent.keyDown(input(),{key:"Enter"});
  expect(onKind).toHaveBeenCalledWith("pods");
  fireEvent.click(within(palette()!).getByRole("option",{name:"Widgets"}));
  expect(onKind).toHaveBeenLastCalledWith(flux.key);
  const heads=Array.from(palette()!.querySelectorAll('[role="group"]')).map(g=>g.getAttribute("aria-labelledby"));
  expect(new Set(heads).size).toBe(heads.length);
});

describe("command palette", () => {
  it("ctrl k opens the palette and esc restores focus", async () => {
    await renderConsole();
    const row = screen.getByText("crasher-1").closest('[role="row"]') as HTMLElement;
    row.focus();
    const event = new KeyboardEvent("keydown", { key: "k", ctrlKey: true, bubbles: true, cancelable: true });
    act(() => {
      row.dispatchEvent(event);
    });
    expect(event.defaultPrevented).toBe(true); // the browser's own Ctrl K doesn't fire
    await waitFor(() => expect(palette()).not.toBeNull());
    expect(palette()!.getAttribute("aria-label")).toBe("Commands");
    expect(document.activeElement).toBe(input());
    fireEvent.keyDown(input(), { key: "Escape" });
    expect(palette()).toBeNull();
    expect(document.activeElement).toBe(row);
  });

  it("the top bar's box and the all-kinds button open it too", async () => {
    await renderConsole();
    fireEvent.click(screen.getByRole("button", { name: /Commands/ }));
    expect(palette()!.getAttribute("aria-label")).toBe("Commands");
    fireEvent.keyDown(input(), { key: "Escape" });
    fireEvent.click(screen.getByRole("button", { name: /^All 8 kinds/ }));
    expect(palette()!.getAttribute("aria-label")).toBe("Jump to a kind");
  });

  it("colon opens kind mode and deploy enter jumps to deployments", async () => {
    await renderConsole();
    fireEvent.keyDown(document.body, { key: ":" });
    expect(palette()!.getAttribute("aria-label")).toBe("Jump to a kind");
    expect(palette()!.querySelector("[class*=prompt]")!.textContent).toBe(":");
    // Kind mode lists kinds only.
    expect(options()).toContain("Deployments");
    expect(options()).not.toContain("Audit log");
    fireEvent.change(input(), { target: { value: "deploy" } });
    expect(options()[0]).toBe("Deployments");
    fireEvent.keyDown(input(), { key: "Enter" });
    expect(palette()).toBeNull();
    expect(window.location.hash).toMatch(/^#\/kubernetes\//);
    await waitFor(() => expect(within(screen.getByRole("tablist", { name: "Kinds" })).getByRole("tab", { selected: true }).textContent).toBe("Deployments"));
    // The row that had focus went with the pods; focus lands on the kind you jumped to.
    expect(document.activeElement).toBe(within(screen.getByRole("tablist", { name: "Kinds" })).getByRole("tab", { selected: true }));
  });

  it("Tab completes the kind in the field and Enter opens it", async () => {
    kindsAnswer = () => json({ ...SERVED, kinds: [...SERVED.kinds, SECRETS] });
    await renderConsole();
    fireEvent.keyDown(document.body, { key: ":" });
    fireEvent.change(input(), { target: { value: "sec" } });
    fireEvent.keyDown(input(), { key: "Tab" });
    expect((input() as HTMLInputElement).value).toBe("secrets");
    expect(document.activeElement).toBe(input());
    expect(within(palette()!).getByRole("option", { name: "Secrets", selected: true })).toBeTruthy();
    expect(screen.getByRole("grid", { name: "Pods by cluster" })).toBeTruthy();
    fireEvent.keyDown(input(), { key: "Enter" });
    expect(palette()).toBeNull();
    expect(await screen.findByRole("grid", { name: "Secrets by cluster" })).toBeTruthy();
  });

  it("says when the kinds are still loading, and when they can't be loaded", async () => {
    kindsAnswer = () => new Promise<Response>(() => {});
    await renderConsole({ waitForKinds: false });
    fireEvent.keyDown(document.body, { key: ":" });
    expect(within(palette()!).getByRole("status").textContent).toBe("Loading the list of kinds…");
    fireEvent.keyDown(input(), { key: "Escape" });
    ctrlK();
    fireEvent.change(input(), { target: { value: "deploy" } });
    // Not "try a kind's short name, like deploy": kinds can't match yet.
    expect(within(palette()!).getByRole("status").textContent).toBe("Nothing matches “deploy” yet: the list of kinds is still loading.");
    cleanup();
    FakeWebSocket.instances = [];

    kindsAnswer = () => Promise.resolve(new Response(JSON.stringify({ detail: "Discovery failed on every cluster." }), { status: 500, headers: { "content-type": "application/json" } }));
    await renderConsole({ waitForKinds: false });
    await screen.findByText(/Can't load the list of kinds/);
    fireEvent.keyDown(document.body, { key: ":" });
    expect(within(palette()!).getByRole("alert").textContent).toBe("Can't load the list of kinds: Discovery failed on every cluster.");
    fireEvent.keyDown(input(), { key: "Escape" });
    ctrlK();
    fireEvent.change(input(), { target: { value: "deploy" } });
    expect(within(palette()!).getByRole("alert").textContent).toBe(
      "Nothing matches “deploy”. Kinds aren't listed: can't load the list of kinds: Discovery failed on every cluster.",
    );
  });

  it("a click on the palette's frame keeps focus in its field, so Esc still closes it", async () => {
    await renderConsole();
    ctrlK();
    const box = palette()!;
    for (const part of [box.querySelector("[class*=foot]")!, box.querySelector("[class*=groupTitle]")!, box]) {
      const down = new MouseEvent("mousedown", { bubbles: true, cancelable: true });
      part.dispatchEvent(down);
      expect(down.defaultPrevented).toBe(true);
    }
    // The field itself still takes clicks (to place the caret).
    const onField = new MouseEvent("mousedown", { bubbles: true, cancelable: true });
    input().dispatchEvent(onField);
    expect(onField.defaultPrevented).toBe(false);
    fireEvent.keyDown(input(), { key: "Escape" });
    expect(palette()).toBeNull();
  });

  it("arrows move the choice and enter runs it; a leading colon narrows to kinds", async () => {
    await renderConsole();
    ctrlK();
    fireEvent.change(input(), { target: { value: ":s" } });
    expect(options().every((o) => !/Audit/.test(o ?? ""))).toBe(true);
    // The typed colon is in the field already: the prompt doesn't show a second one.
    const prompt = () => palette()!.querySelector("[class*=prompt]")!.textContent;
    expect(prompt()).toBe("›");
    fireEvent.change(input(), { target: { value: "audit" } });
    expect(options()[0]).toBe("Audit log");
    fireEvent.change(input(), { target: { value: "e" } });
    const first = options()[0];
    const second = options()[1];
    const active = () => within(palette()!).getAllByRole("option").find((o) => o.getAttribute("aria-selected") === "true");
    expect(label(active()!)).toBe(first);
    fireEvent.keyDown(input(), { key: "ArrowDown" });
    expect(label(active()!)).toBe(second);
    expect(input().getAttribute("aria-activedescendant")).toBe(active()!.id);
    fireEvent.keyDown(input(), { key: "ArrowUp" });
    fireEvent.keyDown(input(), { key: "ArrowUp" }); // wraps to the last
    expect(active()).toBe(within(palette()!).getAllByRole("option").at(-1));
  });

  it("row actions appear for the selected row and open the same review, never applying", async () => {
    await renderConsole();
    fireEvent.click(screen.getByText("crasher-1"));
    ctrlK();
    expect(options()).toEqual(expect.arrayContaining(["Shell in crasher-1", "Logs of crasher-1", "Delete crasher-1…"]));
    // The actions say which cluster and namespace they act on.
    expect(within(palette()!).getByRole("group", { name: /Actions/ }).textContent).toContain("kind-omnikrux-dev");
    fireEvent.change(input(), { target: { value: "delete" } });
    expect(options()[0]).toBe("Delete crasher-1…");
    fireEvent.keyDown(input(), { key: "Enter" });
    expect(palette()).toBeNull();
    const review = await screen.findByRole("dialog", { name: /Delete Pod crasher-1/ });
    expect(review).toBeTruthy();
    expect(calls.some((c) => c.method === "POST" && c.url === "/api/actions/plan")).toBe(true);
    expect(calls.some((c) => c.url.includes("/apply"))).toBe(false);
  });

  it("keys typed in inputs, the editor and the terminal are ignored", async () => {
    await renderConsole();
    const filter = screen.getByPlaceholderText(/Filter by name/);
    filter.focus();
    fireEvent.keyDown(filter, { key: ":" }); // typed text there
    expect(palette()).toBeNull();
    ctrlK(filter); // no field's own key: a focused search box must not swallow it
    expect(palette()).not.toBeNull();
    fireEvent.keyDown(screen.getByRole("combobox"), { key: "Escape" });
    await waitFor(() => expect(palette()).toBeNull());

    // The YAML editor (CodeMirror's contenteditable) and a terminal (xterm's textarea).
    const editor = document.createElement("div");
    editor.contentEditable = "true";
    const term = document.createElement("div");
    term.className = "xterm";
    const helper = document.createElement("textarea");
    term.append(helper);
    document.body.append(editor, term);
    for (const el of [editor, helper]) {
      el.focus();
      fireEvent.keyDown(el, { key: ":" });
      const event = new KeyboardEvent("keydown", { key: "k", ctrlKey: true, bubbles: true, cancelable: true });
      el.dispatchEvent(event);
      expect(event.defaultPrevented).toBe(false); // the terminal keeps its Ctrl K (kill line)
      expect(palette()).toBeNull();
    }
    editor.remove();
    term.remove();
  });

  it("goes to another app or a cluster by name", async () => {
    await renderConsole();
    ctrlK();
    fireEvent.change(screen.getByRole("combobox"), { target: { value: "monitoring" } });
    expect(screen.getByRole("option", { name: /Go to Monitoring/ })).toBeTruthy();
    fireEvent.change(screen.getByRole("combobox"), { target: { value: "Pods on" } });
    expect(screen.getAllByRole("option", { name: /Pods on / }).length).toBeGreaterThan(0);
  });

  it("opens a cluster's pods from another app", async () => {
    await renderConsole();
    fireEvent.keyDown(document.body, { key: "8", code: "Digit8", altKey: true });
    ctrlK();
    fireEvent.change(screen.getByRole("combobox"), { target: { value: "Pods on" } });
    fireEvent.click(screen.getAllByRole("option", { name: /Pods on / })[0]);
    const tabs = await screen.findByRole("tablist", { name: "Kubernetes tabs" });
    expect(within(tabs).getByRole("tab", { selected: true }).textContent).toContain("Pods");
  });

  it("Alt+2 works from a focused search box", async () => {
    await renderConsole();
    const filter = screen.getByPlaceholderText(/Filter by name/);
    filter.focus();
    fireEvent.keyDown(filter, { key: "2", code: "Digit2", altKey: true });
    await waitFor(() => expect(screen.getByRole("button", { name: "Monitoring" }).getAttribute("aria-current")).toBe("page"));
  });
});

describe("search across the apps", () => {
  const apps = (extra: object[]) => ({ read_at: "2026-12-17T08:00:00Z", apps: extra });
  const open = () => render(<CommandPalette mode="all" kinds={[]} selection={null} placesOnly onKind={() => {}} onRowAction={() => {}} onAudit={() => {}} onClose={() => {}} />);

  it("lists what the apps found under their own headings, opens its link, and names an app that did not answer", async () => {
    vi.stubGlobal("fetch", vi.fn(() => json(apps([
      { id: "email", title: "Email", state: "answered", why: null, partial: [], items: [{ id: "m1", title: "Quarterly invoice", detail: "From Dana", link: "#/email/m1", group: "Mail" }] },
      { id: "secops", title: "Security", state: "not_answered", why: "Security is not responding.", partial: [], items: [] },
      { id: "kubernetes", title: "Kubernetes", state: "answered", why: null, partial: [{ name: "kind", why: null }], items: [] },
    ]))));
    open();
    fireEvent.change(input(), { target: { value: "invoice" } });
    const mail = await within(palette()!).findByRole("option", { name: /Quarterly invoice/ });
    expect(within(palette()!).getByText("Mail")).toBeTruthy();
    expect(within(palette()!).getByText("Not read: Security. Partly read: Kubernetes.")).toBeTruthy();
    fireEvent.click(mail);
    expect(location.hash).toBe("#/email/m1");
    expect(String((fetch as unknown as { mock: { calls: string[][] } }).mock.calls[0][0])).toBe("/api/hub/across/search?q=invoice");
  });

  it("leaves clusters out of the search hint without the Kubernetes app", () => {
    hubFixture.current = { hub: { version: "0.1.0" }, apps: [hubApp("monitoring")], available: [] };
    const { unmount } = open();
    expect((input() as HTMLInputElement).placeholder).not.toMatch(/clusters/);
    unmount();
    hubFixture.current = { hub: { version: "0.1.0" }, apps: [hubApp("kubernetes")], available: [] };
    open();
    expect((input() as HTMLInputElement).placeholder).toMatch(/clusters/);
  });

  it("asks nothing for one letter, and says so when the hub itself cannot answer", async () => {
    const f = vi.fn(() => Promise.resolve(new Response("{}", { status: 502, headers: { "content-type": "application/json" } })));
    vi.stubGlobal("fetch", f);
    open();
    fireEvent.change(input(), { target: { value: "a" } });
    await new Promise((r) => setTimeout(r, 350));
    expect(f).not.toHaveBeenCalled();
    fireEvent.change(input(), { target: { value: "zzzz" } });
    expect(await within(palette()!).findByText("Not read: Other apps.")).toBeTruthy();
  });
  it("shows what this console knows at once, without waiting for the other apps", async () => {
    vi.stubGlobal("fetch", vi.fn(() => new Promise(() => {})));
    render(<CommandPalette mode="all" kinds={[]} selection={null} placesOnly places={[{ id: "person:1", group: "People", label: "Zelda Fitz", keywords: ["Zelda Fitz"], run: () => {} }]} onKind={() => {}} onRowAction={() => {}} onAudit={() => {}} onClose={() => {}} />);
    fireEvent.change(input(), { target: { value: "zelda" } });
    expect(within(palette()!).getByText("Zelda Fitz")).toBeTruthy();
    expect(await within(palette()!).findByText("Asking the other apps…")).toBeTruthy();
    expect(within(palette()!).getByText("Zelda Fitz")).toBeTruthy();
  });
  it("does not say 'Nothing matches' while the other apps are still asked", async () => {
    vi.stubGlobal("fetch", vi.fn(() => new Promise(() => {})));
    open();
    fireEvent.change(input(), { target: { value: "zzzz" } });
    expect(await within(palette()!).findByText("Asking the other apps…")).toBeTruthy();
    expect(within(palette()!).queryByText(/Nothing matches/)).toBeNull();
  });

  it("shows a retyped query as pending, not with the last query's results", async () => {
    const hit = (t: string) => json(apps([{ id: "email", title: "Email", state: "answered", why: null, partial: [], items: [{ id: t, title: t, detail: null, link: "#/e", group: "Mail" }] }]));
    let calls = 0;
    vi.stubGlobal("fetch", vi.fn(() => (++calls === 1 ? hit("first hit") : new Promise(() => {}))));
    open();
    fireEvent.change(input(), { target: { value: "first" } });
    await within(palette()!).findByRole("option", { name: /first hit/ });
    fireEvent.change(input(), { target: { value: "firsty" } });
    await within(palette()!).findByText("Asking the other apps…");
    fireEvent.change(input(), { target: { value: "first" } });
    await within(palette()!).findByText("Asking the other apps…");
    expect(within(palette()!).queryByRole("option", { name: /first hit/ })).toBeNull();
  });
});

describe("a task from the search box", () => {
  const posts: { url: string; body: unknown }[] = [];
  const open = (taskOk = true) => render(<CommandPalette mode="all" kinds={[]} selection={null} placesOnly taskOk={taskOk} onKind={() => {}} onRowAction={() => {}} onAudit={() => {}} onClose={() => {}} />);
  const type = (v: string) => fireEvent.change(input(), { target: { value: v } });
  const answer = (post: () => Promise<Response>) => {
    posts.length = 0;
    vi.stubGlobal("fetch", vi.fn((url: string, init?: RequestInit) => {
      if (init?.method === "POST") { posts.push({ url, body: JSON.parse(String(init.body)) }); return post(); }
      return json({ read_at: "2026-12-26T08:00:00Z", apps: [] });
    }));
  };
  it("shows what will be saved, saves it once on Enter, and links to it", async () => {
    answer(() => json({ id: "t_1" }));
    open();
    type("task call bank fri");
    expect(await screen.findByText(/^Add task: call bank, \w+day \d+ \w+( \d{4})?$/)).toBeTruthy();
    fireEvent.keyDown(input(), { key: "Enter" });
    fireEvent.keyDown(input(), { key: "Enter" });
    expect(await screen.findByText(/Task added/)).toBeTruthy();
    expect(posts).toHaveLength(1);
    expect(posts[0].url).toBe("/api/calendar/tasks");
    expect(posts[0].body).toMatchObject({ title: "call bank", due_date: expect.stringMatching(/^\d{4}-\d{2}-\d{2}$/) });
    expect(screen.getByRole("link", { name: "Open it" }).getAttribute("href")).toBe("#/calendar/task/t_1");
  });
  it("does nothing on an Enter after the task was added", async () => {
    answer(() => json({ id: "t_1" }));
    open();
    type("task call bank");
    await screen.findByText("Add task: call bank, No date");
    fireEvent.keyDown(input(), { key: "Enter" });
    await screen.findByText(/Task added/);
    fireEvent.keyDown(input(), { key: "Enter" });
    expect(screen.getByText(/Task added/)).toBeTruthy();
    expect(posts).toHaveLength(1);
  });
  it("saves the next task typed while the first was still saving", async () => {
    let finish: () => void = () => {};
    answer(() => new Promise<Response>((r) => { finish = () => r(new Response(JSON.stringify({ id: "t_1" }), { status: 200, headers: { "content-type": "application/json" } })); }));
    open();
    type("task first");
    await screen.findByText("Add task: first, No date");
    fireEvent.keyDown(input(), { key: "Enter" });
    type("task second");
    finish();
    await screen.findByText(/Task added/);
    await screen.findByText("Add task: second, No date");
    posts.length = 0;
    answer(() => json({ id: "t_2" }));
    fireEvent.keyDown(input(), { key: "Enter" });
    await waitFor(() => expect(posts).toHaveLength(1));
    expect(posts[0].body).toMatchObject({ title: "second" });
  });
  it("saves without a date, and says so, when the date reader does not load", async () => {
    vi.mocked(loadWhen).mockRejectedValueOnce(new Error("chunk"));
    answer(() => json({ id: "t_4" }));
    open();
    type("task call bank fri");
    expect(await screen.findByText("Add task: call bank fri, No date")).toBeTruthy();
    expect(screen.getByRole("alert").textContent).toMatch(/date reader did not load/);
    fireEvent.keyDown(input(), { key: "Enter" });
    await screen.findByText(/Task added/);
    expect(posts[0].body).toMatchObject({ title: "call bank fri", due_date: null });
  });
  it("says No date, and Tab keeps every word as the title", async () => {
    answer(() => json({ id: "t_2" }));
    open();
    type("task call bank fri");
    await screen.findByText(/^Add task: call bank,/);
    expect(screen.getByText("keep the words, no date")).toBeTruthy();
    fireEvent.keyDown(input(), { key: "Tab" });
    expect(await screen.findByText("Add task: call bank fri, No date")).toBeTruthy();
    fireEvent.keyDown(input(), { key: "Enter" });
    await screen.findByText(/Task added/);
    expect(posts[0].body).toMatchObject({ title: "call bank fri", due_date: null });
  });
  it("typing the same words again after Tab reads the date again", async () => {
    open();
    type("task call bank fri");
    await screen.findByText(/^Add task: call bank,/);
    fireEvent.keyDown(input(), { key: "Tab" });
    await screen.findByText("Add task: call bank fri, No date");
    type("task call bank fr");
    type("task call bank fri");
    expect(await screen.findByText(/^Add task: call bank,/)).toBeTruthy();
  });
  it("keeps the words and says why when saving fails", async () => {
    answer(() => Promise.resolve(new Response(JSON.stringify({ detail: { code: "x", message: "Calendar is not answering." } }), { status: 502, headers: { "content-type": "application/json" } })));
    open();
    type("task call bank");
    await screen.findByText("Add task: call bank, No date");
    fireEvent.keyDown(input(), { key: "Enter" });
    expect(await screen.findByText(/The task was not saved: Calendar is not answering/)).toBeTruthy();
    expect((input() as HTMLInputElement).value).toBe("task call bank");
  });
  it("is not offered when Calendar is missing or read only", async () => {
    answer(() => json({ id: "t_3" }));
    open(false);
    type("task call bank");
    expect(screen.queryByText(/^Add task:/)).toBeNull();
    expect(screen.queryByText(/Add a task: task call bank fri/)).toBeNull();
  });
  it("hints at the command when the box is empty", () => {
    answer(() => json({}));
    open();
    expect(screen.getByText("Add a task: task call bank fri")).toBeTruthy();
  });
});

import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { askToConnect, connectAsked } from "./cloudProviders";
import type { AccountIn, CliLogin, CloudAccount, Cluster, SettingsInfo } from "../../api/types";
import { CLUSTERS_QUERY_KEY } from "../../api/useClusters";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { grantsFixture } from "../../test/grants";
import { act, cleanup, fireEvent, render as renderView, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { SettingsView } from "./SettingsView";
import { KINDS } from "../../test/kinds";
import { resetPinnedKinds, savePinned } from "./pinnedKinds";
import { pinnedRow, removePinned } from "../../test/pinnedKinds";
import type { ComponentProps, ReactElement, ReactNode } from "react";
import { readFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

function render(view: ReactElement, client = new QueryClient({ defaultOptions: { queries: { retry: false } } })) {
  const wrapper = ({ children }: { children: ReactNode }) => <QueryClientProvider client={client}>{children}</QueryClientProvider>;
  return renderView(view, { wrapper });
}

/** Pinned kinds live in the Kubernetes tab and their notices in General, This browser: both views at once. */
const Both = (props: ComponentProps<typeof SettingsView>) => <><SettingsView {...props} tab="kubernetes" /><SettingsView {...props} tab="look" /></>;
const list = () => screen.getByRole("list",{name:"Pinned kinds"});
const rows = () => within(list()).getAllByRole("listitem");
const rowOrder = () => rows().map(row => row.querySelector("strong")!.textContent);
function pointAt(target: Element, type: "pointerdown" | "pointermove" | "pointerup" | "pointercancel" | "lostpointercapture", clientY = 0, clientX = 0, pointerId = 1) {
  const event = new MouseEvent(type, { bubbles: true, cancelable: true, clientY, clientX });
  Object.defineProperty(event, "pointerId", { value: pointerId });
  return fireEvent(target, event);
}
/** jsdom has no layout: every row is 40 px tall, stacked from the list's top. */
function stubSlots(top = 100) {
  rows().forEach((row, i) => vi.spyOn(row, "getBoundingClientRect").mockReturnValue(new DOMRect(80, top + 40 * i, 400, 40)));
  vi.spyOn(list(), "getBoundingClientRect").mockReturnValue(new DOMRect(80, top, 400, 40 * rows().length));
}
/** Scrolling moves the list under a stationary pointer; the rows' captured slots stay list-relative. */
const scrollListTo = (top: number) => vi.spyOn(list(), "getBoundingClientRect").mockReturnValue(new DOMRect(80, top, 400, 40 * rows().length));
const transforms = () => rows().map(row => row.style.transform);
const lifted = () => Array.from(document.querySelectorAll("[data-pin-lifted]"));
const expectSettled = () => {
  expect(lifted()).toEqual([]);
  expect(transforms().every(t => t === "")).toBe(true);
  expect(list().hasAttribute("data-pin-dragging")).toBe(false);
};
function pick(title: string, item: string) {
  fireEvent.click(screen.getByRole("button", { name: `Actions for ${title}` }));
  fireEvent.click(within(screen.getByRole("menu", { name: `${title} actions` })).getByRole("menuitem", { name: item }));
}

it("settings adds, removes and reorders pinned kinds", () => {
  render(<SettingsView tab="kubernetes" kinds={KINDS.kinds}/>);
  pick("Pods", "Remove");
  expect(rows()[0].textContent).toContain("Deployments");
  pick("Services", "Move up");
  expect(rows()[3].textContent).toContain("Services");
  expect(screen.getByRole("status").textContent).toBe("Services moved to position 4 of 10.");
  expect(document.activeElement).toBe(screen.getByRole("button", { name: "Actions for Services" }));
  pick("Services", "Move down");
  expect(rows()[4].textContent).toContain("Services");
  expect(screen.getByRole("status").textContent).toBe("Services moved to position 5 of 10.");
  const add = screen.getByRole("combobox",{name:"Add a kind"});
  fireEvent.change(add,{target:{value:"cert"}});
  fireEvent.keyDown(add,{key:"ArrowDown"}); fireEvent.keyDown(add,{key:"Enter"});
  expect(rows().at(-1)!.textContent).toContain("Certificates");
  expect(screen.queryByRole("option",{name:"Certificates"})).toBeNull();
});

it("at 40 pins the add field says why it is disabled", () => {
  savePinned(localStorage, Array.from({ length: 40 }, (_, i) => `kind-${i}`));
  resetPinnedKinds();
  render(<SettingsView tab="kubernetes" kinds={KINDS.kinds}/>);
  const add = screen.getByRole("combobox", { name: "Add a kind" });
  expect(add.hasAttribute("disabled")).toBe(true);
  const note = document.getElementById(add.getAttribute("aria-describedby")!)!;
  expect(note.textContent).toBe("Limit of 40 pins reached, remove one to add another.");
});

it("a lifted row opens a gap where it will land and saves once on drop", () => {
  savePinned(localStorage, ["pods", "deployments.apps", "services", "secrets"]);
  const save = vi.spyOn(Storage.prototype, "setItem");
  const view = render(<SettingsView tab="kubernetes" kinds={KINDS.kinds} />);
  stubSlots();
  const [pods, deployments, services, secrets] = rows();
  const handle = screen.getByTitle("Drag Secrets to reorder");

  pointAt(handle, "pointerdown", 240);
  pointAt(handle, "pointermove", 238);
  expect(lifted()).toEqual([]);
  pointAt(handle, "pointermove", 160);
  expect(lifted()).toEqual([secrets]);
  expect(list().hasAttribute("data-pin-dragging")).toBe(true);
  expect(list().style.minHeight).toBe("160px");
  expect(secrets.style.transform).toBe("translateY(-80px)");
  expect([deployments, services].map(row => row.style.transform)).toEqual(["translateY(40px)", "translateY(40px)"]);
  expect(pods.style.transform).toBe("");
  // Dragged past the top, the row stays on the list and the gap opens above Pods.
  pointAt(handle, "pointermove", -200);
  expect(secrets.style.transform).toBe("translateY(-120px)");
  expect(transforms().slice(0, 3)).toEqual(Array(3).fill("translateY(40px)"));
  pointAt(handle, "pointermove", 160);
  expect(rowOrder()).toEqual(["Pods", "Deployments", "Services", "Secrets"]);
  expect(save).not.toHaveBeenCalled();

  pointAt(handle, "pointerup", 160);
  expect(rowOrder()).toEqual(["Pods", "Secrets", "Deployments", "Services"]);
  expect(save).toHaveBeenCalledTimes(1);
  expect(screen.getByRole("status").textContent).toBe("Secrets moved to position 2 of 4.");
  expectSettled();
  expect(list().style.minHeight).toBe("");

  view.unmount();
  resetPinnedKinds();
  render(<SettingsView tab="kubernetes" kinds={KINDS.kinds} />);
  expect(rowOrder()).toEqual(["Pods", "Secrets", "Deployments", "Services"]);
});

it("a drag in a scrolled list lands where the gap is", () => {
  savePinned(localStorage, ["pods", "deployments.apps", "services", "secrets"]);
  const view = render(<SettingsView tab="kubernetes" kinds={KINDS.kinds} />);
  stubSlots();
  const handle = screen.getByTitle("Drag Pods to reorder");
  pointAt(handle, "pointerdown", 120);
  pointAt(handle, "pointermove", 125);
  expect(transforms()).toEqual(["translateY(5px)", "", "", ""]);

  scrollListTo(20);
  fireEvent.scroll(view.container.firstElementChild!);
  expect(transforms()).toEqual(["translateY(85px)", "translateY(-40px)", "translateY(-40px)", ""]);
  pointAt(handle, "pointerup", 125);
  expect(rowOrder()).toEqual(["Deployments", "Services", "Pods", "Secrets"]);
  expect(screen.getByRole("status").textContent).toBe("Pods moved to position 3 of 4.");
});

it("updates the destination when Settings scrolls under a stationary dragged pin", () => {
  savePinned(localStorage, ["pods", "deployments.apps", "services", "secrets"]);
  const save = vi.spyOn(Storage.prototype, "setItem");
  const view = render(<><div data-testid="elsewhere" /><SettingsView tab="kubernetes" kinds={KINDS.kinds} /></>);
  stubSlots();
  const handle = screen.getByTitle("Drag Secrets to reorder");
  const viewport = view.container.lastElementChild!;
  pointAt(handle, "pointerdown", 238);
  scrollListTo(60);
  fireEvent.scroll(viewport);
  expectSettled();
  scrollListTo(100);

  pointAt(handle, "pointermove", 231);
  expect(transforms()).toEqual(["", "", "", "translateY(-7px)"]);
  scrollListTo(140);
  fireEvent.scroll(screen.getByTestId("elsewhere"));
  expect(transforms()).toEqual(["", "", "", "translateY(-7px)"]);
  fireEvent.scroll(viewport);
  expect(transforms()).toEqual(["", "", "translateY(40px)", "translateY(-47px)"]);
  expect(rowOrder()).toEqual(["Pods", "Deployments", "Services", "Secrets"]);
  expect(save).not.toHaveBeenCalled();

  pointAt(handle, "pointerup", 231);
  expect(rowOrder()).toEqual(["Pods", "Deployments", "Secrets", "Services"]);
  expect(save).toHaveBeenCalledTimes(1);
  expectSettled();
});

it("clears cancelled drags and ignores drags that did not start on a handle", () => {
  savePinned(localStorage, ["pods", "deployments.apps", "services", "secrets"]);
  const save = vi.spyOn(Storage.prototype, "setItem");
  const view = render(<SettingsView tab="kubernetes" kinds={KINDS.kinds} />);
  stubSlots();
  const initial = rowOrder();
  const secrets = rows()[3];
  const handle = screen.getByTitle("Drag Secrets to reorder");
  const capture = vi.fn();
  // A real release fires lostpointercapture at once; the drag it ends must not be cleared twice.
  const release = vi.fn(() => { pointAt(handle, "lostpointercapture"); });
  Object.assign(handle, { setPointerCapture: capture, hasPointerCapture: () => true, releasePointerCapture: release });
  const start = () => {
    pointAt(handle, "pointerdown", 240);
    pointAt(handle, "pointermove", 160);
    expect(lifted()).toEqual([secrets]);
  };

  pointAt(secrets, "pointerdown", 240);
  pointAt(handle, "pointermove", 160);
  expectSettled();
  pointAt(handle, "pointerup", 160);

  // Under 4 px of travel is a press, not a drag: nothing lifts and nothing is written.
  pointAt(handle, "pointerdown", 240);
  expect(capture).toHaveBeenCalledWith(1);
  pointAt(handle, "pointermove", 237);
  expectSettled();
  pointAt(handle, "pointerup", 237);
  expectSettled();

  start();
  release.mockClear();
  fireEvent.keyDown(document.body, { key: "Escape" });
  expectSettled();
  expect(release).toHaveBeenCalledTimes(1);
  pointAt(handle, "pointerup", 160);

  for (const type of ["pointercancel", "lostpointercapture"] as const) {
    start();
    for (const other of ["pointermove", "pointerup", "pointercancel"] as const) pointAt(handle, other, 240, 0, 2);
    expect(lifted()).toEqual([secrets]);
    pointAt(handle, type);
    expectSettled();
    pointAt(handle, "pointerup", 160);
  }
  expect(rowOrder()).toEqual(initial);
  expect(save).not.toHaveBeenCalled();

  start();
  const pods = rows()[0];
  act(() => pods.focus());
  fireEvent.keyDown(pods, { key: "ArrowDown", altKey: true });
  expectSettled();
  pointAt(handle, "pointerup", 160);
  expect(rowOrder()).toEqual(["Deployments", "Pods", "Services", "Secrets"]);
  expect(save).toHaveBeenCalledTimes(1);

  start();
  release.mockClear();
  view.unmount();
  expect(release).toHaveBeenCalledWith(1);
  expect(save).toHaveBeenCalledTimes(1);
});

it("escape cancels a drag and stops there", () => {
  savePinned(localStorage, ["pods", "deployments.apps", "services", "secrets"]);
  const save = vi.spyOn(Storage.prototype, "setItem");
  const outside = vi.fn();
  render(<><button type="button" onKeyDown={e => outside(e.key)}>Close log</button><SettingsView tab="kubernetes" kinds={KINDS.kinds} /></>);
  stubSlots();
  const handle = screen.getByTitle("Drag Secrets to reorder");
  const focused = screen.getByRole("button", { name: "Close log" });
  act(() => focused.focus());
  pointAt(handle, "pointerdown", 240);
  pointAt(handle, "pointermove", 160);
  expect(lifted()).toHaveLength(1);
  expect(fireEvent.keyDown(focused, { key: "Escape" })).toBe(false);
  expectSettled();
  expect(outside).not.toHaveBeenCalled();
  pointAt(handle, "pointerup", 160);
  expect(rowOrder()).toEqual(["Pods", "Deployments", "Services", "Secrets"]);
  expect(save).not.toHaveBeenCalled();
  expect(fireEvent.keyDown(focused, { key: "Escape" })).toBe(true);
  expect(outside).toHaveBeenCalledWith("Escape");
});

it("reduced motion drops the slide but keeps the gap", () => {
  const css = readFileSync(join(dirname(fileURLToPath(import.meta.url)), "SettingsView.module.css"), "utf8");
  const reduced = css.match(/@media \(prefers-reduced-motion: reduce\) \{([^]*?)\n\}/)![1];
  expect(reduced).toMatch(/(^|[\s,])\.row\b[^{]*\{[^}]*transition: none/);
  expect(css).toMatch(/\.row \{[^}]*transition: transform 150ms ease/);
  const lift = css.match(/\.row\[data-pin-lifted\] \{([^}]*)\}/)![1];
  expect(lift).toMatch(/background: var\(--surf-2\)/);
  expect(lift).toMatch(/border-color: var\(--focus\)/);
  expect(lift).toMatch(/box-shadow: var\(--okx-shadow-md\)/);
  // The gap and lift are drawn by transforms, not by the transition, so they stay without it.
  expect(css).not.toMatch(/dragPreview|dragCard|dragLift|data-drop-placement/);
});

it("alt+up and alt+down move the focused row and keep focus on it", () => {
  savePinned(localStorage, ["pods", "deployments.apps", "services", "secrets"]);
  const shell = vi.fn();
  document.addEventListener("keydown", shell);
  try {
    render(<SettingsView tab="kubernetes" kinds={KINDS.kinds} />);
    expect(rows().map(row => row.tabIndex)).toEqual([0, -1, -1, -1]);
    const services = pinnedRow("Services");
    expect(services.getAttribute("aria-label")).toBe("Services, position 3 of 4");
    expect(services.getAttribute("aria-keyshortcuts")).toBe("Alt+ArrowUp Alt+ArrowDown Enter");
    act(() => services.focus());
    expect(rows().map(row => row.tabIndex)).toEqual([-1, -1, 0, -1]);

    expect(fireEvent.keyDown(services, { key: "ArrowUp", altKey: true })).toBe(false);
    expect(rowOrder()).toEqual(["Pods", "Services", "Deployments", "Secrets"]);
    expect(document.activeElement).toBe(services);
    expect(services.getAttribute("aria-label")).toBe("Services, position 2 of 4");
    expect(screen.getByRole("status").textContent).toBe("Services moved to position 2 of 4.");
    fireEvent.keyDown(services, { key: "ArrowDown", altKey: true });
    fireEvent.keyDown(services, { key: "ArrowDown", altKey: true });
    expect(rowOrder()).toEqual(["Pods", "Deployments", "Secrets", "Services"]);
    expect(document.activeElement).toBe(services);
    expect(screen.getByRole("status").textContent).toBe("Services moved to position 4 of 4.");

    // At the ends the key is still the row's: it never reaches the shell (Alt+Down would enter the logs).
    expect(fireEvent.keyDown(services, { key: "ArrowDown", altKey: true })).toBe(false);
    const pods = pinnedRow("Pods");
    act(() => pods.focus());
    expect(fireEvent.keyDown(pods, { key: "ArrowUp", altKey: true })).toBe(false);
    expect(rowOrder()).toEqual(["Pods", "Deployments", "Secrets", "Services"]);
    expect(shell).not.toHaveBeenCalled();

    fireEvent.keyDown(pods, { key: "ArrowDown" });
    expect(document.activeElement).toBe(pinnedRow("Deployments"));
    fireEvent.keyDown(document.activeElement!, { key: "ArrowUp" });
    expect(document.activeElement).toBe(pods);
    fireEvent.keyDown(pods, { key: "ArrowUp" });
    expect(document.activeElement).toBe(pods);
  } finally { document.removeEventListener("keydown", shell); }
});

it("alt arrows from the row's actions button move the row and never reach the logs", () => {
  savePinned(localStorage, ["pods", "deployments.apps", "services"]);
  const shell = vi.fn();
  document.addEventListener("keydown", shell);
  try {
    render(<SettingsView tab="kubernetes" kinds={KINDS.kinds} />);
    pick("Pods", "Move down");
    const more = screen.getByRole("button", { name: "Actions for Pods" });
    expect(document.activeElement).toBe(more);
    expect(fireEvent.keyDown(more, { key: "ArrowDown", altKey: true })).toBe(false);
    expect(rowOrder()).toEqual(["Deployments", "Services", "Pods"]);
    expect(document.activeElement).toBe(more);
    expect(screen.getByRole("status").textContent).toBe("Pods moved to position 3 of 3.");
    // At the end it stays put, and the key still stops in the row.
    expect(fireEvent.keyDown(more, { key: "ArrowDown", altKey: true })).toBe(false);
    expect(rowOrder()).toEqual(["Deployments", "Services", "Pods"]);
    // Alt+Shift+arrows move nothing, but are the row's too.
    for (const target of [pinnedRow("Pods"), more]) {
      for (const key of ["ArrowUp", "ArrowDown"]) {
        expect(fireEvent.keyDown(target, { key, altKey: true, shiftKey: true })).toBe(false);
      }
    }
    expect(rowOrder()).toEqual(["Deployments", "Services", "Pods"]);
    expect(shell).not.toHaveBeenCalled();
  } finally { document.removeEventListener("keydown", shell); }
});

it("enter opens the row's actions menu with move and remove", () => {
  savePinned(localStorage, ["pods", "deployments.apps", "services"]);
  render(<SettingsView tab="kubernetes" kinds={KINDS.kinds} />);
  const more = screen.getByRole("button", { name: "Actions for Pods" });
  expect(more.tabIndex).toBe(-1);
  expect(more.getAttribute("aria-haspopup")).toBe("menu");
  expect(more.getAttribute("aria-expanded")).toBe("false");
  const pods = pinnedRow("Pods");
  act(() => pods.focus());
  fireEvent.keyDown(pods, { key: "Enter" });
  const menu = screen.getByRole("menu", { name: "Pods actions" });
  expect(more.getAttribute("aria-expanded")).toBe("true");
  expect(within(menu).getAllByRole("menuitem").map(item => [item.textContent, (item as HTMLButtonElement).disabled]))
    .toEqual([["Move up", true], ["Move down", false], ["Remove", false]]);
  expect(document.activeElement).toBe(within(menu).getByRole("menuitem", { name: "Move down" }));
  fireEvent.keyDown(document.activeElement!, { key: "Escape" });
  expect(screen.queryByRole("menu")).toBeNull();
  expect(document.activeElement).toBe(pods);

  fireEvent.keyDown(pods, { key: "Enter" });
  fireEvent.click(screen.getByRole("menuitem", { name: "Move down" }));
  expect(rowOrder()).toEqual(["Deployments", "Pods", "Services"]);
  expect(document.activeElement).toBe(pods);

  const services = pinnedRow("Services");
  act(() => services.focus());
  fireEvent.keyDown(services, { key: "Enter" });
  expect(within(screen.getByRole("menu", { name: "Services actions" })).getByRole("menuitem", { name: "Move down" })).toHaveProperty("disabled", true);
});

it("keyboard removal follows the next row, previous row, then add field", () => {
  localStorage.setItem("omnikrux.pinnedKinds",JSON.stringify({version:1,kinds:["pods","services","nodes"]}));
  render(<SettingsView tab="kubernetes" kinds={KINDS.kinds}/>);
  removePinned("Services");
  expect(document.activeElement).toBe(pinnedRow("Nodes"));
  expect(pinnedRow("Nodes").tabIndex).toBe(0);
  removePinned("Nodes");
  expect(document.activeElement).toBe(pinnedRow("Pods"));
  removePinned("Pods");
  expect(document.activeElement).toBe(screen.getByRole("combobox",{name:"Add a kind"}));
});
it("reset to default restores the row", () => {
  render(<SettingsView tab="kubernetes" kinds={KINDS.kinds}/>);
  removePinned("Secrets");
  fireEvent.click(screen.getByRole("button",{name:"Reset to default"}));
  expect(rows().map(r=>r.querySelector("strong")!.textContent)).toEqual(["Pods","Deployments","StatefulSets","DaemonSets","Jobs","Services","Ingresses","Secrets","Nodes","Events","Helm releases"]);
});
it("a pinned kind no cluster serves is marked in settings", () => {
  render(<SettingsView tab="kubernetes" kinds={KINDS.kinds}/>);
  const secrets = rows().find(r=>r.textContent?.includes("Secrets"))!;
  expect(secrets.textContent).toContain("No cluster serves this kind right now, so its tab is hidden.");
});
it("an unavailable catalog kind keeps its discovered title in settings", () => {
  localStorage.setItem("omnikrux.pinnedKinds",JSON.stringify({version:1,kinds:["records.example.io"]}));
  render(<SettingsView tab="kubernetes" kinds={[{...KINDS.kinds[0],key:"records.example.io",plural_label:"DNS records",clusters:[]}]}/>);
  expect(rows()[0].querySelector("strong")!.textContent).toBe("DNS records");
  expect(rows()[0].textContent).toContain("No cluster serves this kind right now, so its tab is hidden.");
});
it("empty pins explain the row and unmatched add searches explain the result", () => {
  localStorage.setItem("omnikrux.pinnedKinds",JSON.stringify({version:1,kinds:[]}));
  render(<SettingsView tab="kubernetes" kinds={KINDS.kinds}/>);
  expect(screen.getByText("No pinned kinds: only the kind you open gets a tab.")).toBeTruthy();
  const add=screen.getByRole("combobox",{name:"Add a kind"}); fireEvent.change(add,{target:{value:"nothing matches"}});
  expect(screen.getByText("No kind matches")).toBeTruthy();
});
it("a save problem is said in this browser and clears after a successful save", () => {
  const set=vi.spyOn(Storage.prototype,"setItem").mockImplementation(()=>{throw new DOMException("full","QuotaExceededError");});
  render(<Both kinds={KINDS.kinds}/>);
  removePinned("Pods");
  expect(within(screen.getByRole("region",{name:"This browser"})).getByRole("alert").textContent).toBe("Pinned kinds can't be saved in this browser (storage is full). Your changes last until you close this page.");
  set.mockRestore(); fireEvent.click(screen.getByRole("button",{name:"Reset to default"}));
  expect(screen.queryByRole("alert")).toBeNull();
});
it("workspace save problems are also said in this browser", () => {
  render(<Both kinds={KINDS.kinds} saveProblem="this browser blocks site storage"/>);
  expect(screen.getByRole("alert").textContent).toContain("this browser blocks site storage");
});
it("workspace and pinned save failures remain independently visible in Settings", () => {
  const set = vi.spyOn(Storage.prototype, "setItem").mockImplementation(() => { throw new DOMException("full", "QuotaExceededError"); });
  const view = render(<Both kinds={KINDS.kinds} saveProblem="this browser blocks site storage"/>);
  removePinned("Pods");
  expect(screen.getAllByRole("alert").map(el => el.textContent)).toEqual([
    "Tabs can't be saved in this browser (this browser blocks site storage). They last until you close this page.",
    "Pinned kinds can't be saved in this browser (storage is full). Your changes last until you close this page.",
  ]);
  view.rerender(<Both kinds={KINDS.kinds}/>);
  expect(screen.getByRole("alert").textContent).toContain("Pinned kinds can't be saved");
  set.mockRestore(); fireEvent.click(screen.getByRole("button", { name: "Reset to default" }));
  expect(screen.queryByRole("alert")).toBeNull();
});
it("edit pinned kinds opens the Kubernetes page and writes its address", () => {
  history.replaceState(null,"","/#/settings");
  render(<SettingsView kinds={KINDS.kinds} section="pinned-kinds"/>);
  expect(screen.getByRole("region",{name:"Pinned kinds"}).id).toBe("pinned-kinds");
  expect(location.hash).toBe("#/settings/kubernetes");
});

it.each([
  ["broken", "they aren't valid JSON"],
  ['{"version":2,"kinds":["pods"]}', "they're from another version of OmniKrux"],
  ['{"version":1,"kinds":["bad/key"]}', "the saved list contains an invalid kind"],
])("unreadable pinned storage explains its own reset once: %s", (raw, reason) => {
  localStorage.setItem("omnikrux.pinnedKinds",raw);
  const view=render(<Both kinds={KINDS.kinds}/>);
  expect(rows()[0].querySelector("strong")!.textContent).toBe("Pods");
  expect(screen.getByRole("alert").textContent).toContain(`Your saved pinned kinds couldn't be read (${reason}), so OmniKrux restored the default pinned kinds.`);
  removePinned("Services");
  expect(screen.getAllByRole("alert")).toHaveLength(1);
  fireEvent.click(screen.getByRole("button",{name:"Dismiss pinned kinds notice"}));
  view.unmount(); render(<Both kinds={KINDS.kinds}/>);
  expect(screen.queryByRole("alert")).toBeNull();
});
it("a blocked pinned storage read explains the fallback separately from tabs", () => {
  vi.spyOn(Storage.prototype,"getItem").mockImplementation(()=>{throw new DOMException("blocked","SecurityError");});
  render(<Both kinds={KINDS.kinds}/>);
  expect(screen.getByRole("alert").textContent).toContain("Your saved pinned kinds couldn't be read (this browser blocks site storage)");
  expect(screen.getByRole("alert").textContent).not.toContain("fresh Home tab");
});
it("the picker scrolls the keyboard active option into view", () => {
  const scrolled: Element[]=[];
  Object.defineProperty(HTMLElement.prototype,"scrollIntoView",{configurable:true,value:function(this:Element) {scrolled.push(this);}});
  try {
    const kinds=Array.from({length:30},(_,i)=>({...KINDS.kinds[0],key:`item-${i}`,plural_label:`Kind ${String(i).padStart(2,"0")}`}));
    render(<SettingsView tab="kubernetes" kinds={kinds}/>);
    const add=screen.getByRole("combobox",{name:"Add a kind"}); fireEvent.focus(add);
    for(let i=0;i<20;i++) fireEvent.keyDown(add,{key:"ArrowDown"});
    expect(scrolled.at(-1)).toBe(document.getElementById(add.getAttribute("aria-activedescendant")!));
  } finally { delete (HTMLElement.prototype as {scrollIntoView?: unknown}).scrollIntoView; }
});

const awsPath = "/fixture/aws";
const windowsNote = "Your Azure CLI login is encrypted for your Windows account, so the console's container can't read it. Connect with a service principal instead (Settings → Cloud accounts → Enter credentials).";
const logins: CliLogin[] = [
  { provider: "aws", path: awsPath, state: "found", note: null, choices: [
    { value: "default", label: "default" }, { value: "engineering", label: "engineering" },
  ] },
  { provider: "gcp", path: "/fixture/gcloud", state: "missing", note: null, choices: [] },
  { provider: "azure", path: "/fixture/azure", state: "unreadable", note: windowsNote, choices: [] },
];
const account: CloudAccount = {
  id: "aws-engineering", provider: "aws", kube_provider: "eks", name: "Engineering", source: "cli",
  scope: "123456789012", principal: "Fixture principal", regions: ["us-east-1", "us-west-2"], profile: "engineering",
  has_secret: false, has_state_key: false, check: { state: "never", checked_at: null, message: null, problems: [] },
  counts: { found: 4, added: 2, new: 2 },
};
const fileCluster: Cluster = {
  id: "c1", name: "Local East", context_name: "local-east", server: "https://east.invalid", original_server: null,
  provider: "kind", region: null, environment: "development", state: "ready", message: null,
  source: "file", kubernetes_version: "v1.32.0", node_pools: [], node_count: null, cloud: null, cloud_note: null,
};

const json = (body: unknown, status = 200) => new Response(JSON.stringify(body), {
  status, headers: { "Content-Type": "application/json" },
});
const readBody = (init: RequestInit) => JSON.parse(String(init.body)) as unknown;
const fixtureSecret = (label: string) => `fixtureSecret${label}`.padEnd(40, "x");
const envSettings: SettingsInfo = { encryption: { source: "environment", path: null }, discovery_interval_s: 600 };
const fileSettings: SettingsInfo = { encryption: { source: "file", path: "/data/fixture.key" }, discovery_interval_s: 600 };

async function viaMenu(user: ReturnType<typeof userEvent.setup>, name: string, item: string, scope: { findByRole: typeof screen.findByRole } = screen) {
  await user.click(await scope.findByRole("button", { name: `More for ${name}` }));
  await user.click(await screen.findByRole("menuitem", { name: item }));
}

function serve({ accounts = [], clusters = [], settings = envSettings, auditSize = { records: 1234, bytes: 3 * 1024 ** 2, keep_days: 0 }, write, me, auditRefused }: {
  accounts?: CloudAccount[];
  auditSize?: { records: number; bytes: number; keep_days: number; keep_source?: string };
  clusters?: Cluster[] | (() => Response | Promise<Response>);
  settings?: SettingsInfo;
  write?: (path: string, init: RequestInit) => Response | Promise<Response>;
  me?: unknown;
  auditRefused?: boolean;
} = {}) {
  vi.stubGlobal("fetch", vi.fn(async (path: string, init: RequestInit = {}) => {
    if (init.method && init.method !== "GET" && write) return write(path, init);
    if (!init.method || init.method === "GET") {
      if (path === "/api/cloud/logins") return json(logins);
      if (path === "/api/cloud/accounts") return json(accounts);
      if (path === "/api/cloud/discovered") return json([]);
      if (path === "/api/clusters") return typeof clusters === "function" ? clusters() : json(clusters);
      if (path === "/api/settings") return json(settings);
      if (path === "/api/audit/size") return auditRefused ? json({ detail: { code: "forbidden", message: "You need Auditor on OmniKrux." } }, 403) : json(auditSize);
      if (path === "/api/hub/me" && me) return json(me);
    }
    throw new Error(`Unexpected request to ${path}`);
  }));
}

function show() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false }, mutations: { retry: false } } });
  render(<><SettingsView tab="clusters" kinds={KINDS.kinds} /><SettingsView tab="cloud-accounts" kinds={KINDS.kinds} /></>, client);
  return client;
}

async function openConnect(user: ReturnType<typeof userEvent.setup>) {
  await user.click(await screen.findByRole("button", { name: /^Connect/ }));
  return within(await screen.findByRole("dialog"));
}

async function enterAwsCredentials(user: ReturnType<typeof userEvent.setup>, form: ReturnType<typeof within>) {
  await user.selectOptions(form.getByRole("combobox", { name: /provider/i }), form.getByRole("option", { name: "AWS account" }));
  await user.click(form.getByRole("radio", { name: "Enter credentials" }));
  fireEvent.change(form.getByLabelText(/Access key ID/i), { target: { value: "AKIA0123456789ABCDEF" } });
  fireEvent.change(form.getByRole("textbox", { name: /Regions/i }), { target: { value: "us-east-1, us-west-2" } });
  return form.getByLabelText(/^Secret access key/i) as HTMLInputElement;
}

const asAuditor = () => grantsFixture.current.push({ app: "omnikrux", role: "auditor", scope: {} });

beforeEach(() => {
  grantsFixture.current.push({ app: "omnikrux", role: "admin", scope: {} }); // the hub cards: Security, cloud accounts, channels
  serve();
});
afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
  sessionStorage.clear();
});

it("logins show found, missing and notes, and Windows Azure offers entered credentials", async () => {
  serve();
  show();
  expect(await screen.findByText("Login found.")).toBeTruthy();
  expect(within(screen.getByRole("list", { name: "CLI logins" })).getByText("gcloud").closest("[role=listitem]")!.textContent).toMatch(/No login yet\.Not found/);
  expect(screen.getByText(windowsNote)).toBeTruthy();

  const user = userEvent.setup();
  const form = await openConnect(user);
  const provider = form.getByRole("combobox", { name: /provider/i });
  await user.selectOptions(provider, form.getByRole("option", { name: "Azure subscription" }));
  expect(form.getByRole<HTMLInputElement>("radio", { name: /^Use my Azure CLI login/ }).disabled).toBe(true);
  expect(form.getByText(windowsNote)).toBeTruthy();
  await user.click(form.getByRole("radio", { name: "Enter credentials" }));
  expect(form.getByLabelText<HTMLInputElement>(/^Client secret/i).type).toBe("password");

  await user.selectOptions(provider, form.getByRole("option", { name: "Google Cloud project" }));
  expect(form.getByRole<HTMLInputElement>("radio", { name: /Use my gcloud login/i }).disabled).toBe(true);
  expect(form.getByText(/No gcloud login is available/i)).toBeTruthy();
});

it("connect with CLI login sends only the selected provider and source fields", async () => {
  const post = vi.fn((path: string, init: RequestInit) => {
    expect(path).toBe("/api/cloud/accounts");
    expect(init.method).toBe("POST");
    return json(account, 201);
  });
  serve({ write: post });
  show();
  await screen.findByText("Login found.");
  const user = userEvent.setup();
  const form = await openConnect(user);
  const secret = await enterAwsCredentials(user, form);
  fireEvent.change(secret, { target: { value: fixtureSecret("Unused") } });
  await user.click(form.getByRole("radio", { name: "Use my AWS CLI login" }));
  await user.selectOptions(form.getByRole("combobox", { name: /Profile/i }), "engineering");
  const regions = form.getByRole("textbox", { name: /Regions/i });
  await user.clear(regions);
  await user.type(regions, "us-east-1, us-west-2");
  await user.click(form.getByRole("button", { name: "Connect" }));

  await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
  expect(post).toHaveBeenCalledTimes(1);
  expect(readBody(post.mock.calls[0][1])).toEqual({
    provider: "aws", source: "cli", profile: "engineering", regions: ["us-east-1", "us-west-2"],
  });
});

function cacheSnapshot(client: QueryClient) {
  return JSON.stringify({
    queries: client.getQueryCache().getAll().map(({ queryKey, state, meta }) => ({ queryKey, state, meta })),
    mutations: client.getMutationCache().getAll().map(({ options, state }) => ({ options, state })),
  }, (_key, value: unknown) => value instanceof Error ? { name: value.name, message: value.message } : value);
}

function browserStorage() {
  return [localStorage, sessionStorage].flatMap(storage => Array.from({ length: storage.length }, (_, index) => {
    const key = storage.key(index)!;
    return [key, storage.getItem(key)];
  }));
}

it("entered secrets clear while checking, after refusal and success, and on close without reaching caches or storage", async () => {
  const rejected = fixtureSecret("Rejected");
  const accepted = fixtureSecret("Accepted");
  const abandoned = fixtureSecret("Abandoned");
  const replies: Array<(response: Response) => void> = [];
  const post = vi.fn((path: string, init: RequestInit) => {
    expect(path).toBe("/api/cloud/accounts");
    expect(init.method).toBe("POST");
    return new Promise<Response>(resolve => replies.push(resolve));
  });
  serve({ write: post });
  const client = show();
  const writeStorage = vi.spyOn(Storage.prototype, "setItem");
  const user = userEvent.setup();
  const form = await openConnect(user);
  const secretField = await enterAwsCredentials(user, form);
  const submit = () => user.click(form.getByRole("button", { name: "Connect" }));
  const expectAbsent = (secret: string) => {
    expect(screen.queryAllByDisplayValue(secret)).toHaveLength(0);
    expect(document.body.textContent).not.toContain(secret);
    expect(cacheSnapshot(client)).not.toContain(secret);
    expect(JSON.stringify(browserStorage())).not.toContain(secret);
    expect(JSON.stringify(writeStorage.mock.calls)).not.toContain(secret);
  };
  const expectNotStored = (secret: string) => { // the field keeps its text while the check runs (ops-R10); nothing else may
    expect(cacheSnapshot(client)).not.toContain(secret);
    expect(JSON.stringify(browserStorage())).not.toContain(secret);
    expect(JSON.stringify(writeStorage.mock.calls)).not.toContain(secret);
  };
  expect(secretField.type).toBe("password");
  expect(secretField.autocomplete).toBe("off");
  expect(form.getByText("Stored encrypted with the console's key and never sent back to the browser.")).toBeTruthy();

  fireEvent.change(secretField, { target: { value: rejected } });
  expect(cacheSnapshot(client)).not.toContain(rejected);
  await submit();
  expect(await form.findByText("Checking the login…")).toBeTruthy();
  expectNotStored(rejected);
  const refusal = "The selected account credentials were refused.";
  await act(async () => replies[0](json({ detail: refusal }, 422)));
  expect(await form.findByText(refusal)).toBeTruthy();
  const retryField = form.getByLabelText<HTMLInputElement>(/^Secret access key/i);
  expect(retryField.value).toBe(rejected); // a refusal keeps what was typed so it can be fixed (ops-R10), never in storage
  expect(cacheSnapshot(client)).not.toContain(rejected);
  expect(JSON.stringify(browserStorage())).not.toContain(rejected);

  fireEvent.change(retryField, { target: { value: accepted } });
  await submit();
  expect(await form.findByText("Checking the login…")).toBeTruthy();
  expectNotStored(accepted);
  await act(async () => replies[1](json({ ...account, source: "entered", profile: null, has_secret: true }, 201)));
  await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
  expectAbsent(rejected);
  expectAbsent(accepted);
  expect(post.mock.calls.map(([, init]) => readBody(init))).toEqual([rejected, accepted].map(secret => ({
    provider: "aws", source: "entered", access_key_id: "AKIA0123456789ABCDEF", secret_access_key: secret,
    regions: ["us-east-1", "us-west-2"],
  })));

  const cancelForm = await openConnect(user);
  fireEvent.change(await enterAwsCredentials(user, cancelForm), { target: { value: abandoned } });
  await user.click(cancelForm.queryByRole("button", { name: "Cancel" }) ?? cancelForm.getByRole("button", { name: "Close" }));
  await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
  expectAbsent(abandoned);
  const reopened = await openConnect(user);
  expect((await enterAwsCredentials(user, reopened)).value).toBe("");
  expect(post).toHaveBeenCalledTimes(2);
});

it("a Google Cloud key file is read without ever being shown, and is gone after a refusal", async () => {
  const key = JSON.stringify({ type: "service_account", private_key: fixtureSecret("GcpKey") });
  const replies: Array<(response: Response) => void> = [];
  const post = vi.fn((_path: string, _init: RequestInit) => new Promise<Response>(resolve => replies.push(resolve)));
  serve({ write: post });
  const client = show();
  const user = userEvent.setup();
  const form = await openConnect(user);
  await user.selectOptions(form.getByRole("combobox", { name: /provider/i }), form.getByRole("option", { name: "Google Cloud project" }));
  fireEvent.change(form.getByLabelText(/Project ID/i), { target: { value: "fixture-project" } });
  const picker = form.getByLabelText<HTMLInputElement>("Choose key file");
  expect(picker.type).toBe("file");
  await user.upload(picker, new File([key], "fixture-key.json", { type: "application/json" }));
  expect(await form.findByText(`Key loaded from fixture-key.json (${key.length} bytes)`)).toBeTruthy();
  expect(picker.value).toBe("");
  expect(document.body.textContent).not.toContain(fixtureSecret("GcpKey"));
  expect(screen.queryAllByDisplayValue(key)).toHaveLength(0);
  await user.click(form.getByRole("button", { name: "Connect" }));
  await act(async () => replies[0](json({ detail: "The key was refused." }, 422)));
  expect(await form.findByText("The key was refused.")).toBeTruthy();
  expect(form.queryByText(/Key loaded from/)).toBeTruthy(); // kept after a refusal (ops-R10)
  expect(readBody(post.mock.calls[0][1])).toEqual({
    provider: "gcp", source: "entered", project_id: "fixture-project", service_account_key: key,
  });
  expect(cacheSnapshot(client)).not.toContain(fixtureSecret("GcpKey"));
  expect(JSON.stringify(browserStorage())).not.toContain(fixtureSecret("GcpKey"));
});

it("a pasted Oracle Cloud key is masked until shown and cleared when the dialog closes", async () => {
  const pem = `-----BEGIN PRIVATE KEY-----
${fixtureSecret("OciKey")}
-----END PRIVATE KEY-----`;
  show();
  const user = userEvent.setup();
  const form = await openConnect(user);
  await user.selectOptions(form.getByRole("combobox", { name: /provider/i }), form.getByRole("option", { name: "Oracle Cloud tenancy" }));
  const pasted = form.getByLabelText<HTMLTextAreaElement>("Or paste the key");
  expect(pasted.dataset.masked).toBe("true");
  fireEvent.change(pasted, { target: { value: pem } });
  const reveal = form.getByRole("button", { name: "Show key" });
  expect(reveal.getAttribute("aria-pressed")).toBe("false");
  await user.click(reveal);
  expect(pasted.dataset.masked).toBe("false");
  await user.click(form.getByRole("button", { name: "Cancel" }));
  await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
  const reopened = await openConnect(user);
  await user.selectOptions(reopened.getByRole("combobox", { name: /provider/i }), reopened.getByRole("option", { name: "Oracle Cloud tenancy" }));
  const again = reopened.getByLabelText<HTMLTextAreaElement>("Or paste the key");
  expect(again.value).toBe("");
  expect(again.dataset.masked).toBe("true");
});

it("a held enter in the pasted key still types new lines", async () => {
  show();
  const user = userEvent.setup();
  const form = await openConnect(user);
  await user.selectOptions(form.getByRole("combobox", { name: /provider/i }), form.getByRole("option", { name: "Oracle Cloud tenancy" }));
  const pasted = form.getByLabelText<HTMLTextAreaElement>("Or paste the key");
  // Not a review: the connect dialog keeps its keys as they were.
  expect(fireEvent.keyDown(pasted, { key: "Enter", repeat: true })).toBe(true);
  expect(fireEvent.keyDown(pasted, { key: "Enter", ctrlKey: true })).toBe(true);
});

it("connect conflict stays in the dialog in the server's words", async () => {
  const detail = "This AWS account is already connected.";
  serve({ write: () => json({ detail }, 409) });
  show();
  await screen.findByText("Login found.");
  const user = userEvent.setup();
  const form = await openConnect(user);
  const secret = await enterAwsCredentials(user, form);
  fireEvent.change(secret, { target: { value: fixtureSecret("Duplicate") } });
  await user.click(form.getByRole("button", { name: "Connect" }));
  expect(await form.findByText(detail)).toBeTruthy();
  expect(form.getByRole("button", { name: "Connect" })).toBeTruthy();
});

const multilineCases: {
  option: string; fields: Record<string, string>; secretLabel: string; secret: string; body: AccountIn;
}[] = [
  {
    option: "Google Cloud project", fields: { "Project ID": "engineering-dev" },
    secretLabel: "Service account key JSON", secret: '{\n  "private_key": "fixture"\n}',
    body: { provider: "gcp", source: "entered", project_id: "engineering-dev", service_account_key: '{\n  "private_key": "fixture"\n}' },
  },
  {
    option: "Oracle Cloud tenancy", fields: {
      "Tenancy OCID": "ocid1.tenancy.oc1..fixture", "User OCID": "ocid1.user.oc1..fixture",
      Fingerprint: "aa:bb:cc", Regions: "us-ashburn-1", "Passphrase (optional)": "fixture passphrase",
    },
    secretLabel: "Private key (PEM)", secret: "-----BEGIN PRIVATE KEY-----\nfixture\n-----END PRIVATE KEY-----\n",
    body: {
      provider: "oci", source: "entered", tenancy_ocid: "ocid1.tenancy.oc1..fixture", user_ocid: "ocid1.user.oc1..fixture",
      fingerprint: "aa:bb:cc", regions: ["us-ashburn-1"], passphrase: "fixture passphrase",
      private_key: "-----BEGIN PRIVATE KEY-----\nfixture\n-----END PRIVATE KEY-----\n",
    },
  },
];

it.each(multilineCases)("connect preserves line breaks for $option", async ({ option, fields, secretLabel, secret, body }) => {
  const post = vi.fn((path: string, init: RequestInit) => {
    expect(path).toBe("/api/cloud/accounts");
    expect(init.method).toBe("POST");
    return json({ detail: "Credentials refused." }, 422);
  });
  serve({ write: post });
  show();
  const user = userEvent.setup();
  const form = await openConnect(user);
  await user.selectOptions(form.getByRole("combobox", { name: "Provider" }), form.getByRole("option", { name: option }));
  for (const [label, value] of Object.entries(fields)) {
    fireEvent.change(form.getByLabelText(label, { exact: false }), { target: { value } });
  }
  const key = within(form.getByRole("group", { name: secretLabel }));
  const input = key.getByRole<HTMLTextAreaElement>("textbox", { name: "Or paste the key" });
  expect(input.dataset.masked).toBe("true");
  expect(input.autocomplete).toBe("off");
  expect(input.getAttribute("spellcheck")).toBe("false");
  fireEvent.change(input, { target: { value: secret } });
  await user.click(form.getByRole("button", { name: "Connect" }));
  expect(await form.findByText("Credentials refused.")).toBeTruthy();
  expect(input.value).toBe(secret);
  expect(post).toHaveBeenCalledTimes(1);
  expect(readBody(post.mock.calls[0][1])).toEqual(body);
});

it("remove account confirms with its added cluster count", async () => {
  serve({ accounts: [account] });
  show();
  const user = userEvent.setup();
  await viaMenu(user, "Engineering", "Remove");
  const dialog = within(await screen.findByRole("alertdialog"));
  expect(dialog.getByText(/Remove the AWS account Engineering\?/i)).toBeTruthy();
  expect(dialog.getByText(/Its 2 clusters leave OmniKrux too\./)).toBeTruthy();
  expect(dialog.getByText(/forgets this account's resources.*Nothing changes in AWS\./)).toBeTruthy();
  expect(screen.getAllByText("AWS", { selector: "span[title]" })).toHaveLength(2);
  expect(screen.queryByText("EKS")).toBeNull();
});

it("removing an account replaces a pending initial cluster read and moves focus to Cloud accounts", async () => {
  const cluster = { ...fileCluster, source: "cloud", server: null, provider: "eks", cloud: {
    account_id: account.id, account_name: account.name, resource_id: "fixture-resource",
  } } satisfies Cluster;
  const reads: Array<(response: Response) => void> = [];
  const clusters = vi.fn(() => new Promise<Response>(resolve => { reads.push(resolve); }));
  const accounts = [account];
  const remove = vi.fn((path: string, init: RequestInit) => {
    expect(path).toBe(`/api/cloud/accounts/${account.id}`);
    expect(init.method).toBe("DELETE");
    accounts.length = 0;
    return new Response(null, { status: 204 });
  });
  serve({ accounts, clusters, write: remove });
  const client = show();
  const user = userEvent.setup();
  const trigger = await screen.findByRole("button", { name: `More for ${account.name}` });
  const openRemove = async () => { await user.click(trigger); await user.click(await screen.findByRole("menuitem", { name: "Remove" })); };
  await openRemove();
  await user.click(within(screen.getByRole("alertdialog")).getByRole("button", { name: "Cancel" }));
  expect(document.activeElement).toBe(trigger);

  await openRemove();
  await user.click(within(screen.getByRole("alertdialog")).getByRole("button", { name: "Remove" }));
  expect(await screen.findByText(/No cloud accounts yet\./)).toBeTruthy();
  expect(remove).toHaveBeenCalledTimes(1);
  expect(clusters).toHaveBeenCalledTimes(2);
  expect(document.activeElement).toBe(screen.getByRole("group", { name: "Cloud accounts" }));

  await act(async () => reads[0](json([cluster])));
  expect(client.getQueryData(CLUSTERS_QUERY_KEY)).toBeUndefined();
  await act(async () => reads[1](json([])));
  expect(await screen.findByText("No clusters in OmniKrux yet.")).toBeTruthy();
  expect(client.getQueryData(CLUSTERS_QUERY_KEY)).toEqual([]);
});

it("remove file cluster says it comes back and initially focuses Cancel", async () => {
  serve({ clusters: [fileCluster] });
  show();
  const user = userEvent.setup();
  await viaMenu(user, "Local East", "Remove");
  const dialog = within(await screen.findByRole("alertdialog"));
  expect(dialog.getByText(/Remove Local East from OmniKrux\?/)).toBeTruthy();
  expect(dialog.getByText("kubeconfig file · Context local-east")).toBeTruthy();
  expect(dialog.getByText(/comes back on the next start unless you remove its context/)).toBeTruthy();
  expect(document.activeElement).toBe(dialog.getByRole("button", { name: "Cancel" }));
});

it("identifies the uploaded kubeconfig when cluster names and contexts match", async () => {
  const upload = { ...fileCluster, id: "c2", source: "upload", server: "https://upload.invalid" } satisfies Cluster;
  serve({ clusters: [fileCluster, upload] });
  show();
  const user = userEvent.setup();
  const list = within(await screen.findByRole("list", { name: "Clusters in OmniKrux" }));
  const uploaded = list.getByText(/uploaded kubeconfig/).closest<HTMLElement>("[role=listitem]")!;
  await viaMenu(user, "Local East", "Remove", within(uploaded));
  const confirmation = within(screen.getByRole("alertdialog", { name: "Remove Local East from OmniKrux?" }));
  expect(confirmation.getByText("uploaded kubeconfig · Context local-east")).toBeTruthy();
  expect(confirmation.queryByText(/comes back on the next start/)).toBeNull();
});

it("identifies the chosen account and region when cloud clusters share a name", async () => {
  const east = { ...fileCluster, source: "cloud", name: "Production", provider: "eks", region: "us-east-1", server: null,
    cloud: { account_id: "east", account_name: "East team", resource_id: "fixture-east" } } satisfies Cluster;
  const west = { ...east, id: "c2", region: "us-west-2",
    cloud: { account_id: "west", account_name: "West team", resource_id: "fixture-west" } } satisfies Cluster;
  serve({ clusters: [east, west] });
  show();
  const user = userEvent.setup();
  const list = within(await screen.findByRole("list", { name: "Clusters in OmniKrux" }));
  const westRow = list.getByText("West team · us-west-2").closest<HTMLElement>("[role=listitem]")!;
  await viaMenu(user, "Production", "Remove", within(westRow));
  const confirmation = within(screen.getByRole("alertdialog", { name: "Remove Production from OmniKrux?" }));
  expect(confirmation.getByText("West team · us-west-2")).toBeTruthy();
  expect(confirmation.queryByText("East team · us-east-1")).toBeNull();
});

it("evicts the removed cluster from the shared cache before the next registry response", async () => {
  let registryRefresh: ((response: Response) => void) | undefined;
  const clusters = vi.fn<() => Response | Promise<Response>>();
  clusters.mockImplementationOnce(() => json([fileCluster])).mockImplementation(() => new Promise(resolve => { registryRefresh = resolve; }));
  const remove = vi.fn((path: string, init: RequestInit) => {
    expect(path).toBe(`/api/clusters/${fileCluster.id}`);
    expect(init.method).toBe("DELETE");
    return new Response(null, { status: 204 });
  });
  serve({ clusters, write: remove });
  const client = show();
  const user = userEvent.setup();
  await viaMenu(user, fileCluster.name, "Remove");
  const dialog = within(await screen.findByRole("alertdialog"));
  await user.click(dialog.getByRole("button", { name: "Remove" }));
  expect(await screen.findByText("No clusters in OmniKrux yet.")).toBeTruthy();
  expect(client.getQueryData(CLUSTERS_QUERY_KEY)).toEqual([]);
  expect(remove).toHaveBeenCalledTimes(1);
  expect(document.activeElement).toBe(screen.getByRole("group", { name: "Clusters" }));
  expect(registryRefresh).toBeTypeOf("function");
  await act(async () => registryRefresh?.(json([])));
});

it("the removal review lists what each app keeps on the cluster", async () => {
  vi.stubGlobal("fetch", vi.fn(async (path: string, init: RequestInit = {}) => {
    if (path === "/api/cloud/logins") return json(logins);
    if (path === "/api/cloud/accounts" || path === "/api/cloud/discovered") return json([]);
    if (path === "/api/clusters") return json([fileCluster]);
    if (path === "/api/settings") return json(envSettings);
    if (path === `/api/clusters/${fileCluster.id}/uses` && !init.method) return json({ uses: [{ app: "monitoring", title: "Monitoring", items: [{ kind: "project", name: "Shop", detail: "2 sources" }] }], unanswered: [] });
    throw new Error(`Unexpected request to ${path}`);
  }));
  show();
  const user = userEvent.setup();
  await viaMenu(user, fileCluster.name, "Remove");
  const dialog = within(await screen.findByRole("alertdialog"));
  expect(await dialog.findByText("Monitoring uses this cluster:")).toBeTruthy();
  expect(dialog.getByText("project Shop: 2 sources")).toBeTruthy();
});

it("the removal review says which apps could not be checked", async () => {
  vi.stubGlobal("fetch", vi.fn(async (path: string, init: RequestInit = {}) => {
    if (path === "/api/cloud/logins") return json(logins);
    if (path === "/api/cloud/accounts" || path === "/api/cloud/discovered") return json([]);
    if (path === "/api/clusters") return json([fileCluster]);
    if (path === "/api/settings") return json(envSettings);
    if (path === `/api/clusters/${fileCluster.id}/uses` && !init.method) return json({ uses: [], unanswered: ["monitoring"] });
    throw new Error(`Unexpected request to ${path}`);
  }));
  show();
  const user = userEvent.setup();
  await viaMenu(user, fileCluster.name, "Remove");
  const dialog = within(await screen.findByRole("alertdialog"));
  expect(await dialog.findByText("Could not check Monitoring, so it may use this cluster too.")).toBeTruthy();
});

it("the removal review is unchanged when no app uses the cluster", async () => {
  vi.stubGlobal("fetch", vi.fn(async (path: string, init: RequestInit = {}) => {
    if (path === "/api/cloud/logins") return json(logins);
    if (path === "/api/cloud/accounts" || path === "/api/cloud/discovered") return json([]);
    if (path === "/api/clusters") return json([fileCluster]);
    if (path === "/api/settings") return json(envSettings);
    if (path === `/api/clusters/${fileCluster.id}/uses` && !init.method) return json({ uses: [], unanswered: [] });
    throw new Error(`Unexpected request to ${path}`);
  }));
  show();
  const user = userEvent.setup();
  await viaMenu(user, fileCluster.name, "Remove");
  const dialog = within(await screen.findByRole("alertdialog"));
  expect(dialog.getByText(/This doesn't change the cluster/)).toBeTruthy();
  await waitFor(() => expect(dialog.queryByText(/uses this cluster|Could not check/)).toBeNull());
});

it("import kubeconfig shows the server's conflict message", async () => {
  const detail = "The kubeconfig already has a different cluster with that context.";
  const kubeconfig = "apiVersion: v1\nkind: Config\n";
  const post = vi.fn((path: string, init: RequestInit) => {
    expect(path).toBe("/api/clusters/kubeconfig");
    expect(init.method).toBe("POST");
    expect(readBody(init)).toEqual({ kubeconfig });
    return json({ detail }, 409);
  });
  serve({ write: post });
  show();
  const user = userEvent.setup();
  await user.click(await screen.findByText("Add from a kubeconfig"));
  const paste = await screen.findByRole("textbox", { name: /paste|kubeconfig/i });
  await user.click(paste);
  await user.paste(kubeconfig);
  await user.click(screen.getByRole("button", { name: /^(Add|Import)(?: clusters| kubeconfig)?$/i }));
  expect(await screen.findByText(detail)).toBeTruthy();
  expect(post).toHaveBeenCalledTimes(1);
  // The pasted text stays only while the import is open, so it can be corrected.
  expect((paste as HTMLTextAreaElement).value).toBe(kubeconfig);
  await user.click(screen.getByText("Add from a kubeconfig"));
  await user.click(screen.getByText("Add from a kubeconfig"));
  expect((screen.getByRole("textbox", { name: /paste|kubeconfig/i }) as HTMLTextAreaElement).value).toBe("");
  expect(screen.queryByText(detail)).toBeNull();
});

it("an import that finishes after its panel was closed leaves no Added line behind", async () => {
  let finish!: (r: Response) => void;
  serve({ write: () => new Promise<Response>(resolve => { finish = resolve; }) });
  show();
  const user = userEvent.setup();
  await user.click(await screen.findByText("Add from a kubeconfig"));
  await user.click(await screen.findByRole("textbox", { name: /paste|kubeconfig/i }));
  await user.paste("apiVersion: v1\nkind: Config\n");
  await user.click(screen.getByRole("button", { name: "Import kubeconfig" }));
  await user.click(screen.getByText("Add from a kubeconfig")); // close while it runs
  await act(async () => { finish(json([fileCluster])); });
  await user.click(screen.getByText("Add from a kubeconfig")); // reopen
  expect(screen.queryByText(/^Added /)).toBeNull();
  expect(screen.getByRole("button", { name: "Import kubeconfig" }).hasAttribute("disabled")).toBe(true); // nothing pasted: not stuck busy
});

it.each([
  [envSettings, /Secrets are encrypted with the key from OMNIKRUX_SECRET_KEY/],
  [fileSettings, /Secrets are encrypted with the key in \/data\/fixture\.key, created on first start/],
] as const)("encryption section names the key source %#", async (settings, copy) => {
  serve({ settings });
  render(<SettingsView tab="encryption" kinds={KINDS.kinds} />);
  await waitFor(() => expect(document.body.textContent).toMatch(copy));
});

it.each([
  [0, /1,234 records, about 3 MB of text\. Records are kept for ever\./],
  [365, /Finished records older than 365 days are deleted once a day/],
] as const)("the audit log section shows its size and how long it keeps records %#", async (keep_days, copy) => {
  asAuditor();
  serve({ auditSize: { records: 1234, bytes: 3 * 1024 ** 2, keep_days } });
  render(<SettingsView tab="audit" kinds={KINDS.kinds} />);
  await waitFor(() => expect(within(document.getElementById("audit-log")!).getByText(copy)).toBeTruthy());
});

it("audit retention set in the environment is shown and cannot be changed here", async () => {
  asAuditor();
  serve({ auditSize: { records: 2, bytes: 100, keep_days: 120, keep_source: "environment" } });
  render(<SettingsView tab="audit" kinds={KINDS.kinds} />);
  const section = within(document.getElementById("audit-log")!);
  await waitFor(() => expect(section.getByText(/Set by OMNIKRUX_AUDIT_KEEP_DAYS in the environment/)).toBeTruthy());
  expect(section.queryByRole("button", { name: "Save retention" })).toBeNull();
});

it("an auditor sees the audit log size but no retention form, and others see no card", async () => {
  asAuditor();
  const me = { user: { id: "u", kind: "user", name: "Ana", email: null, method: "sso", actor: "Ana" }, grants: [{ app: "omnikrux", role: "auditor", scope: {} }] };
  serve({ auditSize: { records: 2, bytes: 100, keep_days: 400 }, me });
  const { unmount } = render(<SettingsView tab="audit" kinds={KINDS.kinds} />);
  const section = within(document.getElementById("audit-log")!);
  await waitFor(() => expect(section.getByText(/Finished records older than 400 days/)).toBeTruthy());
  expect(section.queryByRole("button", { name: "Save retention" })).toBeNull();
  unmount();
  grantsFixture.current.pop();
  serve({ auditRefused: true, me: { ...me, grants: [] } });
  render(<SettingsView tab="audit" kinds={KINDS.kinds} />);
  await waitFor(() => expect(document.getElementById("audit-log")).toBeNull());
});

it("saves audit retention: at least 90 days or for ever", async () => {
  asAuditor();
  const user = userEvent.setup();
  const put = vi.fn((_path: string, init: RequestInit) => {
    const { days } = readBody(init) as { days: number };
    return json({ records: 3, bytes: 100, keep_days: days, keep_source: "settings" });
  });
  serve({ auditSize: { records: 2, bytes: 100, keep_days: 400, keep_source: "default" }, write: put });
  render(<SettingsView tab="audit" kinds={KINDS.kinds} />);
  const section = within(document.getElementById("audit-log")!);
  const field = await section.findByRole("spinbutton", { name: "Days to keep finished records" });
  expect((field as HTMLInputElement).value).toBe("400");
  fireEvent.change(field, { target: { value: "30" } });
  await user.click(section.getByRole("button", { name: "Save retention" }));
  expect(section.getByRole("alert").textContent).toBe("Enter a whole number of days between 90 and 36,500, or choose for ever.");
  expect(put).not.toHaveBeenCalled();
  fireEvent.change(field, { target: { value: "90" } });
  await user.click(section.getByRole("button", { name: "Save retention" }));
  // Lowering retention deletes records, so the first Save only asks.
  expect(section.getByText(/older than 90 days will be deleted at the next clean up/)).toBeTruthy();
  expect(put).not.toHaveBeenCalled();
  await user.click(section.getByRole("button", { name: "Delete older records and save" }));
  await waitFor(() => expect(section.getByText(/older than 90 days are deleted/)).toBeTruthy());
  expect(put.mock.calls[0][0]).toBe("/api/audit/keep");
  await user.click(section.getByRole("radio", { name: "For ever" }));
  await user.click(section.getByRole("button", { name: "Save retention" }));
  await waitFor(() => expect(readBody(put.mock.calls[1][1])).toEqual({ days: 0 }));
  expect(await section.findByText(/Records are kept for ever/)).toBeTruthy();
});

it("names a bad region before sending, and keeps the typed secret", async () => {
  const post = vi.fn(() => new Response(null, { status: 500 }));
  serve({ accounts: [account], write: post });
  show();
  const user = userEvent.setup();
  expect(await screen.findByText(new RegExp(`Regions: ${account.regions.join(", ")}`))).toBeTruthy();
  const form = await openConnect(user);
  const secret = await enterAwsCredentials(user, form);
  fireEvent.change(secret, { target: { value: "fixture-secret" } });
  fireEvent.change(form.getByRole("textbox", { name: /Regions/i }), { target: { value: "US East" } });
  await user.click(form.getByRole("button", { name: "Connect" }));
  expect(await form.findByText(/US East is not an AWS region name/)).toBeTruthy();
  expect(secret.value).toBe("fixture-secret");
  expect(post).not.toHaveBeenCalled();
});

it("edits an account's name and regions in place, and only entered accounts can replace keys", async () => {
  const sent: Array<{ path: string; method?: string; body: unknown }> = [];
  serve({ accounts: [account], write: (path, init) => { sent.push({ path, method: init.method, body: readBody(init) }); return json({ ...account, name: "Platform" }); } });
  show();
  const user = userEvent.setup();
  await viaMenu(user, "Engineering", "Edit");
  const form = within(await screen.findByRole("dialog"));
  expect(form.queryByRole("button", { name: /Replace keys/ })).toBeNull();
  await user.clear(form.getByLabelText("Name"));
  await user.type(form.getByLabelText("Name"), "Platform");
  await user.clear(form.getByLabelText(/^Regions/));
  await user.type(form.getByLabelText(/^Regions/), "eu-west-1");
  await user.click(form.getByRole("button", { name: "Save" }));
  expect(await form.findByText("Saved.")).toBeTruthy();
  expect(screen.getByRole("heading", { name: "Edit Platform" })).toBeTruthy(); // the title follows the saved name
  expect(sent).toEqual([{ path: `/api/cloud/accounts/${account.id}`, method: "PATCH", body: { name: "Platform", regions: ["eu-west-1"] } }]);
});

it("replaces keys with the entered fields, keeps the old ones on a refusal and never keeps the new secret on screen", async () => {
  const entered = { ...account, source: "entered", has_secret: true } satisfies CloudAccount;
  const secret = fixtureSecret("Replace");
  let answer = new Response(JSON.stringify({ detail: { code: "CHECK_FAILED", message: "AWS refused the new keys." } }), { status: 422, headers: { "Content-Type": "application/json" } });
  const sent: unknown[] = [];
  serve({ accounts: [entered], write: (path, init) => { expect(path).toBe(`/api/cloud/accounts/${entered.id}/keys`); expect(init.method).toBe("PUT"); sent.push(readBody(init)); return answer; } });
  show();
  const user = userEvent.setup();
  await viaMenu(user, "Engineering", "Edit");
  const form = within(await screen.findByRole("dialog"));
  await user.click(form.getByRole("button", { name: /Replace keys/ }));
  expect(document.activeElement).toBe(form.getByLabelText(/Access key ID/i)); // the button is gone, the first field has the focus
  fireEvent.change(form.getByLabelText(/Access key ID/i), { target: { value: "AKIA0123456789ABCDEF" } });
  fireEvent.change(form.getByLabelText(/^Secret access key/i), { target: { value: secret } });
  await user.click(within(form.getByRole("form", { name: "Replace keys" })).getByRole("button", { name: "Replace keys" }));
  expect(await form.findByText(/AWS refused the new keys/)).toBeTruthy();
  expect(sent).toEqual([{ provider: "aws", source: "entered", regions: entered.regions, access_key_id: "AKIA0123456789ABCDEF", secret_access_key: secret }]);
  expect((form.getByLabelText(/^Secret access key/i) as HTMLInputElement).value).toBe("");
  expect(document.body.innerHTML).not.toContain(secret);
  answer = json(entered);
  fireEvent.change(form.getByLabelText(/Access key ID/i), { target: { value: "AKIA0123456789ABCDEF" } });
  fireEvent.change(form.getByLabelText(/^Secret access key/i), { target: { value: secret } });
  await user.click(within(form.getByRole("form", { name: "Replace keys" })).getByRole("button", { name: "Replace keys" }));
  expect(await form.findByText("Keys replaced.")).toBeTruthy();
  // The form is gone: the focus stays in the dialog, so Escape still closes it.
  expect(document.activeElement).toBe(form.getByRole("button", { name: /Replace keys/ }));
  await user.keyboard("{Escape}");
  expect(screen.queryByRole("dialog")).toBeNull();
});

it("keeps an Oracle Customer Secret Key, shows only that it is set, and replaces or removes it", async () => {
  const oracle = { ...account, id: "oci-shop", provider: "oci", kube_provider: "oke", name: "Shop", source: "cli", regions: ["eu-frankfurt-1"] } satisfies CloudAccount;
  const secret = fixtureSecret("StateKey");
  const sent: Array<{ path: string; method?: string; body: unknown }> = [];
  let answer = new Response(JSON.stringify({ detail: { code: "invalid", message: "Check the access key and try again." } }), { status: 422, headers: { "Content-Type": "application/json" } });
  serve({ accounts: [oracle, account], write: (path, init) => { sent.push({ path, method: init.method, body: init.body ? readBody(init) : null }); return answer; } });
  show();
  const user = userEvent.setup();
  await viaMenu(user, "Engineering", "Edit");
  expect(within(await screen.findByRole("dialog")).queryByRole("region", { name: "Customer Secret Key" })).toBeNull(); // Oracle only
  await user.keyboard("{Escape}");
  await viaMenu(user, "Shop", "Edit");
  const form = within(await screen.findByRole("dialog"));
  expect(form.getByText("Needed only to keep OpenTofu state in an Oracle bucket.")).toBeTruthy();
  const key = within(form.getByRole("form", { name: "Customer Secret Key" }));
  fireEvent.change(key.getByLabelText("Customer Secret Key access key"), { target: { value: "0123456789abcdef0123" } });
  fireEvent.change(key.getByLabelText("Customer Secret Key secret"), { target: { value: secret } });
  expect((key.getByLabelText("Customer Secret Key secret") as HTMLInputElement).type).toBe("password");
  await user.click(key.getByRole("button", { name: "Save key" }));
  expect(await form.findByText("Check the access key and try again.")).toBeTruthy();
  expect((key.getByLabelText("Customer Secret Key secret") as HTMLInputElement).value).toBe(""); // never kept on screen
  answer = json({ ...oracle, has_state_key: true });
  fireEvent.change(key.getByLabelText("Customer Secret Key secret"), { target: { value: `${secret}\n` } });
  await user.click(key.getByRole("button", { name: "Save key" }));
  expect(await form.findByText("Customer Secret Key saved.")).toBeTruthy();
  expect(form.getByText("The key is set. It is never shown again.")).toBeTruthy();
  expect(form.queryByLabelText("Customer Secret Key secret")).toBeNull();
  expect(document.body.innerHTML).not.toContain(secret);
  await user.click(form.getByRole("button", { name: "Replace…" }));
  expect(form.getByLabelText("Customer Secret Key secret")).toBeTruthy();
  await user.click(form.getByRole("button", { name: "Keep the current key" }));
  answer = new Response(null, { status: 200 });
  await user.click(form.getByRole("button", { name: "Remove" }));
  expect(await form.findByText("Customer Secret Key removed.")).toBeTruthy();
  const path = `/api/cloud/accounts/${oracle.id}/state-key`;
  expect(sent).toEqual([
    { path, method: "PUT", body: { access_key_id: "0123456789abcdef0123", secret_key: secret } },
    { path, method: "PUT", body: { access_key_id: "0123456789abcdef0123", secret_key: secret } },
    { path, method: "DELETE", body: null },
  ]);
});

it("asks for a region before sending a blank list, and keeps the key pair together", async () => {
  const post = vi.fn(() => json(account));
  serve({ write: post });
  show();
  const user = userEvent.setup();
  const form = await openConnect(user);
  const secret = await enterAwsCredentials(user, form);
  fireEvent.change(secret, { target: { value: fixtureSecret("Regions") } });
  const regions = form.getByRole("textbox", { name: /Regions/i });
  expect(secret.compareDocumentPosition(regions) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  fireEvent.change(regions, { target: { value: " , , " } });
  await user.click(form.getByRole("button", { name: "Connect" }));
  expect(await form.findByText("Add at least one region, e.g. us-east-1.")).toBeTruthy();
  expect(post).not.toHaveBeenCalled();
});

it("opens the connect dialog with the provider Cloud's first page chose, and forgets the choice on close", async () => {
  askToConnect("hetzner");
  serve({});
  show();
  const user = userEvent.setup();
  const form = within(await screen.findByRole("dialog"));
  expect((form.getByRole("combobox", { name: "Provider" }) as HTMLSelectElement).value).toBe("hetzner");
  await user.click(form.getByRole("button", { name: "Cancel" }));
  expect(connectAsked()).toBeNull();
  expect(screen.queryByRole("dialog")).toBeNull();
});

it("ignores a stored choice that is not a provider, and a real choice is used once", async () => {
  sessionStorage.setItem("omnikrux.connect", "constructor");
  expect(connectAsked()).toBeNull();
  askToConnect("hetzner");
  serve({});
  show();
  await screen.findByRole("dialog");
  expect(connectAsked()).toBeNull();
});

it("after connecting from Cloud's first page, offers the way back to Cloud", async () => {
  askToConnect("hetzner");
  const post = vi.fn((_path: string, _init: RequestInit) => json({ ...account, provider: "hetzner" }, 201));
  serve({ write: post });
  show();
  const user = userEvent.setup();
  const form = within(await screen.findByRole("dialog"));
  fireEvent.change(form.getByLabelText("Project name", { exact: false }), { target: { value: "shop" } });
  fireEvent.change(form.getByLabelText("API token", { exact: false }), { target: { value: "t".repeat(64) } });
  await user.click(form.getByRole("button", { name: "Connect" }));
  await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
  expect(screen.getByRole("link", { name: "Back to Cloud" }).getAttribute("href")).toBe("#/infra");
});

it("connects a Hetzner project with an API token, no CLI choice and no regions", async () => {
  const post = vi.fn((_path: string, _init: RequestInit) => json({ detail: "Credentials refused." }, 422));
  serve({ write: post });
  show();
  const user = userEvent.setup();
  const form = await openConnect(user);
  await user.selectOptions(form.getByRole("combobox", { name: "Provider" }), form.getByRole("option", { name: "Hetzner project" }));
  expect(form.queryByRole("radio")).toBeNull();
  expect(form.getByText(/A Read token is enough to scan/)).toBeTruthy();
  fireEvent.change(form.getByLabelText("Project name", { exact: false }), { target: { value: "shop" } });
  const token = form.getByLabelText<HTMLInputElement>("API token", { exact: false });
  expect(token.type).toBe("password");
  fireEvent.change(token, { target: { value: "short" } });
  await user.click(form.getByRole("button", { name: "Connect" }));
  expect(form.getByText(/not a whole API token/)).toBeTruthy();
  expect(post).not.toHaveBeenCalled();
  fireEvent.change(token, { target: { value: "t".repeat(64) } });
  await user.click(form.getByRole("button", { name: "Connect" }));
  expect(await form.findByText("Credentials refused.")).toBeTruthy();
  expect(readBody(post.mock.calls[0][1])).toEqual({ provider: "hetzner", source: "entered", project: "shop", token: "t".repeat(64) });
  expect(token.value).toBe("t".repeat(64));
});

it("connects a DigitalOcean team with a token, and takes a Spaces key only whole", async () => {
  const post = vi.fn((_path: string, _init: RequestInit) => json({ detail: "Credentials refused." }, 422));
  serve({ write: post });
  show();
  const user = userEvent.setup();
  const form = await openConnect(user);
  await user.selectOptions(form.getByRole("combobox", { name: "Provider" }), form.getByRole("option", { name: "DigitalOcean team" }));
  expect(form.queryByRole("radio")).toBeNull();
  expect(form.getAllByText(/Read scopes are enough to scan/).length).toBeGreaterThan(0);
  fireEvent.change(form.getByLabelText("Team name", { exact: false }), { target: { value: "shop" } });
  fireEvent.change(form.getByLabelText("Personal access token", { exact: false }), { target: { value: "t".repeat(64) } });
  fireEvent.change(form.getByLabelText("Spaces access key", { exact: false }), { target: { value: "DO00KEY" } });
  await user.click(form.getByRole("button", { name: "Connect" }));
  expect(form.getByText(/both its access key and its secret key/)).toBeTruthy();
  expect(post).not.toHaveBeenCalled();
  fireEvent.change(form.getByLabelText("Spaces secret key", { exact: false }), { target: { value: "spaces-secret" } });
  await user.click(form.getByRole("button", { name: "Connect" }));
  expect(await form.findByText("Credentials refused.")).toBeTruthy();
  expect(readBody(post.mock.calls[0][1])).toEqual({ provider: "digitalocean", source: "entered", project: "shop",
    token: "t".repeat(64), spaces_access_key: "DO00KEY", spaces_secret_key: "spaces-secret" });
});

it("connects a Cloudflare account with its ID and a token, naming the permissions", async () => {
  const post = vi.fn((_path: string, _init: RequestInit) => json({ detail: "Credentials refused." }, 422));
  serve({ write: post });
  show();
  const user = userEvent.setup();
  const form = await openConnect(user);
  await user.selectOptions(form.getByRole("combobox", { name: "Provider" }), form.getByRole("option", { name: "Cloudflare account" }));
  expect(form.queryByRole("radio")).toBeNull();
  expect(form.getByText(/Zone Read, DNS Read/)).toBeTruthy();
  fireEvent.change(form.getByLabelText("Account ID", { exact: false }), { target: { value: "nope" } });
  fireEvent.change(form.getByLabelText("API token", { exact: false }), { target: { value: "t".repeat(40) } });
  await user.click(form.getByRole("button", { name: "Connect" }));
  expect(form.getAllByText(/32 letters and digits/).length).toBeGreaterThan(0);
  expect(post).not.toHaveBeenCalled();
  const id = "0123456789abcdef0123456789abcdef";
  fireEvent.change(form.getByLabelText("Account ID", { exact: false }), { target: { value: id } });
  fireEvent.change(form.getByLabelText("Name", { exact: false }), { target: { value: "Shop" } });
  await user.click(form.getByRole("button", { name: "Connect" }));
  expect(await form.findByText("Credentials refused.")).toBeTruthy();
  expect(readBody(post.mock.calls[0][1])).toEqual({ provider: "cloudflare", source: "entered", project: id, name: "Shop", token: "t".repeat(40) });
});

it("connects a Proxmox server with its address, token and own CA, never skipping the check", async () => {
  const post = vi.fn((_path: string, _init: RequestInit) => json({ detail: "Credentials refused." }, 422));
  serve({ write: post });
  show();
  const user = userEvent.setup();
  const form = await openConnect(user);
  await user.selectOptions(form.getByRole("combobox", { name: "Provider" }), form.getByRole("option", { name: "Proxmox server or cluster" }));
  expect(form.queryByRole("radio")).toBeNull();
  expect(form.queryByRole("checkbox")).toBeNull(); // no "skip certificate check"
  expect(form.getByText(/PVEAuditor is enough to scan/)).toBeTruthy();
  const fill = (label: RegExp, value: string) => fireEvent.change(form.getByLabelText(label), { target: { value } });
  fill(/^Address/, "https://pve.lan:8006");
  fill(/^Token ID/, "omnikrux");
  fill(/^Token secret/, "1".repeat(36));
  await user.click(form.getByRole("button", { name: "Connect" }));
  expect(form.getByText(/looks like user@realm!tokenname/)).toBeTruthy();
  expect(post).not.toHaveBeenCalled();
  fill(/^Token ID/, "omnikrux@pve!read");
  fill(/^CA certificate/, "-----BEGIN CERTIFICATE-----");
  await user.click(form.getByRole("button", { name: "Connect" }));
  expect(await form.findByText("Credentials refused.")).toBeTruthy();
  expect(readBody(post.mock.calls[0][1])).toEqual({ provider: "proxmox", source: "entered", endpoint: "https://pve.lan:8006",
    token_id: "omnikrux@pve!read", token: "1".repeat(36), ca_cert: "-----BEGIN CERTIFICATE-----" });
});

it("connects a vCenter with its address, user, password and own CA, never skipping the check", async () => {
  const post = vi.fn((_path: string, _init: RequestInit) => json({ detail: "Credentials refused." }, 422));
  serve({ write: post });
  show();
  const user = userEvent.setup();
  const form = await openConnect(user);
  await user.selectOptions(form.getByRole("combobox", { name: "Provider" }), form.getByRole("option", { name: "vCenter" }));
  expect(form.queryByRole("radio")).toBeNull();
  expect(form.queryByRole("checkbox")).toBeNull(); // no "skip certificate check"
  expect(form.getAllByText(/Read-only role on the vCenter/).length).toBeGreaterThan(0);
  const fill = (label: RegExp, value: string) => fireEvent.change(form.getByLabelText(label), { target: { value } });
  fill(/^Address/, "http://vc.lan");
  fill(/^User/, "omnikrux@vsphere.local");
  fill(/^Password/, "p");
  await user.click(form.getByRole("button", { name: "Connect" }));
  expect(form.getByText(/Give the address as https/)).toBeTruthy();
  expect(post).not.toHaveBeenCalled();
  fill(/^Address/, "https://vc.lan");
  fill(/^Password/, "p");
  fill(/^CA certificate/, "-----BEGIN CERTIFICATE-----");
  await user.click(form.getByRole("button", { name: "Connect" }));
  expect(await form.findByText("Credentials refused.")).toBeTruthy();
  expect(readBody(post.mock.calls[0][1])).toEqual({ provider: "vsphere", source: "entered", endpoint: "https://vc.lan",
    username: "omnikrux@vsphere.local", password: "p", ca_cert: "-----BEGIN CERTIFICATE-----" });
});

it("opens the page the address names, not the page the shell saw last", () => {
  // A click from another app renders the view with the previous page in its props before the shell reads the address.
  history.replaceState(null, "", "#/settings/look");
  render(<SettingsView tab="kubernetes" kinds={KINDS.kinds} />);
  expect(location.hash).toBe("#/settings/look");
});

it("says why a cluster could not be checked again", async () => {
  serve({
    clusters: [{ ...fileCluster, state: "error", message: "no route" } as Cluster],
    write: () => new Response(JSON.stringify({ detail: "The cluster did not answer." }), { status: 502 }),
  });
  show();
  fireEvent.click(await screen.findByRole("button", { name: "Check again" }));
  expect((await screen.findByRole("alert")).textContent).toBe("The cluster did not answer.");
});

it("a second press on a pinned row's actions button closes its menu", async () => {
  savePinned(localStorage, ["pods", "deployments.apps", "services"]);
  render(<SettingsView tab="kubernetes" kinds={KINDS.kinds} />);
  const u = userEvent.setup(); const more = screen.getByRole("button", { name: "Actions for Pods" });
  await u.click(more); expect(screen.getByRole("menu", { name: "Pods actions" })).toBeTruthy();
  await u.click(more); expect(screen.queryByRole("menu")).toBeNull();
});

it("a press on the actions button closes a menu the keyboard opened, without reopening it", async () => {
  savePinned(localStorage, ["pods", "deployments.apps", "services"]);
  render(<SettingsView tab="kubernetes" kinds={KINDS.kinds} />);
  const u = userEvent.setup(); const row = pinnedRow("Pods");
  act(() => row.focus()); fireEvent.keyDown(row, { key: "Enter" });
  expect(screen.getByRole("menu", { name: "Pods actions" })).toBeTruthy();
  await u.click(screen.getByRole("button", { name: "Actions for Pods" }));
  expect(screen.queryByRole("menu")).toBeNull();
});

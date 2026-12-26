import { onCallLine, type ViewData } from "../views/items";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { FOUR_COLUMNS } from "../testColumns";
import CalendarApp from "../CalendarApp";
import { instant } from "./bits";
import { readable } from "./WindowPanel";
import { grantsFixture } from "../../test/grants";
import { hubApp, hubFixture } from "../../test/hubApps";

const typeDate = (el: HTMLElement, text: string) => { fireEvent.change(el, { target: { value: text } }); fireEvent.blur(el); };
const zone = Intl.DateTimeFormat().resolvedOptions().timeZone;
// Shifts start at 09:00 local, whatever zone the tests run in.
const at = (local: string) => instant(local, zone).toISOString();
const person = (id: string, name: string, extra: object = {}) => ({ id, name, email: "", phone: "", pager: "", role: "", is_me: false, ...extra });
const shift = (id: string, person_id: string, name: string, role: string, from: string, to: string, override_of: string | null = null) =>
  ({ id, person_id, name, role, override_of, starts_at: at(from), ends_at: at(to), added_at: "2026-12-01T00:00:00Z" });
/** Maria's own days off, as the server gives them to Maria. */
const off = (id: string, start_date: string, end_date: string, extra: object = {}) =>
  ({ id, person_id: "p_maria", kind: "vacation", start_date, end_date, note: "", version: "v1", state: "approved", reason: "", decided_by: null, mine: true, ...extra });

let calls: { url: string; method: string; body?: Record<string, unknown> }[];
let windows: object[];
let rota: object[];
let people: object[];
let pto: object[];
let ptoRefusal = "";
let oncallFails = false;
let oncallCut = false;
let postHangs = false;
let ptoDeleteFails = false;
let shiftRefusals = 0;

beforeEach(() => {
  localStorage.clear();
  vi.useFakeTimers({ toFake: ["Date"] });
  vi.setSystemTime(instant("2026-12-23T12:00", zone));
  calls = [];
  windows = [];
  people = [
    person("p_maria", "Maria", { role: "SRE", is_me: true, email: "maria@example.com", phone: "+40 700 000 001", pager: "maria-pd", pto_days: 25, national_days: 10, approver: "Ana" }),
    person("p_andrei", "Andrei", { role: "Platform" }),
    person("p_elena", "Elena", { phone: "+40 700 000 003" }),
  ];
  // Maria is Primary for a week from Mon 09:00, Andrei Secondary for one day, Elena covers Maria's Wednesday.
  rota = [
    shift("m1", "p_maria", "Maria", "primary", "2026-12-21T09:00", "2026-12-28T09:00"),
    shift("m2", "p_maria", "Maria", "primary", "2026-12-28T09:00", "2027-01-11T09:00"),
    shift("a1", "p_andrei", "Andrei", "secondary", "2026-12-23T09:00", "2026-12-24T09:00"),
    shift("e1", "p_elena", "Elena", "primary", "2026-12-23T09:00", "2026-12-24T09:00", "m1"),
  ];
  pto = [];
  ptoRefusal = "";
  oncallFails = oncallCut = postHangs = ptoDeleteFails = false;
  shiftRefusals = 0;
  vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
    const method = init?.method ?? "GET";
    calls.push({ url, method, body: init?.body ? JSON.parse(String(init.body)) : undefined });
    const answer = (v: unknown) => ({ ok: true, status: 200, json: async () => v, text: async () => "" }) as Response;
    if (url.startsWith("/api/calendar/events?")) return answer({ calendars: [], events: [] });
    if (url === "/api/calendar/columns") return answer(FOUR_COLUMNS);
    if (url.startsWith("/api/calendar/tasks")) return answer({ tasks: [], labels: [] });
    if (url.startsWith("/api/calendar/windows/quiet")) return answer({ allowed: true, known: ["Shop"] });
    if (url.startsWith("/api/calendar/windows")) return answer(windows);
    if (url === "/api/calendar/oncall-settings") return answer({ handover: "09:00", pto_days: null, national_days: null });
    if (url === "/api/hub/me") return answer({ grants: grantsFixture.current });
    if (url === "/api/calendar/people" && method === "GET") return answer(people);
    if (url === "/api/calendar/pto" && method === "GET") return answer(pto);
    if (url.startsWith("/api/calendar/pto/") && method === "DELETE" && ptoDeleteFails) return { ok: false, status: 500, statusText: "", json: async () => ({ detail: { code: "server_down", message: "The days off could not be removed." } }), text: async () => "" } as Response;
    if (url === "/api/calendar/pto" && method === "POST" && ptoRefusal) return { ok: false, status: 422, json: async () => ({ detail: { code: "pto_overlap", message: ptoRefusal } }), text: async () => "" } as Response;
    if (url === "/api/calendar/oncall/m1" && method === "PUT") {
      if (shiftRefusals-- > 0) return { ok: false, status: 409, json: async () => ({ detail: { code: "changed", message: "This was changed by someone else since you opened it." } }), text: async () => "" } as Response;
      return answer(rota[0]);
    }
    if (url.startsWith("/api/calendar/oncall") && method === "GET") {
      if (oncallFails) return { ok: false, status: 500, statusText: "", json: async () => ({ detail: "The rota could not be read." }), text: async () => "" } as Response;
      return { ...answer(rota), headers: new Headers(oncallCut ? { "X-Truncated": "1" } : {}) } as Response;
    }
    if (url === "/api/calendar/pto" && method === "POST") return answer({ ...off("new", "", ""), ...JSON.parse(String(init!.body)), state: "requested" });
    if (postHangs && method === "POST" && url === "/api/calendar/oncall") return new Promise<Response>(() => {});
    if (url.startsWith("/api/calendar/checklists")) return answer([]);
    if (url.startsWith("/api/calendar/status")) return answer({ zone, dropped: [], reminder_problems: [] });
    if (url.startsWith("/api/calendar/channels")) return answer({ channels: [], default_id: null });
    return answer(method === "POST" && url === "/api/calendar/oncall" ? [] : {});
  }));
});
afterEach(() => { cleanup(); vi.unstubAllGlobals(); vi.useRealTimers(); });

async function open(tab = "On call") {
  render(<QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}><CalendarApp onOpenSettings={vi.fn()} /></QueryClientProvider>);
  const user = userEvent.setup({ advanceTimers: ms => vi.advanceTimersByTime(ms) });
  await user.click(screen.getByRole("tab", { name: tab }));
  return user;
}
const posted = (url: string) => calls.find(c => c.method === "POST" && c.url === url)?.body;
const bar = (name: RegExp) => screen.findByRole("button", { name });

describe("On call", () => {
  it("keeps Handover, People and PTO and Add shift in one group, so the head wraps them together", async () => {
    await open();
    const add = await screen.findByRole("button", { name: "Add shift" });
    expect(screen.getByRole("button", { name: "People and PTO" }).parentElement).toBe(add.parentElement);
    expect(screen.getAllByText(/^Handover /).map(e => e.parentElement)).toContain(add.parentElement);
  });

  it("says told first and told next only when Monitoring is installed", async () => {
    await open();
    await screen.findByText("On call now, Primary");
    expect(screen.getByText("told first")).toBeTruthy();
    expect(screen.getByText("told next")).toBeTruthy();
    cleanup();
    hubFixture.current = { hub: { version: "0.1.0" }, apps: [hubApp("kubernetes")], available: [] };
    await open();
    await screen.findByText("On call now, Primary");
    expect(screen.queryByText("told first")).toBeNull();
    expect(screen.queryByText("told next")).toBeNull();
  });

  it("shows the override as on call now and keeps the original shift", async () => {
    await open();
    const card = (await screen.findByText("On call now, Primary")).parentElement!;
    await waitFor(() => expect(within(card).getByText("Elena")).toBeTruthy());
    expect(within(card).getByText("Override")).toBeTruthy();
    expect(within(card).getByText(/Covering for Maria until Thu 09:00/)).toBeTruthy();
    expect(within(screen.getByText("On call now, Secondary").parentElement!).getByText("Andrei")).toBeTruthy();
    expect(await bar(/^Elena, Primary, covers Maria/)).toBeTruthy();
    expect(await bar(/^Maria, Primary, Mon 21 Dec 09:00 to Mon 28 Dec 09:00/)).toBeTruthy();
  });

  it("opens a shift's contacts from the keyboard and copies the phone", async () => {
    const user = await open();
    (await bar(/^Maria, Primary, Mon 21 Dec/)).focus();
    await user.keyboard("{Enter}");
    const pop = within(await screen.findByRole("dialog", { name: "Shift of Maria" }));
    expect(pop.getByText("maria@example.com")).toBeTruthy();
    await user.click(pop.getByRole("button", { name: "Copy phone of Maria" }));
    expect(await navigator.clipboard.readText()).toBe("+40 700 000 001");
    expect(await pop.findByText("Copied")).toBeTruthy();
    await user.keyboard("{Escape}");
    expect(screen.queryByRole("dialog", { name: "Shift of Maria" })).toBeNull();
  });

  it("overrides a shift from its popover", async () => {
    const user = await open();
    await user.click(await bar(/^Maria, Primary, Mon 21 Dec/));
    const pop = within(await screen.findByRole("dialog", { name: "Shift of Maria" }));
    await user.click(pop.getByRole("button", { name: "Override this shift" }));
    await user.click(pop.getByRole("button", { name: /Andrei/ }));
    await user.click(pop.getByRole("button", { name: "Add override" }));
    await waitFor(() => expect(posted("/api/calendar/oncall")).toBeTruthy());
    expect(posted("/api/calendar/oncall")).toMatchObject({ person_ids: ["p_andrei"], role: "primary", override_of: "m1" });
  });

  it("sends one override for a double click on Add override", async () => {
    postHangs = true;
    const user = await open();
    await user.click(await bar(/^Maria, Primary, Mon 21 Dec/));
    const pop = within(await screen.findByRole("dialog", { name: "Shift of Maria" }));
    await user.click(pop.getByRole("button", { name: "Override this shift" }));
    await user.click(pop.getByRole("button", { name: /Andrei/ }));
    const add = pop.getByRole("button", { name: "Add override" });
    await user.click(add);
    await user.click(add);
    expect(calls.filter(c => c.method === "POST" && c.url === "/api/calendar/oncall").length).toBe(1);
  });

  it("says in the dialog when days off could not be removed", async () => {
    pto = [off("t1", "2026-12-24", "2026-12-31")];
    ptoDeleteFails = true;
    const user = await open("People and PTO");
    await user.click(await screen.findByRole("button", { name: /^Remove Vacation from/ }));
    await user.click(await screen.findByRole("button", { name: "Yes, remove days off" }));
    const dialog = await screen.findByRole("alertdialog", { name: "Remove days off" });
    expect(await within(dialog).findByText("The days off could not be removed.")).toBeTruthy();
  });

  it("adds a One day shift from handover to handover", async () => {
    const user = await open();
    await screen.findAllByText("Elena");
    await user.click(screen.getByRole("button", { name: "Add shift" }));
    const drawer = within(screen.getByRole("dialog", { name: "Add shift" }));
    await user.click(drawer.getByRole("button", { name: /Andrei/ }));
    await user.click(drawer.getByRole("button", { name: "Secondary (backup)" }));
    typeDate(drawer.getByLabelText("Starts"), "2026-12-23T09:00");
    const oneDay = drawer.getByRole("button", { name: /One day/ });
    expect(oneDay.textContent).toContain("Wed 09:00 to Thu 09:00");
    await user.click(oneDay);
    await user.click(drawer.getByRole("button", { name: "Add shift" }));
    await waitFor(() => expect(posted("/api/calendar/oncall")).toBeTruthy());
    const sent = posted("/api/calendar/oncall")!;
    expect(sent).toMatchObject({ person_ids: ["p_andrei"], role: "secondary" });
    expect(new Date(sent.ends_at as string).getTime() - new Date(sent.starts_at as string).getTime()).toBe(24 * 3600 * 1000);
  });

  it("refuses a shift that ends before it starts", async () => {
    const user = await open();
    await screen.findAllByText("Elena");
    await user.click(screen.getByRole("button", { name: "Add shift" }));
    const drawer = within(screen.getByRole("dialog", { name: "Add shift" }));
    await user.click(drawer.getByRole("button", { name: /Andrei/ }));
    typeDate(drawer.getByLabelText("Starts"), "2026-12-22T09:00");
    typeDate(drawer.getByLabelText("Ends"), "2026-12-21T09:00");
    await user.click(drawer.getByRole("button", { name: "Add shift" }));
    expect(await screen.findByText(/end must be after the start/)).toBeTruthy();
    expect(calls.some(c => c.method === "POST")).toBe(false);
  });

  it("a shift changed by someone else: stamp stays, Save mine sends the live stamp, a shift that left the date window is not called deleted", async () => {
    shiftRefusals = 1;
    const user = await open();
    await user.click(await bar(/^Maria, Primary, Mon 21 Dec/));
    await user.click(within(await screen.findByRole("dialog", { name: "Shift of Maria" })).getByRole("button", { name: "Edit" }));
    rota = rota.map(r => ((r as { id: string }).id === "m1" ? { ...r, version: "v2" } : r));
    await user.click(await screen.findByRole("button", { name: "Save shift" }));
    await screen.findByText(/changed by someone else/);
    await user.click(await screen.findByRole("button", { name: "Save mine over it" }));
    await user.click(await screen.findByRole("button", { name: "Save mine" }));
    await waitFor(() => expect(calls.filter(c => c.method === "PUT" && c.url === "/api/calendar/oncall/m1").length).toBe(2));
    expect(calls.filter(c => c.method === "PUT" && c.url === "/api/calendar/oncall/m1")[1].body!.version).toBe("v2");
    expect(screen.queryByText(/was deleted by someone else/)).toBeNull();
  });

  it("says when no Primary is on call soon", async () => {
    rota = rota.map(s => ((s as { id: string }).id === "m2" ? shift("m2", "p_maria", "Maria", "primary", "2026-12-30T09:00", "2027-01-11T09:00") : s));
    await open();
    const alert = await screen.findByRole("alert");
    expect(within(alert).getByText("No Primary on call")).toBeTruthy();
    expect(within(alert).getByText(/Mon 28 Dec 09:00/)).toBeTruthy();
    expect(alert.textContent).toMatch(/to Wed 30 Dec 09:00 \(/);
  });

  it("shows time after the last shift as Not planned and alerts about it (R34)", async () => {
    rota = rota.filter(s => (s as { id: string }).id !== "m2");
    await open();
    expect(await screen.findAllByRole("button", { name: /^Not planned from/ })).toBeTruthy();
    const alert = await screen.findByRole("alert");
    expect(alert.textContent).toMatch(/nothing is planned after the last shift/);
  });

  it("names every overlap with PTO, the first ones and a count (R7)", async () => {
    pto = [off("t1", "2026-12-24", "2026-12-31")];
    rota = [
      shift("m1", "p_maria", "Maria", "primary", "2026-12-21T09:00", "2026-12-24T12:00"),
      shift("m2", "p_maria", "Maria", "primary", "2026-12-26T09:00", "2026-12-27T09:00"),
      shift("m3", "p_maria", "Maria", "primary", "2026-12-28T09:00", "2026-12-29T09:00"),
      shift("m4", "p_maria", "Maria", "primary", "2026-12-30T09:00", "2026-12-31T09:00"),
      shift("a1", "p_andrei", "Andrei", "primary", "2026-12-24T12:00", "2026-12-26T09:00"),
      shift("a2", "p_andrei", "Andrei", "primary", "2026-12-27T09:00", "2026-12-28T09:00"),
      shift("a3", "p_andrei", "Andrei", "primary", "2026-12-29T09:00", "2026-12-30T09:00"),
    ];
    await open();
    const alert = (await screen.findByText("You are on call during your PTO.")).parentElement!;
    expect(alert.textContent).toMatch(/Thu 24 Dec 12:00 to Thu 24 Dec 12:00|Thu 24 Dec/);
    expect(alert.textContent).toMatch(/Sat 26 Dec 09:00 to Sun 27 Dec 09:00/);
    expect(alert.textContent).toMatch(/and 1 more overlap your vacation/);
  });

  it("saves a handover with minutes and says planned shifts keep their times (R8, R35)", async () => {
    await open();
    await screen.findAllByText("Elena");
    expect(screen.getByText(/Shifts already planned keep their times/)).toBeTruthy();
    typeDate(document.getElementById("oc-handover-time")!, "10:30");
    await waitFor(() => expect(calls.find(c => c.method === "PUT" && c.url === "/api/calendar/oncall-settings")?.body).toMatchObject({ handover: "10:30" }));
  });

  it("says who covers, in the popover, once an override is added; with nobody picked it says so (R31)", async () => {
    const user = await open();
    await user.click(await bar(/^Maria, Primary, Mon 21 Dec/));
    const pop = within(await screen.findByRole("dialog", { name: "Shift of Maria" }));
    await user.click(pop.getByRole("button", { name: "Override this shift" }));
    await user.click(pop.getByRole("button", { name: "Add override" }));
    expect((await pop.findByRole("alert")).textContent).toBe("Pick who covers.");
    await user.click(pop.getByRole("button", { name: /Andrei/ }));
    await user.click(pop.getByRole("button", { name: "Add override" }));
    expect((await pop.findByRole("status")).textContent).toMatch(/Override added.Andrei covers/);
  });

  it("opens the Add person form from Add a person in the override popover (R31)", async () => {
    people = [person("p_maria", "Maria", { is_me: true })];
    const user = await open();
    await user.click(await bar(/^Maria, Primary, Mon 21 Dec/));
    const pop = within(await screen.findByRole("dialog", { name: "Shift of Maria" }));
    await user.click(pop.getByRole("button", { name: "Override this shift" }));
    await user.click(pop.getByRole("button", { name: "Add a person" }));
    expect(await screen.findByRole("dialog", { name: "Add person" })).toBeTruthy();
  });

  it("shows a freeze title error next to Title (R36)", async () => {
    const user = await open();
    await user.click(await screen.findByRole("button", { name: "Add freeze or window" }));
    await user.click(screen.getByRole("button", { name: "Code freeze" }));
    const panel = within(await screen.findByRole("dialog", { name: /new code freeze/ }));
    await user.click(panel.getByRole("button", { name: "Save code freeze" }));
    const err = await panel.findByRole("alert");
    expect(err.textContent).toBe("Give it a title.");
    expect(panel.getByLabelText("Title").parentElement!.contains(err)).toBe(true);
    await waitFor(() => expect(document.activeElement).toBe(panel.getByLabelText("Title")));
  });

  it("shows days off in the PTO lane, warns of the shift, and shows them in the month", async () => {
    pto = [off("t1", "2026-12-24", "2026-12-31")];
    const user = await open();
    expect(await bar(/^Vacation, Thu 24 Dec to Thu 31 Dec/)).toBeTruthy();
    expect(await screen.findByText("You are on call during your PTO.")).toBeTruthy();
    await user.click(screen.getByRole("tab", { name: "Calendar" }));
    await user.keyboard("m");
    const grid = await screen.findByRole("grid", { name: "Month" });
    expect(within(grid).getAllByText("PTO, Vacation").length).toBe(8); // every day still says it for screen readers; the bar shows the label once per week row (R7)
  });

  it("draws a freeze in the freezes lane and adds a maintenance freeze from the Add menu", async () => {
    windows = [{ id: "f1", kind: "code_freeze", title: "Year end", notes: "", start_date: "2026-12-21", end_date: "2027-01-03", applies_to: null, exceptions: null }];
    const user = await open();
    expect(await bar(/^Code freeze: Year end/)).toBeTruthy();
    await user.click(screen.getByRole("button", { name: "Add freeze or window" }));
    await user.click(screen.getByRole("button", { name: "Maintenance freeze" }));
    const panel = within(await screen.findByRole("dialog", { name: /new maintenance freeze/ }));
    expect(panel.getByText(/No planned maintenance while this is on/)).toBeTruthy();
    expect(panel.getByLabelText("First day")).toBeTruthy();
    expect(panel.getByLabelText("Last day")).toBeTruthy();
  });

  it("moves the end of a window along with its start", async () => {
    const user = await open();
    await user.click(await screen.findByRole("button", { name: "Add freeze or window" }));
    await user.click(screen.getByRole("button", { name: "Maintenance window" }));
    const panel = within(await screen.findByRole("dialog", { name: /new maintenance window/ }));
    typeDate(panel.getByLabelText("Starts"), "2026-12-10T10:00");
    typeDate(panel.getByLabelText("Ends"), "2026-12-10T12:30");
    typeDate(panel.getByLabelText("Starts"), "2026-12-11T09:00");
    expect((panel.getByLabelText("Ends") as HTMLInputElement).value).toContain("11 Dec");
    expect((panel.getByLabelText("Ends") as HTMLInputElement).value).toContain("11:30");
  });

  it("keeps alerts quiet only for names Monitoring knows, and says so for the rest", async () => {
    const user = await open();
    await user.click(await screen.findByRole("button", { name: "Add freeze or window" }));
    await user.click(screen.getByRole("button", { name: "Maintenance window" }));
    const panel = within(await screen.findByRole("dialog", { name: /new maintenance window/ }));
    await user.type(panel.getByLabelText("Title"), "Database upgrade");
    await user.click(panel.getByRole("button", { name: "Add system" }));
    await user.type(panel.getByLabelText("System 1 name"), "shop-db");
    await user.click(panel.getByRole("checkbox", { name: /Keep alerts quiet in Monitoring/ }));
    expect(panel.getByText(/not quieted/)).toBeTruthy();
    expect(await panel.findByText("shop-db: Not found in Monitoring, nothing is kept quiet for it")).toBeTruthy();
    await user.clear(panel.getByLabelText("System 1 name"));
    await user.type(panel.getByLabelText("System 1 name"), "Shop");
    expect(await panel.findByText("Shop: Found in Monitoring")).toBeTruthy();
    await user.click(panel.getByRole("button", { name: "Save maintenance window" }));
    await waitFor(() => expect(posted("/api/calendar/windows")).toMatchObject({ quiet: true }));
  });
});

describe("People and PTO", () => {
  it("counts weekdays only and warns when Me is on call", async () => {
    const user = await open("People and PTO");
    await screen.findByText("maria@example.com");
    await user.click(screen.getByRole("button", { name: "Add days off" }));
    typeDate(screen.getByLabelText("From"), "2026-12-24");
    typeDate(screen.getByLabelText("To"), "2026-12-31");
    expect(await screen.findByText("6 working days.")).toBeTruthy();
    expect(screen.getByText(/19 days left in 2026/)).toBeTruthy();
    expect(screen.getByText("You are on call.")).toBeTruthy();
    await user.click(within(screen.getByRole("dialog", { name: "Add days off" })).getByRole("button", { name: "Add days off" }));
    await waitFor(() => expect(posted("/api/calendar/pto")).toEqual({ kind: "vacation", start_date: "2026-12-24", end_date: "2026-12-31", note: "" }));
    expect((await screen.findByText(/^Sent\. Ana can approve Thu 24 Dec to Thu 31 Dec/)).getAttribute("role")).toBe("status");
  });

  it("lets a person ask for more days than are left, and says so", async () => {
    people = [person("p_maria", "Maria", { is_me: true, email: "maria@example.com", pto_days: 3, national_days: null })];
    pto = [off("w1", "2026-12-28", "2026-12-28", { state: "requested" })];
    const user = await open("People and PTO");
    await screen.findByText("maria@example.com");
    await user.click(screen.getByRole("button", { name: "Add days off" }));
    typeDate(screen.getByLabelText("From"), "2026-12-29");
    typeDate(screen.getByLabelText("To"), "2026-12-31");
    expect(await screen.findByText(/That is 1 day more than you have left in 2026\. You can still ask\./)).toBeTruthy();
    expect((within(screen.getByRole("dialog", { name: "Add days off" })).getByRole("button", { name: "Add days off" }) as HTMLButtonElement).disabled).toBe(false);
  });

  it("shows what waits, who answered and why it was rejected", async () => {
    pto = [
      off("w1", "2026-12-28", "2026-12-28", { state: "requested" }),
      off("r1", "2026-12-30", "2026-12-30", { state: "rejected", reason: "Release week", decided_by: "Ana" }),
    ];
    await open("People and PTO");
    expect(await screen.findByText("Ana: Release week")).toBeTruthy();
    const box = within(screen.getByRole("region", { name: /PTO balance/ }));
    expect(box.getAllByText("Waiting")[0].parentElement!.textContent).toContain("1");
    expect(box.getByText("25", { selector: "div > b:first-child" })).toBeTruthy(); // nothing used yet
  });

  it("shows the server's refusal when days off overlap existing ones (R2)", async () => {
    ptoRefusal = "You already have days off on Thu 24 and Fri 25 Dec.";
    const user = await open("People and PTO");
    await screen.findByText("maria@example.com");
    await user.click(screen.getByRole("button", { name: "Add days off" }));
    typeDate(screen.getByLabelText("From"), "2026-12-24");
    typeDate(screen.getByLabelText("To"), "2026-12-25");
    await user.click(within(screen.getByRole("dialog", { name: "Add days off" })).getByRole("button", { name: "Add days off" }));
    expect((await screen.findByRole("alert")).textContent).toContain("You already have days off on Thu 24 and Fri 25 Dec.");
  });

  it("says the days overlap existing days off instead of showing a count (R32)", async () => {
    pto = [off("t1", "2026-12-24", "2026-12-25")];
    const user = await open("People and PTO");
    await screen.findByText("maria@example.com");
    await user.click(screen.getByRole("button", { name: "Add days off" }));
    typeDate(screen.getByLabelText("From"), "2026-12-24");
    typeDate(screen.getByLabelText("To"), "2026-12-28");
    expect(await screen.findByText("These days overlap days off you already have.")).toBeTruthy();
    expect(screen.queryByText(/working days?\./)).toBeNull();
  });

  it("shows one message near the button when a person with shifts is removed (R37)", async () => {
    const user = await open("People and PTO");
    await screen.findByText("maria@example.com");
    await user.click(screen.getByRole("button", { name: "Remove Maria" }));
    const msgs = await screen.findAllByText(/Removing this person leaves/);
    expect(msgs.length).toBe(1);
    expect(screen.queryByRole("alertdialog", { name: "Remove person" })).toBeNull();
    expect(screen.queryByRole("form", { name: "Edit person" })).toBeNull();
  });

  it("moves the month picker with the year and follows a picked date", async () => {
    const user = await open("People and PTO");
    await screen.findByText("maria@example.com");
    await user.click(screen.getByRole("button", { name: "2027" }));
    await user.click(screen.getByRole("button", { name: "Add days off" }));
    expect(await screen.findByText("January 2027")).toBeTruthy();
    expect(screen.getByRole("heading", { name: "My days off in 2027" })).toBeTruthy();
  });

  it("invents no days per year: says so until an admin sets them (work-R7)", async () => {
    people = [person("p_maria", "Maria", { is_me: true, email: "maria@example.com", pto_days: null, national_days: null })];
    await open("People and PTO");
    await screen.findByText("maria@example.com");
    expect(screen.getByText("No vacation days per year set yet. A Calendar admin sets them.")).toBeTruthy();
    expect(screen.getByText("No national days per year set yet. A Calendar admin sets them.")).toBeTruthy();
    expect(screen.queryByText(/days left/)).toBeNull();
  });

  it("adds a person and removes one after asking", async () => {
    rota = rota.filter(s => (s as { id: string }).id !== "a1"); // Andrei has no shift coming up, so they can go
    people.push(person("p_lee", "Lee", { account_id: "u-lee" }));
    pto = [off("n1", "2026-12-24", "2026-12-24", { person_id: "p_andrei", mine: false }), off("n2", "2026-12-24", "2026-12-24", { person_id: "p_lee", mine: false })];
    const user = await open("People and PTO");
    await screen.findByText("maria@example.com");
    await user.click(screen.getByRole("button", { name: "Add person" }));
    await user.type(screen.getByLabelText("Name"), "Ola");
    await user.type(screen.getByLabelText("Phone"), "+40 700 000 009");
    const form = screen.getByRole("dialog", { name: "Add person" });
    await user.click(within(form).getByRole("button", { name: "Add person" }));
    await waitFor(() => expect(posted("/api/calendar/people")).toMatchObject({ name: "Ola", phone: "+40 700 000 009" }));

    await user.click(screen.getByRole("button", { name: "Remove Lee" }));
    expect((await screen.findByRole("alertdialog", { name: "Remove person" })).textContent).toContain("This works only once their account is gone from OmniKrux. It also deletes one entry of their days off for good, past ones too.");
    await user.click(screen.getByRole("button", { name: "Keep person" }));
    await user.click(screen.getByRole("button", { name: "Remove Andrei" }));
    expect((await screen.findByRole("alertdialog", { name: "Remove person" })).textContent).toContain("This also deletes one entry of their days off for good, past ones too.");
    await user.click(await screen.findByRole("button", { name: "Yes, remove person" }));
    await waitFor(() => expect(calls.some(c => c.method === "DELETE" && c.url === "/api/calendar/people/p_andrei")).toBe(true));
  });
});

describe("Window times", () => {
  it("reads a good time, refuses 30 February and never throws on an unreadable one", () => {
    expect(readable("2026-12-10T10:00", undefined, "UTC")).toBe(true);
    expect(readable("2026-02-30T10:00", undefined, "UTC")).toBe(false);
    expect(readable("", undefined, "UTC")).toBe(false);
    expect(readable("2026-12-10T", undefined, "UTC")).toBe(false);
    expect(readable("soon", undefined, "UTC")).toBe(false);
  });
});

describe("People, one save and read only", () => {
  it("makes one person when Add person is pressed twice", async () => {
    postHangs = true;
    const user = await open("People and PTO");
    await screen.findByText("maria@example.com");
    await user.click(screen.getByRole("button", { name: "Add person" }));
    await user.type(screen.getByLabelText("Name"), "Ola");
    const submit = within(screen.getByRole("dialog", { name: "Add person" })).getByRole("button", { name: "Add person" });
    await user.click(submit);
    await waitFor(() => expect((submit as HTMLButtonElement).disabled).toBe(true));
    await user.click(submit);
    expect(calls.filter(c => c.method === "POST" && c.url === "/api/calendar/people").length).toBe(1);
  });

  it("lets a Viewer ask for days off and nothing else, and shows others only as away", async () => {
    grantsFixture.current = [{ app: "calendar", role: "viewer", scope: {} }];
    people = [person("p_maria", "Maria", { is_me: true, email: "maria@example.com" }), person("p_andrei", "Andrei")];
    pto = [{ id: "o1", person_id: "p_andrei", start_date: "2026-12-28", end_date: "2026-12-29" }];
    const user = await open("People and PTO");
    await screen.findByText("maria@example.com");
    const add = screen.getByRole("button", { name: "Add person" }) as HTMLButtonElement;
    expect(add.disabled).toBe(true);
    expect(add.title).toMatch(/Operator/);
    expect(screen.queryByRole("button", { name: /^Time off for/ })).toBeNull();
    expect(screen.queryByText("Waiting for your answer")).toBeNull();
    const away = await screen.findByRole("region", { name: "Who else is away" });
    expect(within(away).getByRole("listitem").textContent).toMatch(/Andrei.*Mon 28 Dec to Tue 29 Dec$/);
    await user.click(screen.getByRole("button", { name: "Add days off" }));
    expect(screen.getByRole("dialog", { name: "Add days off" })).toBeTruthy();
  });
});

describe("On call, load problems and busy saves", () => {
  it("shows an error with Try again, never Nobody, when the rota fails to load (CA-4)", async () => {
    oncallFails = true;
    await open();
    const alert = await screen.findByRole("alert");
    expect(alert.textContent).toContain("On-call shifts could not be loaded");
    expect(alert.textContent).toContain("The rota could not be read.");
    expect(screen.queryByText("Nobody")).toBeNull();
    expect(screen.getByRole("button", { name: "Try again" })).toBeTruthy();
  });

  it("month and week views say nothing about who is on call when the rota is unknown (CA-4)", () => {
    const base = { show: { oncall: true }, zone: "UTC", query: "" } as unknown as ViewData;
    expect(onCallLine({ ...base, rota: undefined }, "2026-12-02")).toBeNull();
    const shift = { person_id: "p", name: "Elena", starts_at: "2026-12-01T00:00:00Z", ends_at: "2026-12-05T00:00:00Z" };
    expect(onCallLine({ ...base, rota: [shift] } as unknown as ViewData, "2026-12-02")).toBe("Elena");
  });

  it("says when the server cut the rota list (CA-50)", async () => {
    oncallCut = true;
    await open();
    expect((await screen.findByText(/Only the first 2000 shifts are shown/)).textContent).toContain("Narrow the date range");
  });

  it("sends a shift once when Add shift is pressed twice (CA-58)", async () => {
    postHangs = true;
    const user = await open();
    await screen.findAllByText("Elena");
    await user.click(screen.getByRole("button", { name: "Add shift" }));
    const drawer = within(screen.getByRole("dialog", { name: "Add shift" }));
    await user.click(drawer.getByRole("button", { name: /Andrei/ }));
    const submit = drawer.getByRole("button", { name: "Add shift" });
    await user.click(submit);
    await waitFor(() => expect((submit as HTMLButtonElement).disabled).toBe(true));
    await user.click(submit);
    expect(calls.filter(c => c.method === "POST" && c.url === "/api/calendar/oncall").length).toBe(1);
  });
});
